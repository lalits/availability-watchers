#!/usr/bin/env python3
"""BC Parks cancellation scanner v2 - site-level, desirability-labeled.

Scans loop maps for the parks in sites_metadata.json x the windows in
config.json. Alerts name exact sites with LAKESIDE / PRIVATE INTERIOR /
STANDARD labels. Walk-in sites are excluded. Stdlib only, Python 3.8+.
"""
import json, logging, os, random, sys, time, urllib.parse, urllib.request
from datetime import datetime

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
BASE = "https://camping.bcparks.ca/api/availability/map"
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")  # ntfy.sh topic, keep it private
REQUEST_SPACING = 2.2   # seconds between API calls
CYCLE_PAUSE = 60        # extra pause between cycles

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.environ.get("WATCHER_CONFIG") or os.path.join(HERE, "config.json")
META_FILE = os.environ.get("SITES_METADATA") or os.path.join(HERE, "sites_metadata.json")
STATE_FILE = os.path.join(HERE, "scanner_v2_state.json")
LOG_FILE = os.path.join(HERE, "scanner_v2.log")
DEFAULT_FERRY_NOTE = "FERRY REQUIRED - check BC Ferries before booking."

log = logging.getLogger("bcparks2")

def setup_logging():
    logging.basicConfig(level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler()])

def load_json(path):
    with open(path) as f:
        return json.load(f)

def fetch(map_id, rl_id, start, end, party_size=1):
    params = {"mapId": map_id, "resourceLocationId": rl_id, "bookingCategoryId": 0,
        "startDate": start, "endDate": end, "isReserving": "true",
        "getDailyAvailability": "false", "partySize": party_size, "numEquipment": 1,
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
    if not NTFY_TOPIC:
        log.warning("NTFY_TOPIC not set, not sending: %s", title)
        return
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

def loop_targets(meta):
    """(park, rl, tier, loop_mid, loop_name, {rid: site}) for loops that contain drive-in sites."""
    out = []
    for park, m in meta.items():
        by_loop = {}
        for rid, s in m["sites"].items():
            if s["wi"]:
                continue  # walk-in excluded
            by_loop.setdefault(s["mid"], {})[rid] = s
        for mid, sites in by_loop.items():
            out.append((park, m["rl"], m["tier"], mid, m["loops"].get(str(mid)) or m["loops"].get(mid, "?"), sites))
    return out

def priority_and_tags(best_rank, favourite):
    """ntfy priority and tags for the best new site in an alert."""
    if favourite:
        prio = {0: "max", 1: "max", 2: "high"}[best_rank]
        tags = {0: "star,tent,ocean", 1: "star,tent,evergreen_tree", 2: "star,tent"}[best_rank]
    else:
        prio = {0: "max", 1: "high", 2: "default"}[best_rank]
        tags = {0: "tent,ocean", 1: "tent,evergreen_tree", 2: "tent"}[best_rank]
    return prio, tags

def load_state():
    try:
        return load_json(STATE_FILE)
    except Exception:
        return {}

def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)

def main():
    setup_logging()
    cfg = load_json(CONFIG_FILE)
    stop_after = cfg["stop_after"]
    windows = [(w["label"], w["start"], w["end"]) for w in cfg["windows"]]
    party_size = int(cfg.get("party_size", 1))
    fave_parks = set(cfg.get("favourite_parks", []))
    far_note = cfg.get("far_note", "")
    ferry_notes = cfg.get("ferry_notes", {})
    if datetime.now() >= datetime.fromisoformat(stop_after):
        log.info("started past stop_after; exiting cleanly (daemon will not respawn)")
        sys.exit(0)
    meta = load_json(META_FILE)
    targets = loop_targets(meta)
    n_sites = sum(len(t[5]) for t in targets)
    state = load_state()
    if not state.get("_started"):
        notify("BC Parks scanner v2 live",
               "Site-level scan: %d parks, %d loops, %d drive-in sites, %d windows. "
               "Labels: LAKESIDE / PRIVATE INTERIOR / STANDARD. Walk-ins excluded." %
               (len(meta), len(targets), n_sites, len(windows)), priority="default", tags="white_check_mark")
        state["_started"] = True
        save_state(state)
    log.info("v2 scanning %d loops (%d drive-in sites) across %d parks", len(targets), n_sites, len(meta))

    errors = 0
    while datetime.now() < datetime.fromisoformat(stop_after):
        for park, rl, tier, mid, loop_name, sites in targets:
            for wlabel, start, end in windows:
                key = "%s|%s|%s" % (park, mid, wlabel)
                try:
                    data = fetch(int(mid), rl, start, end, party_size)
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
                    prio, tags = priority_and_tags(best_rank, park in fave_parks)
                    msg = "%s - %s (%s): %s. Tap to book NOW." % (park, loop_name, wlabel, "; ".join(parts))
                    if tier == "far" and far_note:
                        msg += " " + far_note
                    elif tier == "ferry":
                        msg += " " + ferry_notes.get(park, DEFAULT_FERRY_NOTE)
                    log.info("OPENING %s -> %s", key, parts)
                    notify("OPENING: %s (%s)" % (park, wlabel), msg,
                           priority=prio, click=booking_url(rl, int(mid), start, end), tags=tags)
                state[key] = avail
                time.sleep(REQUEST_SPACING + random.random())
        save_state(state)
        log.info("cycle done (%d loops x %d windows)", len(targets), len(windows))
        time.sleep(CYCLE_PAUSE + random.randint(0, 30))
    log.info("past %s, exiting", stop_after)
    notify("BC Parks scanner v2 finished", "Scan window ended.", priority="default", tags="checkered_flag")

if __name__ == "__main__":
    main()
