#!/usr/bin/env python3
"""Mac Studio watcher: Apple CA + US refurb stores, Best Buy CA
(open box / refurb), and OWC used Macs.

Apple grids poll every ~90s; Best Buy and OWC every 3rd cycle (~5 min).
Any Mac Studio with an Ultra chip alerts URGENT; any other Mac Studio
gets a low-priority FYI ping (a drop happening is itself useful signal).
Alerts go to the shopping ntfy topic. Stdlib only, Python 3.8+.
"""
import json, logging, os, random, re, time, urllib.parse, urllib.request

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")  # ntfy.sh topic, keep it private
URL = "https://www.apple.com/ca/shop/refurbished/mac"
STORES = [
    ("CA", "https://www.apple.com/ca/shop/refurbished/mac"),
    ("US", "https://www.apple.com/shop/refurbished/mac"),
]
POLL_SECONDS = 90
JITTER = 30

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, "macstudio_state.json")
LOG_FILE = os.path.join(HERE, "macstudio.log")

log = logging.getLogger("macstudio")


def setup_logging():
    logging.basicConfig(level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler()])


def fetch_tiles(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "text/html", "Accept-Language": "en-CA"})
    html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    i = html.find('"tiles":[')
    if i < 0:
        raise ValueError("tiles JSON not found in page (%d bytes)" % len(html))
    start = i + len('"tiles":')
    depth = 0
    for j in range(start, len(html)):
        if html[j] == "[":
            depth += 1
        elif html[j] == "]":
            depth -= 1
            if depth == 0:
                break
    return json.loads(html[start:j + 1])


def studios(tiles, store):
    out = {}
    for t in tiles:
        dims = (t.get("filters") or {}).get("dimensions") or {}
        title = t.get("title") or ""
        if dims.get("refurbClearModel") != "macstudio" and "Mac Studio" not in title:
            continue
        part = t.get("partNumber") or (t.get("omnitureModel") or {}).get("partNumber") or title
        part = store + "|" + part
        price = t.get("price") or {}
        cur = price.get("currentPrice") or {}
        amount = cur.get("raw_amount") or cur.get("amount")
        url = t.get("productDetailsUrl") or ""
        if url and not url.startswith("http"):
            url = "https://www.apple.com" + url.split("?")[0]
        out[part] = {
            "store": store,
            "currency": price.get("priceCurrency") or ("USD" if store == "US" else "CAD"),
            "title": title,
            "ultra": bool(re.search(r"\bUltra\b", title, re.I)),
            "ram": dims.get("tsMemorySize", "?"),
            "ssd": dims.get("dimensionCapacity", "?"),
            "price": amount,
            "url": url,
        }
    return out


def _ram_ssd(name):
    ram = re.search(r"(\d+)\s*GB RAM", name, re.I)
    ssd = re.search(r"(\d+(?:\.\d+)?\s*(?:TB|GB))(?:\s*SSD|\s*/)", name, re.I)
    return (ram.group(1) + "gb" if ram else "?"), (ssd.group(1).replace(" ", "").lower() if ssd else "?")


def bestbuy_studios():
    url = ("https://www.bestbuy.ca/api/v2/json/search?" +
           urllib.parse.urlencode({"query": "apple mac studio", "lang": "en-CA", "pageSize": 100}))
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    d = json.load(urllib.request.urlopen(req, timeout=30))
    out = {}
    for p in d.get("products") or []:
        name = p.get("name") or ""
        if "mac studio" not in name.lower():
            continue
        part = "BBY|" + str(p.get("sku"))
        ram, ssd = _ram_ssd(name)
        out[part] = {
            "store": "BestBuy-CA",
            "currency": "CAD",
            "title": name,
            "ultra": bool(re.search(r"\bUltra\b", name, re.I)),
            "ram": ram, "ssd": ssd,
            "price": p.get("salePrice"),
            "url": "https://www.bestbuy.ca" + (p.get("productUrl") or ""),
        }
    return out


