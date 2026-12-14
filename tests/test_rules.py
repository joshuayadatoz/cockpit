"""Offline unit tests for the cockpit rule engine — SYNTHETIC series, no network.

Run: cd C:\\Work\\cockpit && python -m unittest discover -s tests -v
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)  # cockpit/
sys.path.insert(0, ROOT)

from engine import config as cfgmod
from engine import rules as R
from engine import feeds as F

DAY = 86400.0
HOUR = 3600.0
T0 = 1_797_000_000.0  # arbitrary epoch seconds


def make_cfg(**overrides):
    cfg = cfgmod.deep_merge(cfgmod.DEFAULTS, overrides)
    cfg["_config_path"] = os.path.join(ROOT, "config.json")
    cfg["_cockpit_dir"] = ROOT
    cfg["_data_dir"] = os.path.join(ROOT, "data")
    cfg["_gt_pro_key"] = None
    return cfg


def make_token(price=1.0, liq=100_000.0, chain="solana", addr="TOK1", **kw):
    tok = {
        "chainId": chain, "tokenAddress": addr, "pairAddress": "PAIR1",
        "symbol": "TOK", "tokenName": "Test Token", "dexId": "raydium",
        "url": "https://dexscreener.com/x", "priceUsd": price,
        "liquidity_usd": liq, "fdv": 1_000_000.0, "volume_h24": 200_000.0,
        "txns_h24_buys": 500, "txns_h24_sells": 300,
        "pairCreatedAt": T0 - 2 * HOUR, "quoteSymbol": "SOL",
    }
    tok.update(kw)
    return tok


def mkpos(cfg=None, price=1.0, now=T0, **kw):
    cfg = cfg or make_cfg()
    tok = make_token(price=price, **kw)
    return R.make_position(tok, cfg, now, source="test", reason="unit test"), cfg


def obs(price=None, liq=None, buys=None, sells=None, gt_info=None):
    return {"price": price, "liquidity_usd": liq, "txns_h24_buys": buys,
            "txns_h24_sells": sells, "gt_info": gt_info}


class TestLadder(unittest.TestCase):
    def test_rung1_fires_at_2x_once(self):
        pos, cfg = mkpos()
        ev = R.update_price(pos, 2.0, T0 + HOUR)
        self.assertEqual(len(ev), 1)
        self.assertEqual(pos["fired_rungs"], ["r1-at-2x"])
        # realised = 0.5*25*(2-1) = 12.5
        self.assertAlmostEqual(pos["realised"], 12.5)
        self.assertAlmostEqual(pos["units"], 0.5)
        self.assertAlmostEqual(pos["stake_remaining"], 12.5)
        # refire guard: price stays 2x, no new events
        ev2 = R.update_price(pos, 2.0, T0 + 2 * HOUR)
        self.assertEqual(ev2, [])
        ev3 = R.update_price(pos, 3.9, T0 + 3 * HOUR)
        self.assertEqual(ev3, [])
        self.assertAlmostEqual(pos["realised"], 12.5)

    def test_full_ladder_math(self):
        pos, cfg = mkpos()
        R.update_price(pos, 2.0, T0 + HOUR)    # 50% -> realised 12.5
        R.update_price(pos, 4.0, T0 + 2 * HOUR)  # 25% -> realised += .25*25*3=18.75 -> 31.25
        R.update_price(pos, 10.0, T0 + 3 * HOUR)  # 15% -> realised += .15*25*9=33.75 -> 65.0
        self.assertEqual(pos["fired_rungs"], ["r1-at-2x", "r2-at-4x", "r3-at-10x"])
        self.assertAlmostEqual(pos["realised"], 65.0)
        self.assertAlmostEqual(pos["units"], 0.10)
        self.assertAlmostEqual(pos["stake_remaining"], 2.5)
        self.assertTrue(pos["trail_armed"])
        self.assertEqual(pos["next_rung"], "moonbag")

    def test_gap_jump_fires_all_rungs_in_order(self):
        pos, cfg = mkpos()
        ev = R.update_price(pos, 11.0, T0 + HOUR)  # 1x -> 11x in one cycle
        labels = [e["rung"] for e in ev]
        self.assertEqual(labels, ["r1-at-2x", "r2-at-4x", "r3-at-10x"])
        self.assertEqual(pos["fired_rungs"], ["r1-at-2x", "r2-at-4x", "r3-at-10x"])

    def test_peak_tracks_max(self):
        pos, cfg = mkpos()
        R.update_price(pos, 3.0, T0 + HOUR)
        R.update_price(pos, 2.5, T0 + 2 * HOUR)
        R.update_price(pos, 5.0, T0 + 3 * HOUR)
        self.assertAlmostEqual(pos["peak_price"], 5.0)


class TestStakeOut(unittest.TestCase):
    def test_stake_out_at_5x_once(self):
        pos, cfg = mkpos()
        R.update_price(pos, 5.0, T0 + HOUR)
        ev = R.check_stake_out(pos, 5.0, T0 + HOUR)
        self.assertIsNotNone(ev)
        self.assertTrue(pos["stake_out"])
        self.assertAlmostEqual(pos["stake_remaining"], 0.0)
        # once only
        self.assertIsNone(R.check_stake_out(pos, 6.0, T0 + 2 * HOUR))

    def test_stake_out_precedence_with_4x_rung_same_cycle(self):
        pos, cfg = mkpos()
        res = R.evaluate_position(pos, obs(price=5.2), T0 + HOUR, cfg)
        types = [e["type"] for e in res["events"]]
        self.assertIn("rung", types)          # 2x and 4x rungs fired in gap
        self.assertIn("stake-out", types)     # stake-out its own event
        self.assertEqual([e["rung"] for e in res["events"] if e["type"] == "rung"],
                         ["r1-at-2x", "r2-at-4x"])
        self.assertTrue(pos["stake_out"])

    def test_no_stake_out_below_5x(self):
        pos, cfg = mkpos()
        R.update_price(pos, 4.9, T0 + HOUR)
        self.assertIsNone(R.check_stake_out(pos, 4.9, T0 + HOUR))


class TestTrailStop(unittest.TestCase):
    def test_trail_armed_only_after_10x(self):
        pos, cfg = mkpos()
        R.update_price(pos, 2.0, T0 + HOUR)
        R.update_price(pos, 4.0, T0 + 2 * HOUR)
        # 9x peak then 30% pullback — NOT armed, no trail close
        R.update_price(pos, 9.0, T0 + 3 * HOUR)
        res = R.evaluate_position(pos, obs(price=6.0), T0 + 4 * HOUR, cfg)
        self.assertFalse(pos["trail_armed"])
        self.assertIsNone(res["closed"])

    def test_trail_fires_at_40pct_from_peak(self):
        pos, cfg = mkpos()
        R.update_price(pos, 10.0, T0 + HOUR)   # arms trail, peak=10
        self.assertTrue(pos["trail_armed"])
        R.update_price(pos, 20.0, T0 + 2 * HOUR)  # peak 20
        # 20*0.6 = 12 floor. 13 → no close
        res = R.evaluate_position(pos, obs(price=13.0), T0 + 3 * HOUR, cfg)
        self.assertIsNone(res["closed"])
        # 11.9 → close trail-stop
        res = R.evaluate_position(pos, obs(price=11.9), T0 + 4 * HOUR, cfg)
        self.assertIsNotNone(res["closed"])
        self.assertEqual(res["closed"]["close_reason"], "trail-stop")

    def test_trail_floor_exactly_at_boundary_closes(self):
        pos, cfg = mkpos()
        R.update_price(pos, 10.0, T0 + HOUR)
        R.update_price(pos, 20.0, T0 + 2 * HOUR)
        res = R.evaluate_position(pos, obs(price=12.0), T0 + 3 * HOUR, cfg)  # == floor
        self.assertEqual(res["closed"]["close_reason"], "trail-stop")


class TestTimeRules(unittest.TestCase):
    def test_72h_no_2x(self):
        pos, cfg = mkpos()
        # 71h, no rung → still open
        res = R.evaluate_position(pos, obs(price=1.5), T0 + 71 * HOUR, cfg)
        self.assertIsNone(res["closed"])
        # 73h → close 72h-no-2x
        res = R.evaluate_position(pos, obs(price=1.5), T0 + 73 * HOUR, cfg)
        self.assertEqual(res["closed"]["close_reason"], "72h-no-2x")

    def test_72h_spared_if_rung_fired(self):
        pos, cfg = mkpos()
        R.update_price(pos, 2.0, T0 + 10 * HOUR)  # rung fired at 10h
        res = R.evaluate_position(pos, obs(price=1.9), T0 + 100 * HOUR, cfg)
        self.assertIsNone(res["closed"])  # 2x happened → rule spared; <14d still

    def test_day14_expiry(self):
        pos, cfg = mkpos()
        R.update_price(pos, 2.0, T0 + HOUR)  # fire a rung so 72h rule can't win
        res = R.evaluate_position(pos, obs(price=1.8), T0 + 14 * DAY + HOUR, cfg)
        self.assertEqual(res["closed"]["close_reason"], "day-14-expiry")

    def test_day14_beats_nothing_at_boundary(self):
        # 13 days − 60s, a rung fired early so the 72h rule can't fire; flat price.
        pos, cfg = mkpos()
        R.update_price(pos, 2.0, T0 + HOUR)
        res = R.evaluate_position(pos, obs(price=2.0, buys=100, sells=100),
                                  T0 + 14 * DAY - 60, cfg)
        self.assertIsNone(res["closed"])


class TestLamp2LPDrain(unittest.TestCase):
    def test_lp_drain_20pct_red(self):
        pos, cfg = mkpos(price=1.0, liq=100_000.0)
        # baseline liq 100k from entry
        res = R.evaluate_position(pos, obs(price=1.0, liq=95_000.0, buys=10, sells=10),
                                  T0 + HOUR, cfg)
        self.assertIsNone(res["closed"])  # -5% not enough
        res = R.evaluate_position(pos, obs(price=1.0, liq=70_000.0, buys=10, sells=10),
                                  T0 + 2 * HOUR, cfg)
        # 95k -> 70k = -26.3% → lamp-2 red (note: liq_entry 100k → 70k = -30% also
        # trips lamp-3 APPROX, but lamp-2 is checked... both red; first reason wins
        # in reds order: lamp order 1,2,3 → lamp-2 first)
        self.assertIsNotNone(res["closed"])
        self.assertEqual(res["closed"]["close_reason"], "lamp-2")

    def test_lp_drain_baseline_rolls_forward(self):
        # balanced txns + entry liq 100k; watch lamp-2 in isolation.
        pos, cfg = mkpos(liq=100_000.0)
        reds = R.check_lamps(pos, obs(liq=90_000.0, buys=100, sells=100), T0 + HOUR, cfg)
        self.assertAlmostEqual(pos["lp_baseline"], 90_000.0)
        self.assertNotIn("lamp-2", [r["reason"] for r in reds])   # -10% vs 100k: green
        reds = R.check_lamps(pos, obs(liq=88_000.0, buys=100, sells=100), T0 + 2 * HOUR, cfg)
        self.assertNotIn("lamp-2", [r["reason"] for r in reds])   # -2.2% vs 90k: green
        reds = R.check_lamps(pos, obs(liq=66_000.0, buys=100, sells=100), T0 + 3 * HOUR, cfg)
        # -25% vs rolled baseline 88k → lamp-2 red (first in reds order)
        self.assertEqual([r["reason"] for r in reds][0], "lamp-2")


class TestLamp3Holders(unittest.TestCase):
    def test_lamp3_live_top10_rise_5pts(self):
        gt_entry = {"developer_address": "DEV1", "developer_holding_percentage": "5.0",
                    "holders": {"distribution_percentage": {"top_10": 30.0}}}
        cfg = make_cfg()
        cfg["_gt_pro_key"] = "k"
        pos = R.make_position(make_token(), cfg, T0, source="test", reason="t",
                              gt_info=gt_entry)
        self.assertEqual(pos["lamps"]["3-holders"]["mode"], "LIVE")
        self.assertAlmostEqual(pos["top10_entry"], 30.0)
        # +4.9pts → green
        gt2 = {"developer_address": "DEV1", "developer_holding_percentage": "5.0",
               "holders": {"distribution_percentage": {"top_10": 34.9}}}
        reds = R.check_lamps(pos, obs(gt_info=gt2), T0 + HOUR, cfg)
        self.assertNotIn("lamp-3", [r["reason"] for r in reds])
        # +5.0pts → red
        gt3 = {"developer_address": "DEV1", "developer_holding_percentage": "5.0",
               "holders": {"distribution_percentage": {"top_10": 35.0}}}
        reds = R.check_lamps(pos, obs(gt_info=gt3), T0 + 2 * HOUR, cfg)
        self.assertIn("lamp-3", [r["reason"] for r in reds])

    def test_lamp3_approx_sell_imbalance(self):
        pos, cfg = mkpos()  # keyless → APPROX
        self.assertEqual(pos["lamps"]["3-holders"]["mode"], "APPROX")
        # sells/buys = 2.0 exactly → red
        reds = R.check_lamps(pos, obs(buys=100, sells=200), T0 + HOUR, cfg)
        self.assertIn("lamp-3", [r["reason"] for r in reds])
        # ratio 1.5 → green
        pos2, _ = mkpos(addr="TOK2")
        reds = R.check_lamps(pos2, obs(buys=100, sells=150), T0 + HOUR, cfg)
        self.assertNotIn("lamp-3", [r["reason"] for r in reds])

    def test_lamp3_suppressed_on_entry_cycle(self):
        # Entry-cycle baseline: even a screaming APPROX reading must NOT close
        # (engine passes suppress_lamp3=True for positions entered this cycle).
        pos, cfg = mkpos(liq=100_000.0)
        res = R.evaluate_position(pos,
                                  obs(price=1.0, liq=100_000.0, buys=10, sells=500),
                                  T0, cfg, suppress_lamp3=True)
        self.assertIsNone(res["closed"])
        self.assertEqual(pos["lamps"]["3-holders"]["status"], "green")
        # next cycle, same sell-imbalance reading → lamp-3 red close
        res2 = R.evaluate_position(pos,
                                   obs(price=1.0, liq=100_000.0, buys=10, sells=500),
                                   T0 + HOUR, cfg)
        self.assertIsNotNone(res2["closed"])
        self.assertEqual(res2["closed"]["close_reason"], "lamp-3")

    def test_lamp3_approx_liq_shrink(self):
        pos, cfg = mkpos(liq=100_000.0)
        # liq entry 100k → 84k = -16% (≥15% shrink) → red even with balanced txns
        reds = R.check_lamps(pos, obs(liq=84_000.0, buys=100, sells=100), T0 + HOUR, cfg)
        self.assertIn("lamp-3", [r["reason"] for r in reds])


class TestLamp1Dev(unittest.TestCase):
    def _gt(self, addr="DEV1", pct="5.0", top10=30.0):
        return {"developer_address": addr, "developer_holding_percentage": pct,
                "holders": {"distribution_percentage": {"top_10": top10}}}

    def test_keyless_grey(self):
        pos, cfg = mkpos()
        self.assertEqual(pos["lamps"]["1-dev"]["status"], "grey")
        self.assertEqual(pos["dev_source"], "unknown")

    def test_dev_holding_drop_red(self):
        cfg = make_cfg()
        cfg["_gt_pro_key"] = "k"
        pos = R.make_position(make_token(), cfg, T0, source="t", reason="t",
                              gt_info=self._gt(pct="5.0"))
        # first cycle baseline already at entry; dev drops to 3% → red
        reds = R.check_lamps(pos, obs(gt_info=self._gt(pct="3.0")), T0 + HOUR, cfg)
        self.assertIn("lamp-1", [r["reason"] for r in reds])

    def test_dev_rotated_red(self):
        cfg = make_cfg()
        cfg["_gt_pro_key"] = "k"
        pos = R.make_position(make_token(), cfg, T0, source="t", reason="t",
                              gt_info=self._gt(addr="DEV1"))
        reds = R.check_lamps(pos, obs(gt_info=self._gt(addr="DEV2", pct="5.0")), T0 + HOUR, cfg)
        self.assertIn("lamp-1", [r["reason"] for r in reds])

    def test_dev_stable_green(self):
        cfg = make_cfg()
        cfg["_gt_pro_key"] = "k"
        pos = R.make_position(make_token(), cfg, T0, source="t", reason="t",
                              gt_info=self._gt())
        reds = R.check_lamps(pos, obs(gt_info=self._gt()), T0 + HOUR, cfg)
        self.assertEqual(reds, [])


class TestCloseMath(unittest.TestCase):
    def test_plan_vs_hold_rung_win(self):
        pos, cfg = mkpos(price=1.0)
        R.update_price(pos, 2.0, T0 + HOUR)  # sell 50% at 2x → realised 12.5
        # 4x is a RUNG target, not a close trigger: at T0+2h the 4x rung fires,
        # flat 4x at +3h closes nothing. Force the close via day-14 expiry at 4x.
        R.evaluate_position(pos, obs(price=4.0, buys=100, sells=100), T0 + 2 * HOUR, cfg)
        mid = R.evaluate_position(pos, obs(price=4.0, buys=100, sells=100), T0 + 3 * HOUR, cfg)
        self.assertIsNone(mid["closed"])  # documents: rung ≠ close
        res = R.evaluate_position(pos, obs(price=4.0, buys=100, sells=100),
                                  T0 + 15 * DAY, cfg)
        rec = res["closed"]
        self.assertEqual(rec["close_reason"], "day-14-expiry")
        # rungs: 2x (12.5) + 4x (18.75) = 31.25 realised; residual 0.25*25*4=25
        # plan: 31.25 + 25 - 25 = 31.25
        self.assertAlmostEqual(rec["plan_result"]["pnl"], 31.25)
        # hold: 25*4 - 25 = 75
        self.assertAlmostEqual(rec["hold_result"]["pnl"], 75.0)
        self.assertTrue(rec["plan_result"]["win"])
        self.assertTrue(rec["hold_result"]["win"])
        # plan < hold here (ladder sold early on the way up) — the honest metric
        self.assertLess(rec["plan_result"]["pnl"], rec["hold_result"]["pnl"])

    def test_stake_out_free_roll_framing(self):
        pos, cfg = mkpos(price=1.0)
        # gap to 5x in one cycle: rungs 2x+4x fire, stake-out zeroes cost
        R.evaluate_position(pos, obs(price=5.0, buys=100, sells=100), T0 + HOUR, cfg)
        # then die at 2.5x. Rungs fired → 72h rule spared; close forced by
        # day-14 expiry (the only remaining time-rule).
        res2 = R.evaluate_position(pos, obs(price=2.5, buys=100, sells=100),
                                   T0 + 15 * DAY, cfg)
        rec = res2["closed"]
        self.assertIsNotNone(rec)
        self.assertEqual(rec["close_reason"], "day-14-expiry")
        self.assertTrue(rec["stake_out"])
        # plan: realised 12.5+18.75=31.25 + 0.25*25*2.5=15.625 - 25 = 21.875
        self.assertAlmostEqual(rec["plan_result"]["pnl"], 21.875)
        # hold: 25*2.5 - 25 = 37.5
        self.assertAlmostEqual(rec["hold_result"]["pnl"], 37.5)

    def test_loss_case(self):
        pos, cfg = mkpos(price=1.0)
        res = R.evaluate_position(pos, obs(price=0.6), T0 + 73 * HOUR, cfg)
        rec = res["closed"]
        self.assertEqual(rec["close_reason"], "72h-no-2x")
        # plan: 0 + 1*25*0.6 - 25 = -10
        self.assertAlmostEqual(rec["plan_result"]["pnl"], -10.0)
        self.assertFalse(rec["plan_result"]["win"])

    def test_bankroll_arithmetic(self):
        cfg = make_cfg()
        # no positions → 1000
        self.assertAlmostEqual(R.bankroll(cfg, 0.0, []), 1000.0)
        pos, _ = mkpos(cfg=cfg)
        R.update_price(pos, 2.0, T0 + HOUR)  # realised 12.5, stake_remaining 12.5
        # 1000 + 12.5 - 12.5 = 1000
        self.assertAlmostEqual(R.bankroll(cfg, 12.5, [pos]), 1000.0)
        # pos2: gap to 5x → rungs 2x+4x (realised 31.25), stake-out zeroes remaining
        pos2, _ = mkpos(cfg=cfg, addr="TOK2")
        R.update_price(pos2, 5.0, T0 + HOUR)
        R.check_stake_out(pos2, 5.0, T0 + HOUR)
        # bankroll = 1000 + (12.5 + 31.25) − (12.5 + 0) = 1031.25
        self.assertAlmostEqual(R.bankroll(cfg, 12.5 + 31.25, [pos, pos2]), 1031.25)


class TestEvaluateOrder(unittest.TestCase):
    def test_close_priority_expiry_over_lamp(self):
        pos, cfg = mkpos(liq=100_000.0)
        R.update_price(pos, 2.0, T0 + HOUR)  # fire rung so 72h can't fire
        # day-14 AND lamp-2 red simultaneously → expiry wins (checked first)
        res = R.evaluate_position(pos, obs(price=1.5, liq=50_000.0, buys=1, sells=50),
                                  T0 + 15 * DAY, cfg)
        self.assertEqual(res["closed"]["close_reason"], "day-14-expiry")

    def test_no_price_skips(self):
        pos, cfg = mkpos()
        res = R.evaluate_position(pos, obs(price=None), T0 + HOUR, cfg)
        self.assertIsNone(res["closed"])
        self.assertIn("no-price (skipped)", res["actions"])

    def test_no_action_logged(self):
        pos, cfg = mkpos()
        res = R.evaluate_position(pos, obs(price=1.3, buys=10, sells=5), T0 + HOUR, cfg)
        self.assertIsNone(res["closed"])
        self.assertTrue(any(a.startswith("no action") for a in res["actions"]))


class TestFeedsNormalise(unittest.TestCase):
    """normalise_pair + CEX heuristic on synthetic DS payloads (no network)."""

    def test_normalise_pair_strings_and_ms(self):
        pair = {
            "chainId": "solana", "dexId": "raydium", "pairAddress": "P1",
            "baseToken": {"address": "T1", "name": "Tok", "symbol": "$TOK"},
            "quoteToken": {"address": "Q1", "symbol": "SOL"},
            "priceUsd": "0.1138", "priceChange": {"h1": 1.0, "h6": 2.0, "h24": 3.0},
            "volume": {"h1": 10.0, "h6": 20.0, "h24": 30.0},
            "liquidity": {"base": 1.0, "quote": 2.0, "usd": 5000.0},
            "fdv": 100, "marketCap": 100, "pairCreatedAt": 1700510070000,
            "txns": {"h24": {"buys": 5, "sells": 3}, "h1": {"buys": 1, "sells": 0}},
        }
        n = F.normalise_pair(pair)
        self.assertAlmostEqual(n["priceUsd"], 0.1138)
        self.assertAlmostEqual(n["pairCreatedAt"], 1700510070.0)  # ms → s
        self.assertEqual(n["txns_h24_buys"], 5)
        self.assertEqual(n["liquidity_usd"], 5000.0)

    def test_cex_heuristic(self):
        eth_usdt = "0xdac17f958d2ee523a2206206994597c13d831ec7"
        p1 = F.normalise_pair({"quoteToken": {"address": eth_usdt, "symbol": "USDT"},
                               "dexId": "uniswap_v3",
                               "baseToken": {"address": "T1", "symbol": "TOK"}})
        self.assertTrue(F.is_cex_pair(p1))  # canonical CEX stable quote address
        p2 = F.normalise_pair({"quoteToken": {"address": "0xabc", "symbol": "USDC"},
                               "dexId": "uniswap_v3",
                               "baseToken": {"address": "T1", "symbol": "TOK"}})
        self.assertFalse(F.is_cex_pair(p2))  # random dex, generic stable → no flag
        p3 = F.normalise_pair({"quoteToken": {"address": "0xabc", "symbol": "USDT"},
                               "dexId": "binance",
                               "baseToken": {"address": "T1", "symbol": "TOK"}})
        self.assertTrue(F.is_cex_pair(p3))  # CEX-ish quote on known CEX dexId


if __name__ == "__main__":
    unittest.main(verbosity=2)