"""Offline integration tests: full engine cycle with a FAKE fetcher (no network).

Exercises run_cycle end-to-end: manual picks entry, price update, rung fire,
lamp close, history/flame/watchlist/state files, picks consumption,
auto-select with fake profiles+boosts.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from engine import config as cfgmod
from engine.engine import run_cycle, State
from engine.feeds import Feeds

T0 = 1_797_000_000.0


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload


class FakeWorld:
    """Route table: url-substring → payload. Plus throttle bypass."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append(url)
        for frag, payload in self.routes.items():
            if frag in url:
                if isinstance(payload, Exception):
                    raise payload
                if callable(payload):
                    return payload(url)
                return FakeResponse(payload)
        return FakeResponse(None, status=404)


def build_cfg(tmp, gt_key=None):
    cfg_path = os.path.join(tmp, "config.json")
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
        base = json.load(f)
    base["ds_min_seconds_between_calls"] = 0
    base["gt_min_seconds_between_calls"] = 0
    base["auto_select"] = False
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(base, f)
    cfg = cfgmod.load_config(cfg_path)
    cfg["_gt_pro_key"] = gt_key
    return cfg


def ds_pair(addr, price, liq=500_000.0, buys=500, sells=300, sym="WIF",
            chain="solana", quote="SOL", quote_addr="So11111111111111111111111111111111111111112"):
    return {
        "chainId": chain, "dexId": "raydium", "pairAddress": "PAIR_" + addr[:6],
        "url": "https://dexscreener.com/x", "baseToken": {"address": addr, "name": sym, "symbol": sym},
        "quoteToken": {"address": quote_addr, "symbol": quote},
        "priceUsd": str(price), "priceChange": {"h1": 0, "h6": 0, "h24": 0},
        "volume": {"h1": 1000, "h6": 2000, "h24": 50000},
        "liquidity": {"base": 1, "quote": 2, "usd": liq},
        "fdv": 1_000_000, "marketCap": 1_000_000,
        "pairCreatedAt": int((T0 - 7200) * 1000),
        "txns": {"m5": {"buys": 1, "sells": 0}, "h1": {"buys": 10, "sells": 5},
                 "h6": {"buys": 20, "sells": 10}, "h24": {"buys": buys, "sells": sells}},
    }


def ds_pair_auto(addr, price, **kw):
    """Like ds_pair but pairCreatedAt is FRESH (wall-clock now − 6h) so
    auto-select age filters pass regardless of when the tests run."""
    import time as _t
    p = ds_pair(addr, price, **kw)
    p["pairCreatedAt"] = int((_t.time() - 6 * 3600) * 1000)
    return p


class FakeFetcherBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cockpit_test_")
        self.data_dir = os.path.join(self.tmp, "data")
        os.makedirs(self.data_dir)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_with(self, routes, now=T0, gt_key=None, auto=False, picks=None):
        cfg = build_cfg(self.tmp, gt_key=gt_key)
        cfg["_data_dir"] = self.data_dir
        cfg["auto_select"] = auto
        if picks is not None:
            with open(os.path.join(self.tmp, "picks.json"), "w") as f:
                json.dump({"picks": picks}, f)
        else:
            with open(os.path.join(self.tmp, "picks.json"), "w") as f:
                json.dump({"picks": []}, f)
        world = FakeWorld(routes)
        feeds_obj = Feeds(cfg, fetcher=world)
        meta = run_cycle(cfg, feeds_obj, now=now, prev_state=None)
        return meta, world


