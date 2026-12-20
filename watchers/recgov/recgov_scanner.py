#!/usr/bin/env python3
"""recreation.gov campground cancellation scanner.

Polls recreation.gov availability for one campground every POLL_SECS,
alerts an ntfy topic on any site that covers a full trip window.
Campground, windows and stop time come from config.json (see
config.example.json). Auto-stops at the stop time (clean exit 0 so launchd
does not respawn).
"""
import json, os, sys, time, random, datetime, urllib.request, urllib.parse

NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")  # ntfy.sh topic, keep it private
POLL_SECS = 300
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.environ.get("WATCHER_CONFIG") or os.path.join(HERE, "config.json")
STATE_FILE = os.path.join(HERE, "scanner_state.json")
LOG_FILE = os.path.join(HERE, "scanner.log")

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


def log(msg):
    line = f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")


def load_config(path=CONFIG_FILE):
    """Return (campground_id, campground_name, windows, stop_after)."""
    with open(path) as f:
        cfg = json.load(f)
    windows = [(w["checkin"], w["checkout"]) for w in cfg["windows"]]
    stop_after = datetime.datetime.fromisoformat(cfg["stop_after"])  # local time
    return str(cfg["campground_id"]), cfg.get("campground_name", "Campground"), windows, stop_after


def ntfy(title, body, priority="urgent", tags="tent,us"):
    if not NTFY_TOPIC:
        log(f"NTFY_TOPIC not set, not sending: {title}")
        return
    try:
        req = urllib.request.Request(
            f"https://ntfy.sh/{NTFY_TOPIC}",
            data=body.encode(),
            headers={"Title": title, "Priority": priority, "Tags": tags},
        )
        urllib.request.urlopen(req, timeout=15)
    except Exception as e:
        log(f"ntfy error: {e}")


def fetch_month(campground_id, start_date):
    url = (f"https://www.recreation.gov/api/camps/availability/campground/"
           f"{campground_id}/month?start_date="
           + urllib.parse.quote(f"{start_date}T00:00:00.000Z"))
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.load(r)


def nights(checkin, checkout):
    d0 = datetime.date.fromisoformat(checkin)
    d1 = datetime.date.fromisoformat(checkout)
    return [(d0 + datetime.timedelta(days=i)).isoformat()
            for i in range((d1 - d0).days)]


def months_for(windows):
    """First-of-month dates covering every night of every window, sorted."""
    return sorted({d[:7] + "-01" for ci, co in windows for d in nights(ci, co)})


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


def open_sites(campsites, windows):
    """Return dict alert_key -> description for every site+window open now."""
    open_now = {}
    for sid, site in campsites.items():
        if site.get("campsite_type") == "MANAGEMENT":
            continue
        if "GROUP" in (site.get("campsite_type") or "").upper():
            continue
        avail = site.get("availabilities", {})
        by_date = {k[:10]: v for k, v in avail.items()}
        for checkin, checkout in windows:
            need = nights(checkin, checkout)
            if all(by_date.get(d) == "Available" for d in need):
                key = f"{sid}|{checkin}|{checkout}"
                name = site.get("site", sid)
                loop = site.get("loop", "")
                open_now[key] = (
                    f"Site {name} ({loop}) {checkin} -> {checkout} "
                    f"({len(need)}n) max {site.get('max_num_people','?')} ppl\n"
                    f"BOOK: https://www.recreation.gov/camping/campsites/{sid}"
                )
    return open_now


def scan(campground_id, windows):
    """Fetch every month the windows touch and merge per-site availability."""
    merged = {}
    for month in months_for(windows):
        for sid, site in fetch_month(campground_id, month).get("campsites", {}).items():
            if sid in merged:
                merged[sid]["availabilities"].update(site.get("availabilities", {}))
            else:
                merged[sid] = dict(site, availabilities=dict(site.get("availabilities", {})))
    return open_sites(merged, windows)


def main():
    campground_id, name, windows, stop_after = load_config()
    log(f"{name} scanner starting")
    ntfy(f"{name} scanner STARTED",
         f"Watching {name} for {len(windows)} date windows. "
         f"Polls every {POLL_SECS // 60} min, auto-stop {stop_after:%Y-%m-%d %H:%M}.",
         priority="default", tags="white_check_mark")
    errors = 0
    while True:
        if datetime.datetime.now() >= stop_after:
            log("stop time reached; exiting")
            ntfy(f"{name} scanner stopped",
                 "Auto-stop time reached.",
                 priority="default", tags="checkered_flag")
            sys.exit(0)
        try:
            open_now = scan(campground_id, windows)
            state = load_state()
            new = {k: v for k, v in open_now.items() if k not in state}
            for k, desc in new.items():
                log(f"OPENING: {desc.splitlines()[0]}")
                ntfy(f"{name.upper()} OPEN", desc)
            if new:
                log(f"{len(new)} new opening(s), {len(open_now)} total open")
            # state = exactly what is open now, so a vanished-then-returned
            # site re-alerts
            save_state(open_now)
            errors = 0
        except Exception as e:
            errors += 1
            log(f"cycle error ({errors}): {e}")
            if errors == 5:
                ntfy(f"{name} scanner: 5 consecutive errors",
                     f"Last: {e}", priority="default", tags="warning")
        time.sleep(POLL_SECS + random.uniform(0, 20))


if __name__ == "__main__":
    main()
