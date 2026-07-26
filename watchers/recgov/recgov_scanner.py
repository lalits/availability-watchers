#!/usr/bin/env python3
"""recreation.gov campground cancellation scanner.

Polls recreation.gov availability for campground CAMPGROUND_ID every POLL_SECS,
alerts ntfy topic on any site that covers a full trip window.
Auto-stops at STOP_AFTER (clean exit 0 so launchd does not respawn).
"""
import json, os, sys, time, random, datetime, urllib.request, urllib.parse

CAMPGROUND_ID = "232466"  # example: Cougar Rock Campground, Mount Rainier NP
CAMPGROUND_NAME = "Cougar Rock"
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")  # ntfy.sh topic, keep it private
POLL_SECS = 300
STATE_FILE = os.path.expanduser("~/recgov_scanner/scanner_state.json")
LOG_FILE = os.path.expanduser("~/recgov_scanner/scanner.log")
STOP_AFTER = datetime.datetime(2030, 8, 3, 12, 0, 0)  # local time

# (checkin, checkout) pairs, example dates; nights = checkin..checkout-1 all Available
WINDOWS = [
    ("2030-08-02", "2030-08-06"),  # Fri -> Tue, 4n
    ("2030-08-02", "2030-08-05"),  # Fri -> Mon, 3n
    ("2030-08-03", "2030-08-06"),  # Sat -> Tue, 3n
    ("2030-08-03", "2030-08-05"),  # Sat -> Mon, 2n
]

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


def log(msg):
    line = f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")


def ntfy(title, body, priority="urgent", tags="tent,us"):
    try:
        req = urllib.request.Request(
            f"https://ntfy.sh/{NTFY_TOPIC}",
            data=body.encode(),
            headers={"Title": title, "Priority": priority, "Tags": tags},
        )
        urllib.request.urlopen(req, timeout=15)
    except Exception as e:
        log(f"ntfy error: {e}")


def fetch_month(start_date):
    url = (f"https://www.recreation.gov/api/camps/availability/campground/"
           f"{CAMPGROUND_ID}/month?start_date="
           + urllib.parse.quote(f"{start_date}T00:00:00.000Z"))
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.load(r)


def nights(checkin, checkout):
    d0 = datetime.date.fromisoformat(checkin)
    d1 = datetime.date.fromisoformat(checkout)
    return [(d0 + datetime.timedelta(days=i)).isoformat()
            for i in range((d1 - d0).days)]


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


def scan():
    """Return dict alert_key -> description for every site+window open now."""
    data = {}
    for month in ("2030-08-01",):  # all windows live entirely in this month
        data.update(fetch_month(month).get("campsites", {}))
    open_now = {}
    for sid, site in data.items():
        if site.get("campsite_type") == "MANAGEMENT":
            continue
        if "GROUP" in (site.get("campsite_type") or "").upper():
            continue
        avail = site.get("availabilities", {})
        by_date = {k[:10]: v for k, v in avail.items()}
        for checkin, checkout in WINDOWS:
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


def main():
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    log(f"{CAMPGROUND_NAME} scanner starting")
    ntfy(f"{CAMPGROUND_NAME} scanner STARTED",
         f"Watching {CAMPGROUND_NAME} for {len(WINDOWS)} date windows. "
         f"Polls every {POLL_SECS // 60} min, auto-stop {STOP_AFTER:%Y-%m-%d %H:%M}.",
         priority="default", tags="white_check_mark")
    errors = 0
    while True:
        if datetime.datetime.now() >= STOP_AFTER:
            log("STOP_AFTER reached; exiting")
            ntfy(f"{CAMPGROUND_NAME} scanner stopped",
                 "Auto-stop time reached.",
                 priority="default", tags="checkered_flag")
            sys.exit(0)
        try:
            open_now = scan()
            state = load_state()
            new = {k: v for k, v in open_now.items() if k not in state}
            for k, desc in new.items():
                log(f"OPENING: {desc.splitlines()[0]}")
                ntfy(f"{CAMPGROUND_NAME.upper()} OPEN", desc)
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
                ntfy(f"{CAMPGROUND_NAME} scanner: 5 consecutive errors",
                     f"Last: {e}", priority="default", tags="warning")
        time.sleep(POLL_SECS + random.uniform(0, 20))


if __name__ == "__main__":
    main()
