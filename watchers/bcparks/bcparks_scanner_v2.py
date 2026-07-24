#!/usr/bin/env python3
"""BC Parks cancellation scanner v2 - site-level, desirability-labeled.

Scans loop maps for the parks in sites_metadata.json x 2 windows (Fri arrivals
only - long-weekend arrival-day rules block Sat/Sun check-ins). Alerts name
exact sites with LAKESIDE / PRIVATE INTERIOR / STANDARD labels. Walk-in sites
excluded (the vehicle has to be at the site). Stdlib only, Python 3.8+.
"""
import json, logging, os, random, sys, time, urllib.parse, urllib.request
from datetime import datetime

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
BASE = "https://camping.bcparks.ca/api/availability/map"
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")  # ntfy.sh topic, keep it private
STOP_AFTER = "2030-08-03T12:00:00"
REQUEST_SPACING = 2.2   # seconds between API calls
CYCLE_PAUSE = 60        # extra pause between cycles
PARTY_SIZE = 1          # example value

HERE = os.path.dirname(os.path.abspath(__file__))
META_FILE = os.path.join(HERE, "sites_metadata.json")
STATE_FILE = os.path.join(HERE, "scanner_v2_state.json")
LOG_FILE = os.path.join(HERE, "scanner_v2.log")

# example dates
WINDOWS = [
    ("Fri-Tue 4 nights", "2030-08-02", "2030-08-06"),
    ("Fri-Mon 3 nights", "2030-08-02", "2030-08-05"),
]
# example notes and favourites, replace with your own
FAR_NOTE = "FAR TIER: check for fire bans and verify lakeside position on map before booking."
FERRY_NOTES = {
    "Example Island Park": "FERRY REQUIRED: check sailing times and reserve the ferry before booking.",
}
FAVE_PARKS = {"Alice Lake", "Golden Ears"}

logging.basicConfig(level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler()])
log = logging.getLogger("bcparks2")

META = json.load(open(META_FILE))

def fetch(map_id, rl_id, start, end):
    params = {"mapId": map_id, "resourceLocationId": rl_id, "bookingCategoryId": 0,
        "startDate": start, "endDate": end, "isReserving": "true",
        "getDailyAvailability": "false", "partySize": PARTY_SIZE, "numEquipment": 1,
        "equipmentCategoryId": -32768, "subEquipmentCategoryId": -32768, "filterData": "[]"}
    url = BASE + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

def booking_url(rl, mp, start, end):
    nights = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days
    return ("https://camping.bcparks.ca/create-booking/results?"
            "resourceLocationId=%d&mapId=%d&searchTabGroupId=0&bookingCategoryId=0"
            "&startDate=%s&endDate=%s&nights=%d&isReserving=true"
            "&equipmentId=-32768&subEquipmentId=-32768" % (rl, mp, start, end, nights))

def notify(title, message, priority="urgent", click=None, tags="tent,rotating_light"):
    req = urllib.request.Request("https://ntfy.sh/" + NTFY_TOPIC,
        data=message.encode(),
        headers={"User-Agent": UA, "Title": title, "Priority": priority, "Tags": tags,
                 "Click": click or "https://camping.bcparks.ca/create-booking"},
        method="POST")
    try:
        urllib.request.urlopen(req, timeout=15).read()
        log.info("notified: %s", title)
    except Exception as e:
        log.error("ntfy failed: %s", e)

def classify(site, tier):
    """Return (rank, label). rank 0 best."""
    if site["wf"]:
        return 0, "LAKESIDE"
    if site.get("priv", 0) >= 3:
        return 1, "PRIVATE INTERIOR"
    return 2, "STANDARD"

def loop_targets():
    """(park, rl, tier, loop_mid, loop_name, {rid: site}) for loops that contain drive-in sites."""
    out = []
    for park, m in META.items():
        by_loop = {}
        for rid, s in m["sites"].items():
            if s["wi"]:
                continue  # walk-in excluded
            by_loop.setdefault(s["mid"], {})[rid] = s
        for mid, sites in by_loop.items():
            out.append((park, m["rl"], m["tier"], mid, m["loops"].get(str(mid)) or m["loops"].get(mid, "?"), sites))
    return out