def owc_studios():
    url = ("https://fm1fcg.a.searchspring.io/api/search/search.json?" +
           urllib.parse.urlencode({"siteId": "fm1fcg", "q": "mac studio",
                                   "resultsFormat": "native", "resultsPerPage": 50}))
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    d = json.load(urllib.request.urlopen(req, timeout=30))
    out = {}
    for r in d.get("results") or []:
        name = r.get("name") or ""
        if not name.lower().startswith("apple mac studio"):
            continue  # skip accessories (NewerTech stands etc.)
        part = "OWC|" + str(r.get("sku") or r.get("uid"))
        ram, ssd = _ram_ssd(name)
        out[part] = {
            "store": "OWC",
            "currency": "USD",
            "title": name,
            "ultra": bool(re.search(r"\bUltra\b", name, re.I)),
            "ram": ram, "ssd": ssd,
            "price": r.get("price"),
            "url": r.get("url") or "https://eshop.macsales.com",
        }
    return out


def notify(title, message, priority, click, tags):
    if not NTFY_TOPIC:
        log.warning("NTFY_TOPIC not set, not sending: %s", title)
        return
    req = urllib.request.Request("https://ntfy.sh/" + NTFY_TOPIC,
        data=message.encode(),
        headers={"User-Agent": UA, "Title": title, "Priority": priority,
                 "Tags": tags, "Click": click or URL},
        method="POST")
    try:
        urllib.request.urlopen(req, timeout=15).read()
        log.info("notified: %s", title)
    except Exception as e:
        log.error("ntfy failed: %s", e)


def load_state():
    try:
        return json.load(open(STATE_FILE))
    except Exception:
        return {}


def main():
    setup_logging()
    state = load_state()
    if not state.get("_started"):
        notify("Mac Studio refurb watcher live",
               "Polling Apple CA + US refurb stores (~90s) and Best Buy CA + OWC (~5 min). "
               "Ultra chips = urgent, other Mac Studios = FYI ping.",
               "default", URL, "white_check_mark")
        state["_started"] = True
        json.dump(state, open(STATE_FILE, "w"))
    errors = 0
    cycle = 0
    third_party = {}
    while True:
        cycle += 1
        if cycle % 3 == 1:  # Best Buy + OWC every 3rd cycle (~5 min)
            third_party = {}
            for fn in (bestbuy_studios, owc_studios):
                try:
                    third_party.update(fn())
                except Exception as e:
                    log.error("%s failed: %s", fn.__name__, e)
                time.sleep(1 + random.random() * 2)
        try:
            found = {}
            for store, url in STORES:
                found.update(studios(fetch_tiles(url), store))
                time.sleep(2 + random.random() * 3)
            found.update(third_party)
            errors = 0
        except Exception as e:
            errors += 1
            log.error("fetch failed (%d consecutive): %s", errors, e)
            if errors == 40:
                notify("Mac Studio watcher: fetch failing",
                       "40 consecutive failures - Apple page may have changed or IP throttled. "
                       "Last error: %s" % e, "low", URL, "warning")
            time.sleep(min(POLL_SECONDS * (2 if errors > 5 else 1), 600) + random.random() * JITTER)
            continue
        prev = set(state.get("present", []))
        now = set(found)
        for part in sorted(now - prev):
            s = found[part]
            price = ("$%s %s" % (s["price"], s["currency"])) if s["price"] else "price unknown"
            spec = "[%s] %s | RAM %s | SSD %s | %s | %s" % (
                s["store"], s["title"], s["ram"], s["ssd"], price, part.split("|", 1)[1])
            if s["ultra"]:
                notify("MAC STUDIO ULTRA IN STOCK (%s)" % s["store"],
                       spec + ". BUY NOW - gone in minutes.",
                       "urgent", s["url"], "rotating_light,desktop_computer")
            else:
                notify("Mac Studio refurb appeared (FYI, %s)" % s["store"], spec, "low",
                       s["url"], "desktop_computer")
            log.info("NEW %s -> %s", part, spec)
        for part in sorted(prev - now):
            log.info("GONE %s", part)
        if now != prev:
            state["present"] = sorted(now)
            json.dump(state, open(STATE_FILE, "w"))
        log.info("cycle: %d studios (%d ultra) across Apple CA/US + BBY + OWC",
                 len(now), sum(1 for s in found.values() if s["ultra"]))
        time.sleep(POLL_SECONDS + random.random() * JITTER)


if __name__ == "__main__":
    main()
