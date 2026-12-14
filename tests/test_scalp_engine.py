"""Offline integration tests for SCALP MODE engine cycles — FAKE fetcher, no network.

Exercises run_scalp_cycle end-to-end: intake (auto-select with scalp filters),
metric accumulation across cycles, dynamic exit with reasoning, close → history
with cost model, rotation into freed slots, flame scalp stats, bankroll netting.

Run: cd C:\\Work\\cockpit && python -m unittest discover -s tests -v
"""
import json
import os
import shutil
import sys
import tempfile
import time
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
                    out = payload(url)
                    # Callable routes may return a list (per-address pairs) or
                    # a FakeResponse — wrap lists.
                    if isinstance(out, list):
                        return FakeResponse(out)
                    return out
                return FakeResponse(payload)
        return FakeResponse(None, status=404)


def ds_pair(addr, price, sym="SCX", chain="solana", liq=200_000.0,
            buys=900, sells=200, vol_h1=8000.0, tx_h1_b=40, tx_h1_s=15,
            created_h_ago=6):
    return {
        "chainId": chain, "dexId": "raydium", "pairAddress": "PAIR_" + addr[:6],
        "url": "https://dexscreener.com/x",
        "baseToken": {"address": addr, "name": sym, "symbol": sym},
        "quoteToken": {"address": "So11111111111111111111111111111111111111112",
                       "symbol": "SOL"},
        "priceUsd": str(price), "priceChange": {"h1": 0, "h6": 0, "h24": 0},
        "volume": {"h1": vol_h1, "h6": 20000, "h24": 300000},
        "liquidity": {"base": 1, "quote": 2, "usd": liq},
        "fdv": 1_000_000, "marketCap": 1_000_000,
        "pairCreatedAt": int((time.time() - created_h_ago * 3600) * 1000),
        "txns": {"m5": {"buys": 1, "sells": 0},
                 "h1": {"buys": tx_h1_b, "sells": tx_h1_s},
                 "h6": {"buys": 100, "sells": 40},
                 "h24": {"buys": buys, "sells": sells}},
    }


def build_scalp_cfg(tmp, **scalp_over):
    cfg_path = os.path.join(tmp, "config.json")
    base = {"mode": "scalp", "auto_select": True,
            "ds_min_seconds_between_calls": 0, "gt_min_seconds_between_calls": 0}
    base.update(scalp_over)
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(base, f)
    cfg = cfgmod.load_config(cfg_path)
    cfg["_gt_pro_key"] = None
    return cfg


PROFILES = [{"chainId": "solana", "tokenAddress": "SCALPA1",
             "url": "https://x", "description": "d"}]
BOOSTS = [{"chainId": "solana", "tokenAddress": "SCALPA1", "amount": 5,
           "totalAmount": 10}]


class ScalpCycleBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cockpit_scalp_")
        self.data_dir = os.path.join(self.tmp, "data")
        os.makedirs(self.data_dir)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cycle(self, cfg, routes, now, cycle_no=1, prev_state=None):
        world = FakeWorld(routes)
        feeds_obj = Feeds(cfg, fetcher=world)
        meta = run_cycle(cfg, feeds_obj, now=now, cycle_no=cycle_no,
                         prev_state=prev_state)
        return meta, world