def load_state():
    try:
        return json.load(open(STATE_FILE))
    except Exception:
        return {}

def save_state(state):
    json.dump(state, open(STATE_FILE, "w"))

def main():
    if datetime.now() >= datetime.fromisoformat(STOP_AFTER):
        log.info("started past STOP_AFTER; exiting cleanly (daemon will not respawn)")
        sys.exit(0)
    targets = loop_targets()
    n_sites = sum(len(t[5]) for t in targets)
    state = load_state()
    if not state.get("_started"):
        notify("BC Parks scanner v2 live",
               "Site-level scan: %d parks, %d loops, %d drive-in sites, %d windows. "
               "Labels: LAKESIDE / PRIVATE INTERIOR / STANDARD. Walk-ins excluded." %
               (len(META), len(targets), n_sites, len(WINDOWS)), priority="default", tags="white_check_mark")
        state["_started"] = True
        save_state(state)
    log.info("v2 scanning %d loops (%d drive-in sites) across %d parks", len(targets), n_sites, len(META))

    errors = 0
    while datetime.now() < datetime.fromisoformat(STOP_AFTER):
        for park, rl, tier, mid, loop_name, sites in targets:
            for wlabel, start, end in WINDOWS:
                key = "%s|%s|%s" % (park, mid, wlabel)
                try:
                    data = fetch(int(mid), rl, start, end)
                    errors = 0
                except Exception as e:
                    errors += 1
                    log.error("%s fetch failed: %s", key, e)
                    if errors >= 12:
                        log.error("12 consecutive errors; backing off 30 min")
                        time.sleep(1800)
                        errors = 0
                    continue
                avail = []
                for rid, v in (data.get("resourceAvailabilities") or {}).items():
                    if v and v[0].get("availability") == 0 and str(rid) in sites:
                        avail.append(str(rid))
                avail.sort()
                prev = state.get(key, [])
                new = [r for r in avail if r not in prev]
                if new:
                    ranked = sorted(((classify(sites[r], tier), sites[r]["n"]) for r in new))
                    best_rank = ranked[0][0][0]
                    parts = ["%s %s" % (lbl, n) for ((rk, lbl), n) in ranked]
                    if park in FAVE_PARKS:
                        prio = {0: "max", 1: "max", 2: "high"}[best_rank]
                        tags = {0: "star,tent,ocean", 1: "star,tent,evergreen_tree", 2: "star,tent"}[best_rank]
                    else:
                        prio = {0: "max", 1: "high", 2: "default"}[best_rank]
                        tags = {0: "tent,ocean", 1: "tent,evergreen_tree", 2: "tent"}[best_rank]
                    msg = "%s - %s (%s): %s. Tap to book NOW." % (park, loop_name, wlabel, "; ".join(parts))
                    if tier == "far":
                        msg += " " + FAR_NOTE
                    elif tier == "ferry":
                        msg += " " + FERRY_NOTES.get(park, "FERRY REQUIRED - check BC Ferries before booking.")
                    log.info("OPENING %s -> %s", key, parts)
                    notify("OPENING: %s (%s)" % (park, wlabel), msg,
                           priority=prio, click=booking_url(rl, int(mid), start, end), tags=tags)
                state[key] = avail
                time.sleep(REQUEST_SPACING + random.random())
        save_state(state)
        log.info("cycle done (%d loops x %d windows)", len(targets), len(WINDOWS))
        time.sleep(CYCLE_PAUSE + random.randint(0, 30))
    log.info("past %s, exiting", STOP_AFTER)
    notify("BC Parks scanner v2 finished", "Scan window ended.", priority="default", tags="checkered_flag")

if __name__ == "__main__":
    main()
