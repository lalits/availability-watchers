"""Offline tests for the parsing and transition logic.

No network access: every test feeds synthetic data to the pure functions.
Run from the repo root with: python3 -m unittest discover -s tests
"""
import importlib.util
import json
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(rel):
    path = os.path.join(ROOT, "watchers", rel)
    name = os.path.splitext(os.path.basename(rel))[0]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def example(rel):
    with open(os.path.join(ROOT, "watchers", rel)) as f:
        return json.load(f)


class BCParksV1(unittest.TestCase):
    def setUp(self):
        self.m = load("bcparks/bcparks_scanner.py")

    def test_available_keys(self):
        data = {
            "resourceAvailabilities": {"-1": [{"availability": 0}], "-2": [{"availability": 1}], "-3": []},
            "mapLinkAvailabilities": {"-9": [0], "-8": [1]},
        }
        self.assertEqual(self.m.available_keys(data), ["area:-9", "site:-1"])
        self.assertEqual(self.m.available_keys({}), [])

    def test_booking_url_counts_nights(self):
        url = self.m.booking_url(-5, -6, "2030-08-02", "2030-08-05")
        self.assertIn("nights=3", url)
        self.assertIn("resourceLocationId=-5&mapId=-6", url)

    def test_example_config_loads(self):
        parks, windows, stop_after, party = self.m.load_config(
            os.path.join(ROOT, "watchers", "bcparks", "config.example.json"))
        self.assertTrue(all(len(p) == 3 for p in parks))
        self.assertTrue(all(len(w) == 3 for w in windows))
        self.assertEqual(party, 1)
        self.assertTrue(stop_after)


class BCParksV2(unittest.TestCase):
    def setUp(self):
        self.m = load("bcparks/bcparks_scanner_v2.py")
        self.meta = example("bcparks/sites_metadata.example.json")

    def test_classify(self):
        self.assertEqual(self.m.classify({"wf": True, "priv": 0}, "core"), (0, "LAKESIDE"))
        self.assertEqual(self.m.classify({"wf": False, "priv": 3}, "core"), (1, "PRIVATE INTERIOR"))
        self.assertEqual(self.m.classify({"wf": False, "priv": 2}, "core"), (2, "STANDARD"))

    def test_loop_targets_skip_walk_in(self):
        targets = self.m.loop_targets(self.meta)
        self.assertEqual(len(targets), 3)
        site_names = sorted(s["n"] for t in targets for s in t[5].values())
        self.assertEqual(site_names, ["12", "F7", "L1", "L2"])
        names = {t[4] for t in targets}
        self.assertEqual(names, {"Lakeside Loop", "Forest Loop", "Main Loop"})

    def test_priority(self):
        self.assertEqual(self.m.priority_and_tags(2, True)[0], "high")
        self.assertEqual(self.m.priority_and_tags(2, False)[0], "default")
        self.assertEqual(self.m.priority_and_tags(0, False), ("max", "tent,ocean"))


class Checkfront(unittest.TestCase):
    def setUp(self):
        self.m = load("checkfront/private_camp_scanner.py")

    def test_list_view(self):
        html = ('<div id="cf-item-data-1"><h2>Site A (Base Price for 2)</h2>'
                '<span class="cf-item-status AVAILABLE"></span></div>'
                '<div id="cf-item-data-2"><h2>Site B</h2>'
                '<span class="cf-item-status SOLDOUT"></span></div>')
        self.assertEqual(self.m.available_sites(html, ""), ["Site A"])

    def test_grid_view(self):
        self.assertEqual(self.m.available_sites("Nothing available for the dates selected", "H"), [])
        html = ("<div class=\"cf-item-data x\"><span class='grid-h2 ct'>River 1</span>"
                "<a class=\"cf-btn-book\">Book</a></div>"
                "<div class=\"cf-item-data x\"><span class='grid-h2 ct'>River 2</span>"
                "<span class=\"cf-upcoming-date\"></span><a class=\"cf-btn-book\">Book</a></div>")
        self.assertEqual(self.m.available_sites(html, "H"), ["River 1"])

    def test_grid_view_unparsed_availability(self):
        out = self.m.available_sites("<p>something else</p>", "H")
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].startswith("(category shows availability"))

    def test_example_config_loads(self):
        targets, windows, stop_after = self.m.load_config(
            os.path.join(ROOT, "watchers", "checkfront", "config.example.json"))
        self.assertTrue(all(len(t) == 5 for t in targets))
        self.assertEqual(len(windows), 2)


