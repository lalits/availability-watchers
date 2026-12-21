#!/usr/bin/env python3
"""PSVR2 games price tracker - PS Store CA.

Daily check of the games in config.json (see config.example.json). Alerts an
ntfy topic when a game goes on sale, the sale price changes, or a sale ends
for a game that was discounted. Silent otherwise. Stdlib only.
"""
import json, os, re, time, urllib.request

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
NTFY = os.environ.get("NTFY_TOPIC", "")  # ntfy.sh topic, keep it private
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.environ.get("WATCHER_CONFIG") or os.path.join(HERE, "config.json")
STATE = os.path.join(HERE, "psvr2_state.json")

def load_games(path=CONFIG_FILE):
    """Return [(short label, category, product id)] from the config file."""
    with open(path) as f:
        cfg = json.load(f)
    return [(g["label"], g.get("category", ""), g["product_id"]) for g in cfg["games"]]

def parse_price(html):
    """Returns (basePrice, discountedPrice, pctOff) as ('$49.99', '$12.49', '-75%')."""
    blocks = re.findall(r'"price":\{"__typename":"Price","basePrice":"([^"]+)","discountedPrice":"([^"]+)"', html)
    dollar = [(b, d) for b, d in blocks if b.startswith("$") and d.startswith("$")]
    if not dollar:
        return None, None, None
    base, disc = dollar[0]
    pct = None
    try:
        b = float(base.replace("$", "").replace(",", ""))
        dv = float(disc.replace("$", "").replace(",", ""))
        if dv < b:
            pct = "-%d%%" % round((1 - dv / b) * 100)
    except ValueError:
        pass
    return base, disc, pct

def fetch_price(pid):
    url = "https://store.playstation.com/en-ca/product/" + pid
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
    return parse_price(html)

def notify(title, msg, prio="default", tags="video_game", click=None):
    if not NTFY:
        print("NTFY_TOPIC not set, not sending: %s\n%s" % (title, msg))
        return
    req = urllib.request.Request("https://ntfy.sh/" + NTFY, data=msg.encode(),
        headers={"User-Agent": UA, "Title": title, "Priority": prio, "Tags": tags,
                 "Click": click or "https://store.playstation.com/en-ca/"},
        method="POST")
    urllib.request.urlopen(req, timeout=15).read()

def main():
    GAMES = load_games()
    try:
        state = json.load(open(STATE))
    except Exception:
        state = {}
    if not state:
        lines = []
        for label, cat, pid in GAMES:
            try:
                base, disc, pct = fetch_price(pid)
            except Exception:
                time.sleep(2)
                continue
            if not base:
                continue
            on_sale = disc and disc != base
            cur = disc if on_sale else base
            lines.append("%s: %s%s" % (label, cur, " (%s, was %s)" % (pct, base) if on_sale else ""))
            state[pid] = cur
            time.sleep(2.5)
        notify("PSVR2 price tracker live - %d games" % len(lines),
               "\n".join(lines) + "\nDaily check; alerts only on sale changes.",
               prio="default", tags="white_check_mark,video_game")
        json.dump(state, open(STATE, "w"))
        return
    for label, cat, pid in GAMES:
        try:
            base, disc, pct = fetch_price(pid)
        except Exception:
            time.sleep(2)
            continue
        if not base:
            continue
        on_sale = disc and disc != base
        prev = state.get(pid)
        cur = disc if on_sale else base
        url = "https://store.playstation.com/en-ca/product/" + pid
        if on_sale and cur != prev:
            big = pct and int(re.sub(r"\D", "", pct) or 0) >= 50
            notify("SALE: %s %s" % (label, pct or ""),
                   "%s (%s): %s -> %s. Tap to open PS Store." % (label, cat, base, cur),
                   prio="high" if big else "default",
                   tags="moneybag,video_game" if big else "video_game", click=url)
        elif not on_sale and prev and prev != base:
            notify("Sale ended: %s" % label,
                   "%s back to %s." % (label, base), prio="min", tags="x", click=url)
        state[pid] = cur
        time.sleep(2.5)
    json.dump(state, open(STATE, "w"))

if __name__ == "__main__":
    main()
