#!/usr/bin/env python3
"""BC Parks cancellation scanner (Camis GoingToCamp public API).

Polls the availability grid for a set of parks/date windows and pushes an
ntfy.sh notification the moment a previously-full park shows an opening.
Parks, windows, party size and the stop time come from config.json (see
config.example.json). Stdlib only; runs on Python 3.8+.
"""
import json
import logging
import os
import random
import time
import urllib.parse
import urllib.request
from datetime import datetime

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
BASE = "https://camping.bcparks.ca/api/availability/map"
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")  # ntfy.sh topic, keep it private
POLL_SECONDS = 240          # base poll interval (plus jitter)

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.environ.get("WATCHER_CONFIG") or os.path.join(HERE, "config.json")
STATE_FILE = os.path.join(HERE, "scanner_state.json")
LOG_FILE = os.path.join(HERE, "scanner.log")

log = logging.getLogger("bcparks")


def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler()],
    )


def load_config(path=CONFIG_FILE):
    """Return (parks, windows, stop_after, party_size) from the config file."""
    with open(path) as f:
        cfg = json.load(f)
    parks = [(p["name"], int(p["resource_location_id"]), int(p["map_id"])) for p in cfg["parks"]]
    windows = [(w["label"], w["start"], w["end"]) for w in cfg["windows"]]
    return parks, windows, cfg["stop_after"], int(cfg.get("party_size", 1))


def fetch_availability(map_id, rl_id, start, end, party_size=1):
    params = {
        "mapId": map_id, "resourceLocationId": rl_id, "bookingCategoryId": 0,
        "startDate": start, "endDate": end, "isReserving": "true",
        "getDailyAvailability": "false", "partySize": party_size, "numEquipment": 1,
        "equipmentCategoryId": -32768, "subEquipmentCategoryId": -32768,
        "filterData": "[]",
    }
    url = BASE + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def available_keys(data):
    """Return sorted keys (site ids + child-map ids) currently available (code 0)."""
    keys = []
    for k, v in (data.get("resourceAvailabilities") or {}).items():
        if v and v[0].get("availability") == 0:
            keys.append("site:" + str(k))
    for k, v in (data.get("mapLinkAvailabilities") or {}).items():
        if v and v[0] == 0:
            keys.append("area:" + str(k))
    return sorted(keys)


def booking_url(rl, mp, start, end):
    nights = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days
    return ("https://camping.bcparks.ca/create-booking/results?"
            "resourceLocationId=%d&mapId=%d&searchTabGroupId=0&bookingCategoryId=0"
            "&startDate=%s&endDate=%s&nights=%d&isReserving=true"
            "&equipmentId=-32768&subEquipmentId=-32768" % (rl, mp, start, end, nights))


def notify(title, message, priority="urgent", click=None):
    if not NTFY_TOPIC:
        log.warning("NTFY_TOPIC not set, not sending: %s", title)
        return
    req = urllib.request.Request(
        "https://ntfy.sh/" + NTFY_TOPIC,
        data=message.encode(),
        headers={
            "User-Agent": UA,
            "Title": title,
            "Priority": priority,
            "Tags": "tent,rotating_light",
            "Click": click or "https://camping.bcparks.ca/create-booking",
        },
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=15).read()
        log.info("notified: %s", title)
    except Exception as e:
        log.error("ntfy failed: %s", e)


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


def main():
    setup_logging()
    parks, windows, stop_after, party_size = load_config()
    state = load_state()
    if not state.get("_started"):
        notify("BC Parks scanner is live",
               "Watching %d parks x %d windows for openings. "
               "This is a test notification - you're subscribed correctly."
               % (len(parks), len(windows)),
               priority="default")
        state["_started"] = True
        save_state(state)

    consecutive_errors = 0
    while datetime.now() < datetime.fromisoformat(stop_after):
        for name, rl, mp in parks:
            for label, start, end in windows:
                key = "%s|%s" % (name, label)
                try:
                    data = fetch_availability(mp, rl, start, end, party_size)
                    consecutive_errors = 0
                except Exception as e:
                    consecutive_errors += 1
                    log.error("%s fetch failed: %s", key, e)
                    if consecutive_errors >= 10:
                        log.error("10 consecutive errors, backing off 30 min")
                        time.sleep(1800)
                        consecutive_errors = 0
                    continue
                now_avail = available_keys(data)
                prev_avail = state.get(key, [])
                new = [k for k in now_avail if k not in prev_avail]
                if new:
                    log.info("OPENING %s -> %s", key, new)
                    notify("OPENING: %s (%s)" % (name, label),
                           "%d spot(s) just opened at %s for %s. "
                           "Tap to open the booking page with dates pre-filled - book NOW."
                           % (len(new), name, label),
                           click=booking_url(rl, mp, start, end))
                state[key] = now_avail
                time.sleep(1.5 + random.random())
        save_state(state)
        log.info("cycle done, all parks checked")
        time.sleep(POLL_SECONDS + random.randint(0, 60))
    log.info("past %s, scanner exiting", stop_after)
    notify("BC Parks scanner finished", "Scan window ended; the scanner shut itself down.",
           priority="default")


if __name__ == "__main__":
    main()