class RecGov(unittest.TestCase):
    def setUp(self):
        self.m = load("recgov/recgov_scanner.py")

    def test_nights(self):
        self.assertEqual(self.m.nights("2030-08-02", "2030-08-04"), ["2030-08-02", "2030-08-03"])

    def test_months_for(self):
        self.assertEqual(self.m.months_for([("2030-08-02", "2030-08-05")]), ["2030-08-01"])
        self.assertEqual(self.m.months_for([("2030-07-30", "2030-08-02")]), ["2030-07-01", "2030-08-01"])

    def test_open_sites(self):
        ok = "Available"
        sites = {
            "1": {"site": "A01", "loop": "A", "campsite_type": "STANDARD NONELECTRIC",
                  "availabilities": {"2030-08-02T00:00:00Z": ok, "2030-08-03T00:00:00Z": ok,
                                     "2030-08-04T00:00:00Z": "Reserved"}},
            "2": {"site": "G1", "campsite_type": "GROUP STANDARD",
                  "availabilities": {"2030-08-02T00:00:00Z": ok, "2030-08-03T00:00:00Z": ok}},
            "3": {"site": "M1", "campsite_type": "MANAGEMENT",
                  "availabilities": {"2030-08-02T00:00:00Z": ok, "2030-08-03T00:00:00Z": ok}},
        }
        windows = [("2030-08-02", "2030-08-04"), ("2030-08-02", "2030-08-05")]
        out = self.m.open_sites(sites, windows)
        self.assertEqual(list(out), ["1|2030-08-02|2030-08-04"])
        self.assertIn("Site A01 (A)", out["1|2030-08-02|2030-08-04"])

    def test_scan_merges_months(self):
        ok = "Available"
        pages = {
            "2030-07-01": {"campsites": {"1": {"site": "A01", "availabilities": {"2030-07-31T00:00:00Z": ok}}}},
            "2030-08-01": {"campsites": {"1": {"site": "A01", "availabilities": {"2030-08-01T00:00:00Z": ok}}}},
        }
        self.m.fetch_month = lambda cid, month: pages[month]
        out = self.m.scan("0", [("2030-07-31", "2030-08-02")])
        self.assertEqual(list(out), ["1|2030-07-31|2030-08-02"])


class MacStudio(unittest.TestCase):
    def setUp(self):
        self.m = load("mac_studio/mac_studio_refurb_check.py")

    def test_studios_filters_and_flags_ultra(self):
        tiles = [
            {"title": "Refurbished Mac Studio Apple M2 Ultra", "partNumber": "X1",
             "filters": {"dimensions": {"refurbClearModel": "macstudio", "tsMemorySize": "64gb",
                                        "dimensionCapacity": "1tb"}},
             "price": {"currentPrice": {"raw_amount": "1.00"}, "priceCurrency": "CAD"},
             "productDetailsUrl": "/ca/shop/product/X1?fnode=abc"},
            {"title": "Refurbished MacBook Air", "partNumber": "X2",
             "filters": {"dimensions": {"refurbClearModel": "macbookair"}}},
        ]
        out = self.m.studios(tiles, "CA")
        self.assertEqual(list(out), ["CA|X1"])
        self.assertTrue(out["CA|X1"]["ultra"])
        self.assertEqual(out["CA|X1"]["url"], "https://www.apple.com/ca/shop/product/X1")

    def test_ram_ssd(self):
        self.assertEqual(self.m._ram_ssd("Apple Mac Studio 64GB RAM 1TB SSD"), ("64gb", "1tb"))
        self.assertEqual(self.m._ram_ssd("Apple Mac Studio"), ("?", "?"))


class PSStore(unittest.TestCase):
    def setUp(self):
        self.m = load("psstore/psvr2_price_check.py")

    def test_parse_price(self):
        html = '"price":{"__typename":"Price","basePrice":"$40.00","discountedPrice":"$10.00"'
        self.assertEqual(self.m.parse_price(html), ("$40.00", "$10.00", "-75%"))
        html = '"price":{"__typename":"Price","basePrice":"$40.00","discountedPrice":"$40.00"'
        self.assertEqual(self.m.parse_price(html), ("$40.00", "$40.00", None))
        self.assertEqual(self.m.parse_price("<html></html>"), (None, None, None))

    def test_example_config_loads(self):
        games = self.m.load_games(os.path.join(ROOT, "watchers", "psstore", "config.example.json"))
        self.assertTrue(all(len(g) == 3 for g in games))


class SkyYoke(unittest.TestCase):
    def test_name_pattern(self):
        m = load("skyyoke/skyyoke_check.py")
        self.assertTrue(m.SKY.search("Thrustmaster TCA Sky-Yoke Boeing Edition"))
        self.assertTrue(m.SKY.search("tca skyyoke"))
        self.assertFalse(m.SKY.search("Thrustmaster TCA Yoke Boeing Edition"))


if __name__ == "__main__":
    unittest.main()