class TestScalpCycle(ScalpCycleBase):
    def test_entry_eval_exit_rotate_flame(self):
        cfg = build_scalp_cfg(self.tmp)
        cfg["_data_dir"] = self.data_dir

        routes_c1 = {
            "token-profiles/latest/v1": PROFILES,
            "token-boosts/latest/v1": BOOSTS,
            "tokens/v1/solana/": [ds_pair("SCALPA1", 1.0)],
        }
        # --- cycle 1: intake (warm-up eval on the entry snapshot)
        meta1, w1 = self.cycle(cfg, routes_c1, T0, cycle_no=1)
        self.assertEqual(meta1["mode"], "scalp")
        self.assertEqual(len(meta1["log_entry"]["entries"]), 1)
        entry = meta1["log_entry"]["entries"][0]
        self.assertIn("cost_model", entry)
        self.assertAlmostEqual(entry["cost_model"]["round_trip_total"], 1.0)
        # Position written with metric series + entry cost booked.
        pos_file = json.load(open(os.path.join(self.data_dir, "positions.json")))
        self.assertEqual(len(pos_file["positions"]), 1)
        p = pos_file["positions"][0]
        self.assertEqual(p["mode"], "scalp")
        self.assertAlmostEqual(p["stake_net"], 26.0)
        self.assertAlmostEqual(p["cost_paid"], 1.0)
        # Entry cycle: make_scalp_position seeds the entry point; intake runs
        # AFTER evaluation, so no second eval point exists yet.
        self.assertEqual(len(p["series"]["price"]), 1)
        # Bankroll: 1000 − 26 (stake_net at cost) = 974.
        self.assertAlmostEqual(meta1["bankroll"], 974.0)
        flame1 = json.load(open(os.path.join(self.data_dir, "flame.json")))
        self.assertAlmostEqual(flame1["bankroll"], 974.0)
        self.assertEqual(flame1["stats"]["rotation_count"], 0)

        # --- cycle 2: price collapses to 0.80 → stop-loss close + rotate in a
        # fresh candidate. NOTE: DS /tokens/v1 batch-commas the addresses, so
        # the router must branch on the LAST address in the url (the live one
        # is fetched in the same batch as the candidate scan).
        def route_c2(url):
            last = url.rstrip("/").split(",")[-1].split("/")[-1]
            if last == "SCALPA1":
                return [ds_pair("SCALPA1", 0.80)]
            return [ds_pair("SCALPB2", 0.50, sym="SCY")]

        routes_c2 = {
            "token-profiles/latest/v1": [
                {"chainId": "solana", "tokenAddress": "SCALPA1", "url": "x",
                 "description": "d"},
                {"chainId": "solana", "tokenAddress": "SCALPB2", "url": "x",
                 "description": "d"}],
            "token-boosts/latest/v1": BOOSTS,
            "tokens/v1/solana/": route_c2,
        }
        prev = json.load(open(os.path.join(self.data_dir, "state.json")))
        meta2, w2 = self.cycle(cfg, routes_c2, T0 + 600.0, cycle_no=2,
                               prev_state=prev)
        # The close happened with reasoning.
        closes = meta2["log_entry"]["closes"]
        self.assertEqual(len(closes), 1)
        cl = closes[0]
        self.assertEqual(cl["reason"], "stop-loss")
        self.assertIn("STOP-LOSS", cl["reasoning"])
        self.assertIn("cost_model", cl)
        self.assertAlmostEqual(cl["pnl"], cl["pnl"])  # present
        # History record carries the exit decision + cost model.
        hist = json.load(open(os.path.join(self.data_dir, "history.json")))
        self.assertEqual(len(hist["closed"]), 1)
        rec = hist["closed"][0]
        self.assertEqual(rec["close_reason"], "stop-loss")
        self.assertTrue(rec["exit_reasoning"])
        self.assertEqual(rec["exit_decision"]["action"], "stop-loss")
        self.assertIn("total_paid", rec["cost_model"])
        self.assertGreater(rec["cost_model"]["total_paid"], 1.0)
        # Rotation: a fresh candidate entered the freed slot.
        entries2 = meta2["log_entry"]["entries"]
        self.assertEqual(len(entries2), 1)
        self.assertIn("SCALPB2", entries2[0]["id"])
        # Live book: the new position only.
        pos_file = json.load(open(os.path.join(self.data_dir, "positions.json")))
        ids = [p["id"] for p in pos_file["positions"]]
        self.assertEqual(ids, ["solana:SCALPB2"])
        # Flame scalp stats.
        flame2 = json.load(open(os.path.join(self.data_dir, "flame.json")))
        stats = flame2["stats"]
        self.assertEqual(stats["rotation_count"], 1)
        self.assertEqual(stats["positions_closed"], 1)
        self.assertEqual(stats["wins"], 0)
        self.assertEqual(stats["losses"], 1)
        self.assertAlmostEqual(stats["win_rate"], 0.0)
        self.assertIsNotNone(stats["avg_hold_minutes"])
        self.assertAlmostEqual(stats["avg_hold_minutes"], 10.0)
        self.assertGreater(stats["fee_drag_total"], 1.0)
        self.assertIn("stop-loss", stats["close_reason_counts"])
        # Bankroll identity: 1000 + Σplan_pnl(closed) − Σstake_net(live).
        # Closed SCALPA1: entry 1.0 → 0.80 (−20%): gross 20.00, exit costs
        # 0.40×0.80+0.30 = 0.62, entry 1.00 → pnl −6.62. Live SCALPB2 at 26.0.
        pnl = rec["plan_result"]["pnl"]
        self.assertAlmostEqual(pnl, -6.62, places=2)
        live_cost = 26.0
        expected_br = 1000.0 + pnl - live_cost
        self.assertAlmostEqual(flame2["bankroll"], round(expected_br, 2), places=2)
        self.assertAlmostEqual(meta2["bankroll"], round(expected_br, 2), places=2)

    def test_scalp_filters_loosen_age_window(self):
        """A 40h-old pair passes the scalp filter (1–24h would fail 72h ladder
        but 40h is INSIDE scalp's window... use 30h: outside scalp max 24h →
        fails; and a 12h pair passes). Verify the override is applied."""
        cfg = build_scalp_cfg(self.tmp)
        cfg["_data_dir"] = self.data_dir
        # 30h-old pair → scalp filter (max 24h) rejects it.
        routes = {
            "token-profiles/latest/v1": PROFILES,
            "token-boosts/latest/v1": BOOSTS,
            "tokens/v1/solana/": [ds_pair("SCALPA1", 1.0, created_h_ago=30)],
        }
        meta, _ = self.cycle(cfg, routes, T0, cycle_no=1)
        self.assertEqual(len(meta["log_entry"]["entries"]), 0)
        wl = json.load(open(os.path.join(self.data_dir, "watchlist.json")))
        self.assertEqual(len(wl["candidates"]), 1)
        fails = " ".join(wl["candidates"][0]["filter_fails"])
        self.assertIn("age", fails)
        # Same pair at 12h → passes.
        routes2 = {
            "token-profiles/latest/v1": PROFILES,
            "token-boosts/latest/v1": BOOSTS,
            "tokens/v1/solana/": [ds_pair("SCALPA1", 1.0, created_h_ago=12)],
        }
        meta2, _ = self.cycle(cfg, routes2, T0 + 300.0, cycle_no=2)
        self.assertEqual(len(meta2["log_entry"]["entries"]), 1)

    def test_all_files_valid_json_scalp(self):
        cfg = build_scalp_cfg(self.tmp)
        cfg["_data_dir"] = self.data_dir
        routes = {
            "token-profiles/latest/v1": PROFILES,
            "token-boosts/latest/v1": BOOSTS,
            "tokens/v1/solana/": [ds_pair("SCALPA1", 1.0)],
        }
        self.cycle(cfg, routes, T0, cycle_no=1)
        # Cycle 2 with NO price route → the position logs "no price (skipped)"
        # (a valid decision shape) and the files all stay well-formed.
        meta2, _ = self.cycle(cfg, {
            "token-profiles/latest/v1": PROFILES,
            "token-boosts/latest/v1": BOOSTS,
        }, T0 + 300.0, cycle_no=2,
            prev_state=json.load(open(os.path.join(self.data_dir, "state.json"))))
        for name in ["positions.json", "history.json", "watchlist.json",
                     "flame.json", "state.json"]:
            path = os.path.join(self.data_dir, name)
            self.assertTrue(os.path.isfile(path), name)
            json.load(open(path, encoding="utf-8"))
        state = json.load(open(os.path.join(self.data_dir, "state.json")))
        self.assertEqual(state["mode"], "scalp")
        log_lines = [json.loads(l) for l in
                     open(os.path.join(self.data_dir, "log.jsonl"))]
        self.assertEqual(len(log_lines), 2)
        self.assertEqual(log_lines[0]["mode"], "scalp")
        # Per-position log carries the reasoning + target + score.
        # Cycle 1 is intake-only (entries happen after evaluation); cycle 2
        # evaluates the position — check its log line carries decision fields.
        log2 = [json.loads(l) for l in
                open(os.path.join(self.data_dir, "log.jsonl"))][1]
        pl = log2["positions"][0]
        self.assertIn("actions", pl)
        self.assertTrue(any("HOLD" in a or "warm-up" in a or "STOP" in a
                            or "no price" in a for a in pl["actions"]))
        self.assertIn("target_pct", pl)
        self.assertIn("score", pl)


if __name__ == "__main__":
    unittest.main(verbosity=2)