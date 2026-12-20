#!/usr/bin/env python3
"""Daily multi-retailer check: alert when Thrustmaster TCA Sky Yoke is buyable.
Sources: Best Buy CA API, Newegg CA, Amazon CA. Notifies dedicated shopping
ntfy topic. Silent unless a new hit appears."""
import json, os, re, urllib.parse, urllib.request

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
NTFY = os.environ.get("NTFY_TOPIC", "")  # ntfy.sh topic, keep it private
HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "skyyoke_state.json")
SKY = re.compile(r"sky[\s\-]*yoke", re.I)

def http(url, accept="text/html"):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept,
        "Accept-Language": "en-CA,en;q=0.9"})
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")

def check_bestbuy():
    url = ("https://www.bestbuy.ca/api/v2/json/search?" +
           urllib.parse.urlencode({"query": "thrustmaster tca sky yoke", "lang": "en-CA"}))
    d = json.loads(http(url, "application/json"))
    hits = []
    for p in d.get("products") or []:
        if SKY.search(p.get("name") or ""):
            hits.append(("BestBuy: %s ($%s)" % (p["name"], p.get("salePrice")),
                         "https://www.bestbuy.ca" + (p.get("productUrl") or "")))
    return hits

def check_newegg():
    # query WITHOUT 'sky' so a match in the body means a real product mention
    body = http("https://www.newegg.ca/p/pl?d=thrustmaster+yoke")
    if SKY.search(body):
        return [("Newegg CA search mentions Sky Yoke",
                 "https://www.newegg.ca/p/pl?d=thrustmaster+sky+yoke")]
    return []

def check_amazon():
    body = http("https://www.amazon.ca/s?k=thrustmaster+yoke")
    if "captcha" in body.lower():
        return []
    if SKY.search(body):
        return [("Amazon.ca search mentions Sky Yoke",
                 "https://www.amazon.ca/s?k=thrustmaster+sky+yoke")]
    return []

def main():
    try:
        state = json.load(open(STATE))
    except Exception:
        state = {"seen": []}
    hits = []
    for fn in (check_bestbuy, check_newegg, check_amazon):
        try:
            hits += fn()
        except Exception:
            pass  # silent on per-source errors; daily retry
    new = [h for h in hits if h[1] not in state["seen"]]
    if new:
        msg = "TCA Sky Yoke sighting:\n" + "\n".join("%s -> %s" % h for h in new)
        if not NTFY:
            print("NTFY_TOPIC not set, not sending:\n" + msg)
            return  # state untouched, so the hit alerts once a topic is set
        req = urllib.request.Request("https://ntfy.sh/" + NTFY, data=msg.encode(),
            headers={"User-Agent": UA, "Title": "TCA Sky Yoke is BUYABLE",
                     "Priority": "high", "Tags": "airplane,shopping_cart",
                     "Click": new[0][1]}, method="POST")
        urllib.request.urlopen(req, timeout=15).read()
        state["seen"] += [h[1] for h in new]
        json.dump(state, open(STATE, "w"))

if __name__ == "__main__":
    main()