class TestCycleManualEntry(unittest.TestCase if False else FakeFetcherBase):
    WIF = "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"

    def test_entry_and_picks_consumed(self):
        routes = {
            "search?q=dogwifhat": {"pairs": [ds_pair(self.WIF, 0.10)]},
            "tokens/v1/solana/": [ds_pair(self.WIF, 0.21)],  # 2.1x next cycle
        }
        meta, world = self.run_with(routes, picks=[{"search": "dogwifhat"}])
        pos_file = json.load(open(os.path.join(self.data_dir, "positions.json")))
        self.assertEqual(len(pos_file["positions"]), 1)
        p = pos_file["positions"][0]
        self.assertEqual(p["symbol"], "WIF")
        self.assertEqual(p["source"], "manual")
        self.assertAlmostEqual(p["entry_price"], 0.10)  # entry at pick-poll price
        # Entry cycle evaluates against the ENTRY snapshot (no same-cycle
        # lamp-2 false positive) → no rung fires on day 0 even if the batch
        # quote already shows 2.1x.
        self.assertEqual(p["fired_rungs"], [])
        self.assertAlmostEqual(p["entry_snapshot"]["priceUsd"], 0.10)
        # picks consumed
        picks_after = json.load(open(os.path.join(self.tmp, "picks.json")))
        self.assertEqual(picks_after["picks"], [])
        # flame ties: bankroll = 1000 + realised(0) - stake_remaining(25)
        flame = json.load(open(os.path.join(self.data_dir, "flame.json")))
        self.assertAlmostEqual(flame["bankroll"], 975.0)
        self.assertEqual(len(flame["sparkline"]), 1)
        # state + log written
        self.assertTrue(os.path.isfile(os.path.join(self.data_dir, "state.json")))
        self.assertTrue(os.path.isfile(os.path.join(self.data_dir, "log.jsonl")))
        log_lines = [json.loads(l) for l in open(os.path.join(self.data_dir, "log.jsonl"))]
        self.assertEqual(len(log_lines), 1)
        self.assertTrue(any(a.startswith("no action") for a in log_lines[0]["positions"][0]["actions"]))

    def test_lamp2_close_flows_to_history(self):
        routes = {
            "search?q=popcat": {"pairs": [ds_pair("POP1", 0.001, sym="POP")]},
            # cycle 1 prices entry at 0.001 liq 100k; cycle 2: liq 60k (price same)
        }
        # --- cycle 1: entry only
        r1 = {
            "search?q=popcat": {"pairs": [ds_pair("POP1", 0.001, sym="POP", liq=100_000)]},
            "tokens/v1/solana/": [ds_pair("POP1", 0.001, sym="POP", liq=100_000)],
        }
        meta1, _ = self.run_with(r1, now=T0, picks=[{"search": "popcat"}])
        self.assertEqual(len(meta1["log_entry"]["entries"]), 1)
        # --- cycle 2: liq -40% → lamp-2 red → close
        r2 = {
            "tokens/v1/solana/": [ds_pair("POP1", 0.0009, sym="POP", liq=60_000)],
        }
        world = FakeWorld(r2)
        cfg = build_cfg(self.tmp)
        cfg["_data_dir"] = self.data_dir
        feeds_obj = Feeds(cfg, fetcher=world)
        prev = json.load(open(os.path.join(self.data_dir, "state.json")))
        meta2 = run_cycle(cfg, feeds_obj, now=T0 + 3600, cycle_no=2, prev_state=prev)
        hist = json.load(open(os.path.join(self.data_dir, "history.json")))
        self.assertEqual(len(hist["closed"]), 1)
        rec = hist["closed"][0]
        self.assertEqual(rec["close_reason"], "lamp-2")
        self.assertIn("plan_result", rec)
        self.assertIn("hold_result", rec)
        # hold: 25 * 0.9 - 25 = -2.5
        self.assertAlmostEqual(rec["hold_result"]["pnl"], -2.5)
        self.assertFalse(rec["hold_result"]["win"])
        # positions now empty
        pos_file = json.load(open(os.path.join(self.data_dir, "positions.json")))
        self.assertEqual(pos_file["positions"], [])
        # flame: win_rate 0, bankroll = 1000 + 0 - 0 = 1000
        flame = json.load(open(os.path.join(self.data_dir, "flame.json")))
        self.assertEqual(flame["stats"]["positions_closed"], 1)
        self.assertEqual(flame["stats"]["win_rate"], 0.0)
        self.assertAlmostEqual(flame["bankroll"], 1000.0)
        self.assertEqual(len(flame["sparkline"]), 2)

    def test_auto_select_enters_with_reason(self):
        profiles = [{"chainId": "solana", "tokenAddress": "AUTO1",
                     "url": "https://x", "description": "d"}]
        boosts = [{"chainId": "solana", "tokenAddress": "AUTO1", "amount": 5,
                   "totalAmount": 10}]
        routes = {
            "token-profiles/latest/v1": profiles,
            "token-boosts/latest/v1": boosts,
            "tokens/v1/solana/": [ds_pair_auto("AUTO1", 0.5, sym="AUT", liq=200_000,
                                               buys=900, sells=200)],
        }
        meta, world = self.run_with(routes, auto=True)
        pos_file = json.load(open(os.path.join(self.data_dir, "positions.json")))
        self.assertEqual(len(pos_file["positions"]), 1)
        p = pos_file["positions"][0]
        self.assertEqual(p["source"], "auto")
        self.assertIn("profiles+boosts", p["source_reason"])
        self.assertIn("score=", p["source_reason"])
        wl = json.load(open(os.path.join(self.data_dir, "watchlist.json")))
        self.assertGreaterEqual(len(wl["candidates"]), 1)
        self.assertTrue(wl["candidates"][0]["passes"])


class TestStateFilesShape(FakeFetcherBase):
    def test_all_files_written_and_valid_json(self):
        WIF = "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"
        routes = {
            "search?q=dogwifhat": {"pairs": [ds_pair(WIF, 0.1)]},
            "tokens/v1/solana/": [ds_pair(WIF, 0.1)],
        }
        self.run_with(routes, picks=[{"search": "dogwifhat"}])
        for name in ["positions.json", "history.json", "watchlist.json",
                     "flame.json", "state.json"]:
            path = os.path.join(self.data_dir, name)
            self.assertTrue(os.path.isfile(path), name)
            json.load(open(path, encoding="utf-8"))  # raises if malformed
        state = json.load(open(os.path.join(self.data_dir, "state.json")))
        self.assertEqual(state["cycle_count"], 1)
        self.assertIn("feed_health", state)
        self.assertIn("config_echo", state)
        self.assertFalse(state["gt_pro_key_present"])


if __name__ == "__main__":
    unittest.main(verbosity=2)