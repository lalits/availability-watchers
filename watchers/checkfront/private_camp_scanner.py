#!/usr/bin/env python3
"""Private campground (Checkfront) availability poller.

Watches tent categories on Checkfront-hosted booking pages for the date
windows below. Alerts to the same ntfy topic as the BC Parks scanner.
Stdlib only, Python 3.8+.
"""
import json, logging, os, random, re, sys, time, urllib.parse, urllib.request
from datetime import datetime

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")  # ntfy.sh topic, keep it private
STOP_AFTER = "2030-08-03T12:00:00"
POLL_SECONDS = 600  # 10 min - be gentle with small businesses

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, "private_scanner_state.json")
LOG_FILE = os.path.join(HERE, "private_scanner.log")

# example dates
WINDOWS = [("Sat-Tue 3 nights", "2030-08-03", "2030-08-06"),
           ("Sat-Mon 2 nights", "2030-08-03", "2030-08-05")]

TARGETS = [
    # (label, host, category_id, view, note): example entries, replace with your own
    ("Example Campground - Non-Serviced Tent", "example-campground.checkfront.com", 1, "", ""),
    ("Example Campground - Adult-Only Tent", "example-campground.checkfront.com", 2, "", "18+ only sites."),
    ("Riverside Example - Tent Only", "riverside-example.checkfront.com", 3, "H",
     "RIVERSIDE. Caution: 'tent only' may not allow the vehicle at the pad - confirm before booking."),
]

logging.basicConfig(level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler()])
log = logging.getLogger("privcamp")

def fetch(host, cat, view, start, end):
    params = {"filter_item_id": "", "customer_id": "", "date": "", "cacheable": 1,
              "language": "", "category_id": cat, "view": view,
              "start_date": start, "end_date": end}
    url = "https://%s/reserve/inventory/?%s" % (host, urllib.parse.urlencode(params))
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json",
        "Referer": "https://%s/reserve/" % host})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

def available_sites(html, view):
    """Return list of site names that look bookable."""
    out = []
    if view == "H":
        if "Nothing available for the dates selected" in html:
            return []
        for block in re.split(r'class="cf-item-data', html)[1:]:
            name_m = re.search(r"grid-h2 ct'>([^<]{3,80})", block)
            if not name_m:
                continue
            if "cf-upcoming-date" in block:
                continue
            if "cf-btn-book" in block or "CA$" in block:
                out.append(name_m.group(1).strip())
        if not out:
            out = ["(category shows availability - open page to see sites)"]
    else:
        for block in re.split(r'id="cf-item-data-', html)[1:]:
            name_m = re.search(r"<h2>([^<]{3,100})", block)
            status_m = re.search(r"cf-item-status\s+(\w+)", block)
            if not name_m:
                continue
            status = status_m.group(1) if status_m else ""
            if status != "SOLDOUT":
                out.append(re.sub(r"\s*\(Base Price.*", "", name_m.group(1)).strip())
    return out

def notify(title, message, click):
    req = urllib.request.Request("https://ntfy.sh/" + NTFY_TOPIC,
        data=message.encode(),
        headers={"User-Agent": UA, "Title": title, "Priority": "max",
                 "Tags": "tent,star", "Click": click}, method="POST")
    try:
        urllib.request.urlopen(req, timeout=15).read()
        log.info("notified: %s", title)
    except Exception as e:
        log.error("ntfy failed: %s", e)

def main():
    if datetime.now() >= datetime.fromisoformat(STOP_AFTER):
        log.info("started past STOP_AFTER; exiting")
        sys.exit(0)
    try:
        state = json.load(open(STATE_FILE))
    except Exception:
        state = {}
    if not state.get("_started"):
        notify("Private campground poller live",
               "Watching %d Checkfront categories x %d windows." % (len(TARGETS), len(WINDOWS)),
               "https://%s/reserve/" % TARGETS[0][1])
        state["_started"] = True
        json.dump(state, open(STATE_FILE, "w"))
    errors = 0
    while datetime.now() < datetime.fromisoformat(STOP_AFTER):
        for label, host, cat, view, note in TARGETS:
            for wlabel, start, end in WINDOWS:
                key = "%s|%s" % (label, wlabel)
                try:
                    d = fetch(host, cat, view, start, end)
                    errors = 0
                except Exception as e:
                    errors += 1
                    log.error("%s fetch failed: %s", key, e)
                    if errors >= 8:
                        log.error("8 consecutive errors; backing off 60 min")
                        time.sleep(3600)
                        errors = 0
                    continue
                avail = sorted(available_sites(d.get("inventory") or "", view))
                prev = state.get(key, [])
                new = [s for s in avail if s not in prev]
                if new:
                    url = "https://%s/reserve/?start_date=%s&end_date=%s" % (host, start, end)
                    msg = "%s (%s): %s. PRIVATE GROUND. Book fast." % (
                        label, wlabel, "; ".join(new[:8]))
                    if note:
                        msg += " " + note
                    log.info("OPENING %s -> %s", key, new)
                    notify("PRIVATE OPENING: %s" % label, msg, url)
                state[key] = avail
                time.sleep(3 + random.random() * 2)
        json.dump(state, open(STATE_FILE, "w"))
        log.info("cycle done (%d targets x %d windows)", len(TARGETS), len(WINDOWS))
        time.sleep(POLL_SECONDS + random.randint(0, 60))
    log.info("past %s, exiting", STOP_AFTER)
    notify("Private campground poller finished", "Scan window ended.",
           "https://camping.bcparks.ca")

if __name__ == "__main__":
    main()
