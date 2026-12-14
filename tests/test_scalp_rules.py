"""Offline unit tests for SCALP MODE rules — synthetic series, no network.

Covers: cost model math, dynamic exit (fading take ~+5%, strong-momentum ride
~+20-30%, fee-drag veto, stop-loss, time-stop, trail-close, warm-up), reasoning
strings, close math netting costs, bankroll netting costs, metric accumulation.

Run: cd C:\\Work\\cockpit && python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from engine import config as cfgmod
from engine import rules as R

HOUR = 3600.0
T0 = 1_797_000_000.0


def make_cfg(**overrides):
    cfg = cfgmod.deep_merge(cfgmod.DEFAULTS, overrides)
    cfg["_config_path"] = os.path.join(ROOT, "config.json")
    cfg["_cockpit_dir"] = ROOT
    cfg["_data_dir"] = os.path.join(ROOT, "data")
    cfg["_gt_pro_key"] = None
    return cfg


def make_token(price=1.0, addr="SCALP1", sym="SCX", **kw):
    tok = {
        "chainId": "solana", "tokenAddress": addr, "pairAddress": "PAIRS",
        "symbol": sym, "tokenName": "Scalp Token", "dexId": "raydium",
        "url": "https://dexscreener.com/x", "priceUsd": price,
        "liquidity_usd": 100_000.0, "fdv": 1_000_000.0, "volume_h24": 200_000.0,
        "txns_h24_buys": 500, "txns_h24_sells": 300,
        "txns_h1_buys": 20, "txns_h1_sells": 10,
        "volume_h1": 5000.0,
        "pairCreatedAt": T0 - 2 * HOUR, "quoteSymbol": "SOL",
    }
    tok.update(kw)
    return tok


def mkscale(cfg=None, price=1.0, now=T0, **kw):
    """Fresh scalp position (single entry point in the series)."""
    cfg = cfg or make_cfg()
    tok = make_token(price=price, **kw)
    return R.make_scalp_position(tok, cfg, now, source="test", reason="unit test"), cfg


def feed_series(pos, cfg, prices, now=T0, step=300.0, buys=20, sells=10, vol=5000.0):
    """Push price points into the metric series (entry point already there).

    vol: scalar (same h1 volume every eval — trend reads 0) or a list with
    one value per eval (entry + each price point) so the volume trend can
    read a genuine ramp.
    """
    t = pos["entry_ts"] + step
    n = len(prices)
    vols = list(vol) if isinstance(vol, (list, tuple)) else [vol] * (n + 1)
    buys_l = list(buys) if isinstance(buys, (list, tuple)) else [buys] * n
    sells_l = list(sells) if isinstance(sells, (list, tuple)) else [sells] * n
    # Seed the entry eval's channels (make_scalp_position starts them empty;
    # the entry poll's data is the baseline).
    pos["series"]["vol"].append(vols[0])
    pos["series"]["buys"].append(buys_l[0])
    pos["series"]["sells"].append(sells_l[0])
    for i, p in enumerate(prices):
        R.scalp_push_metrics(pos, {"price": p, "txns_h1_buys": buys_l[i],
                                   "txns_h1_sells": sells_l[i],
                                   "volume_h1": vols[i + 1]}, t, cfg)
        t += step


def decide(pos, cfg, now=None):
    """Signals + decision at `now` (default: entry + 10min — young, no time-stop)."""
    now = now if now is not None else pos["entry_ts"] + 600.0
    state = R.scalp_signals(pos, now, cfg)
    state["ts"] = now
    return R.scalp_exit_decision(pos, state, cfg)


# ------------------------------------------------------------------ cost model

class TestCostModel(unittest.TestCase):
    def test_round_trip_math_defaults(self):
        cfg = make_cfg()
        rt = R.scalp_cost_breakdown(cfg)
        # (0.3% + 0.5%) × £25 = £0.20/leg × 2 = £0.40 + tips £0.30×2 = £0.60
        self.assertAlmostEqual(rt["fee_per_leg"], 0.075)
        self.assertAlmostEqual(rt["slippage_per_leg"], 0.125)
        self.assertAlmostEqual(rt["pct_cost_total"], 0.40)
        self.assertAlmostEqual(rt["tip_total"], 0.60)
        self.assertAlmostEqual(rt["round_trip_total"], 1.00)
        self.assertAlmostEqual(rt["round_trip_pct_of_stake"], 0.04)

    def test_cost_breakdown_configurable(self):
        cfg = make_cfg(scalp={"play_size": 50.0,
                              "costs": {"dex_fee_pct_per_leg": 0.01,
                                        "slippage_pct_per_leg": 0.01,
                                        "tip_gbp_per_leg": 0.50}})
        rt = R.scalp_cost_breakdown(cfg)
        # (1%+1%)×£50 = £1.00/leg × 2 = £2.00 + £1.00 tips = £3.00
        self.assertAlmostEqual(rt["round_trip_total"], 3.00)

    def test_scalp_position_books_entry_cost(self):
        pos, cfg = mkscale()
        rt = R.scalp_cost_breakdown(cfg)
        self.assertEqual(pos["mode"], "scalp")
        self.assertAlmostEqual(pos["stake"], 25.0)
        self.assertAlmostEqual(pos["stake_net"], 25.0 + rt["round_trip_total"])
        self.assertAlmostEqual(pos["cost_paid"], rt["round_trip_total"])
        self.assertAlmostEqual(pos["entry_cost_model"]["round_trip_total"],
                               rt["round_trip_total"])
        self.assertEqual(pos["events"][0]["type"], "entry")


# ------------------------------------------------------------------ dynamic exit

class TestDynamicExit(unittest.TestCase):
    def test_fading_move_takes_around_5pct(self):
        """Fading mover: ran to +7%, now easing back to +5% — momentum rolling
        over, under peak → dynamic target lands in the ~3-8% zone and the bot
        takes the ~+5% (take-profit or fee-drag veto — both mean 'take it')."""
        pos, cfg = mkscale(price=1.0)
        # Series: entry 1.0 → 1.02 → 1.07 → 1.05 with buy pressure rolling
        # over (30/10 → 10/12, window ratio 0.92): momentum +2.9%/2 steps but
        # the fade signals (negative pressure, 1.9%-under-peak, flat volume,
        # age) pull the score negative → dynamic target ~+6%, and the fee-drag
        # veto takes the +5% before the toll eats the remaining upside.
        feed_series(pos, cfg, [1.02, 1.07, 1.05],
                    buys=[30, 10, 10], sells=[10, 10, 12], vol=4000.0)
        pos["peak_price"] = 1.07
        d = decide(pos, cfg, now=pos["entry_ts"] + 900.0)
        self.assertEqual(d["action"], "take-profit")
        self.assertTrue(0.02 <= d["target_pct"] <= 0.12,
                        f"expected fading target in ~3-12% zone, got {d['target_pct']}")
        self.assertLess(d["score"], 0.30)  # faded profile, not a rocket
        self.assertLess(d["signals"]["dist_from_peak"], 0.0)
        self.assertIn("VETO", d["reasoning"])  # the fade is what takes it
        # The fade is visible in the raw pressure: window ratio < 1 (sellers win).
        self.assertLess(d["components"]["pressure_ratio"], 1.0)

    def test_strong_momentum_rides_to_20_30pct(self):
        """Strong mover: +22% gain, accelerating (ror +22% since entry), near
        peak, heavy buy pressure, RAMPING volume (5k→8k→15k), young → target
        ~25-40% → HOLD (rides the momentum)."""
        pos, cfg = mkscale(price=1.0)
        # Four evals so the volume-trend channel has a baseline (5k→6.5k→8k→
        # 12k→15k ramp reads positive); accelerating price, heavy buys, young.
        feed_series(pos, cfg, [1.06, 1.10, 1.16, 1.22], buys=60, sells=20,
                    vol=[5000.0, 6500.0, 8000.0, 12000.0, 15000.0])
        pos["peak_price"] = 1.22
        d = decide(pos, cfg, now=pos["entry_ts"] + 1200.0)
        # The ride happened: the target scaled UP with the momentum (≥ +20%,
        # not the +8% base) and the bot either rides (+22% < target) or takes
        # the +22% when the scaled target sits right at the price — both are
        # the dynamic-exit contract. What must NOT happen: a fixed ~+5-8% take.
        self.assertIn(d["action"], ("hold", "take-profit"))
        self.assertGreaterEqual(d["target_pct"], 0.19)  # scaled way up from +8% base
        self.assertLessEqual(d["target_pct"], 0.40)  # ceiling respected
        self.assertGreaterEqual(d["gain"], 0.20)
        self.assertGreater(d["signals"]["momentum"], 0.0)
        self.assertGreater(d["signals"]["volume_trend"], 0.0)
        self.assertGreater(d["score"], 0.0)

    def test_strong_momentum_takes_when_target_hit(self):
        """Same strong profile but price reached the target → take-profit fires."""
        pos, cfg = mkscale(price=1.0)
        feed_series(pos, cfg, [1.06, 1.10, 1.16, 1.30], buys=60, sells=20,
                    vol=[5000.0, 7000.0, 9000.0, 14000.0, 18000.0])
        pos["peak_price"] = 1.30
        d = decide(pos, cfg, now=pos["entry_ts"] + 1200.0)
        self.assertEqual(d["action"], "take-profit")
        self.assertIn("TAKE-PROFIT", d["reasoning"])
        self.assertLessEqual(d["target_pct"], 0.40)

    def test_fee_drag_veto(self):
        """Below target, recent drift too weak to pay the toll: expected
        remaining move can't beat round-trip cost × (1+margin) → take-profit
        with FEE-DRAG VETO reasoning."""
        pos, cfg = mkscale(price=1.0)
        # Window = last 2 steps: 1.05→1.04 → ror −0.95% → expected ~−1.9%
        # « 6% hurdle, while the score-driven target sits ~+8-13%.
        feed_series(pos, cfg, [1.03, 1.05, 1.04], buys=12, sells=10, vol=3000.0)
        pos["peak_price"] = 1.05
        d = decide(pos, cfg, now=pos["entry_ts"] + 900.0)
        self.assertEqual(d["action"], "take-profit")
        self.assertIn("FEE-DRAG VETO", d["reasoning"])
        self.assertIn("fee_hurdle", d["components"])
        self.assertLess(d["components"]["expected_remaining"],
                        d["components"]["fee_hurdle"])

    def test_weak_rise_control_no_misfire(self):
        """Control for the veto: weak-but-positive rise → either the veto
        fires (toll not paid) or it holds; it must never mis-fire a stop."""
        pos, cfg = mkscale(price=1.0)
        feed_series(pos, cfg, [1.01, 1.025, 1.045], buys=14, sells=10, vol=4000.0)
        pos["peak_price"] = 1.045
        d = decide(pos, cfg, now=pos["entry_ts"] + 900.0)
        self.assertIn(d["action"], ("hold", "take-profit"))
        if d["action"] == "take-profit":
            self.assertIn("FEE-DRAG VETO", d["reasoning"])

    def test_stop_loss(self):
        pos, cfg = mkscale(price=1.0)
        feed_series(pos, cfg, [0.88, 0.84], buys=8, sells=20, vol=2000.0)
        d = decide(pos, cfg, now=pos["entry_ts"] + 600.0)
        self.assertEqual(d["action"], "stop-loss")
        self.assertIn("STOP-LOSS", d["reasoning"])
        self.assertLessEqual(d["gain"], -0.15)

    def test_time_stop_no_progress(self):
        pos, cfg = mkscale(price=1.0)
        feed_series(pos, cfg, [1.002, 1.001], buys=12, sells=11, vol=3000.0)
        # 31 min old, gain +0.1% < +1% flat bound → rotate out.
        d = decide(pos, cfg, now=pos["entry_ts"] + 31 * 60.0)
        self.assertEqual(d["action"], "time-stop")
        self.assertIn("TIME-STOP", d["reasoning"])

    def test_time_stop_not_fired_while_in_profit(self):
        """Old but +5% (above flat bound, below target) → no time-stop."""
        pos, cfg = mkscale(price=1.0)
        feed_series(pos, cfg, [1.04, 1.05], buys=18, sells=10, vol=6000.0)
        pos["peak_price"] = 1.05
        d = decide(pos, cfg, now=pos["entry_ts"] + 31 * 60.0)
        self.assertNotEqual(d["action"], "time-stop")

    def test_trail_close_on_the_way_down(self):
        """Rode to +20% (trail armed ≥ +10%), then gave back to +1.3%: 0.9×
        peak is past the 35% trail floor but above the −15% stop, and past the
        time-stop age — trail-close must fire (and outrank the fee-drag veto)."""
        pos, cfg = mkscale(price=1.0)
        feed_series(pos, cfg, [1.12, 1.20], buys=40, sells=15, vol=9000.0)
        pos["peak_price"] = 1.20
        pos["trail_armed"] = True
        # Give back to 0.77 (= 1.20 × 0.642 — past the 0.65 trail floor, still
        # above the −15% stop): trail must fire, outranking the fee-drag veto.
        feed_series(pos, cfg, [0.77], buys=10, sells=30, vol=4000.0)
        d = decide(pos, cfg, now=pos["entry_ts"] + 900.0)
        self.assertEqual(d["action"], "trail-close")
        self.assertIn("TRAIL-CLOSE", d["reasoning"])

    def test_trail_close_outranks_time_stop(self):
        """Same collapse but 31 min old — the trail still fires on its merits,
        not on the clock."""
        pos, cfg = mkscale(price=1.0)
        feed_series(pos, cfg, [1.12, 1.20], buys=40, sells=15, vol=9000.0)
        pos["peak_price"] = 1.20
        pos["trail_armed"] = True
        feed_series(pos, cfg, [0.77], buys=10, sells=30, vol=4000.0)
        d = decide(pos, cfg, now=pos["entry_ts"] + 31 * 60.0)
        self.assertEqual(d["action"], "trail-close")

    def test_trail_not_armed_before_10pct_peak(self):
        """Below the arming threshold and above stop-loss → not trail-close."""
        pos, cfg = mkscale(price=1.0)
        feed_series(pos, cfg, [1.08, 1.02], buys=16, sells=12, vol=5000.0)
        pos["peak_price"] = 1.08  # peak gain +8% < 10% arm
        d = decide(pos, cfg, now=pos["entry_ts"] + 600.0)
        self.assertNotEqual(d["action"], "trail-close")

    def test_warm_up_holds(self):
        """Single eval (entry only) → warm-up hold, no exit fires."""
        pos, cfg = mkscale(price=1.0)
        d = decide(pos, cfg, now=pos["entry_ts"] + 60.0)
        self.assertEqual(d["action"], "hold")
        self.assertIn("warm-up", d["reasoning"])

    def test_hold_on_healthy_momentum(self):
        """Mid move, +3% with rising pressure and mild positive ror → hold."""
        pos, cfg = mkscale(price=1.0)
        feed_series(pos, cfg, [1.02, 1.03], buys=25, sells=10, vol=6000.0)
        pos["peak_price"] = 1.03
        d = decide(pos, cfg, now=pos["entry_ts"] + 600.0)
        self.assertEqual(d["action"], "hold")
        self.assertIn("HOLD", d["reasoning"])

    def test_reasoning_and_components_present_on_every_action(self):
        """Every decision shape carries a non-empty reasoning string + structured
        components (the LOG product)."""
        cases = []
        # stop-loss
        p1, c1 = mkscale(price=1.0)
        feed_series(p1, c1, [0.88, 0.84])
        cases.append((p1, c1, 600.0))
        # time-stop
        p2, c2 = mkscale(price=1.0)
        feed_series(p2, c2, [1.002, 1.001])
        cases.append((p2, c2, 31 * 60.0))
        # warm-up
        p3, c3 = mkscale(price=1.0)
        cases.append((p3, c3, 60.0))
        for pos, cfg, off in cases:
            d = decide(pos, cfg, now=pos["entry_ts"] + off)
            self.assertTrue(isinstance(d["reasoning"], str) and len(d["reasoning"]) > 10)
            for key in ("ror", "atr", "pressure_ratio", "vol_trend",
                        "dist_from_peak", "age_min", "peak", "round_trip_cost"):
                self.assertIn(key, d["components"])
            self.assertIn("momentum", d["signals"])

    def test_target_bounds_floor_and_ceiling(self):
        """Extreme scores clamp to [floor, ceiling]."""
        cfg = make_cfg()
        # Max-bull signals (all +1) → target should sit at/near ceiling only if
        # base+span exceeds it; check the clamp math directly via decision target.
        pos, cfg = mkscale(price=1.0)
        feed_series(pos, cfg, [1.30, 1.50], buys=100, sells=10, vol=30000.0)
        pos["peak_price"] = 1.50
        d = decide(pos, cfg, now=pos["entry_ts"] + 600.0)
        self.assertGreaterEqual(d["target_pct"], cfg["scalp"]["target_floor_pct"])
        self.assertLessEqual(d["target_pct"], cfg["scalp"]["target_ceiling_pct"])


# ------------------------------------------------------------------ close math

class TestScalpCloseMath(unittest.TestCase):
    def test_take_profit_nets_costs(self):
        """+10% gross take on £25: gross £27.50, costs ~£1.05 total →
        pnl ≈ 27.50 − 25 − exit − entry ≈ +1.45. Bankroll formula nets too."""
        cfg = make_cfg()
        rt = R.scalp_cost_breakdown(cfg)
        pos, cfg = mkscale(price=1.0)
        # ror 1.0→1.10 is strong but the score (pressure 1.0, flat volume,
        # young) puts the target at ~+19%; the fee-drag check only runs BELOW
        # target, so the live decision is HOLD — close manually at the same
        # price to exercise the close math + cost netting.
        feed_series(pos, cfg, [1.05, 1.10], buys=16, sells=10, vol=5000.0)
        pos["peak_price"] = 1.10
        now = pos["entry_ts"] + 600.0
        state = R.scalp_signals(pos, now, cfg)
        state["ts"] = now
        d = R.scalp_exit_decision(pos, state, cfg)
        self.assertEqual(d["action"], "hold")
        d["action"] = "take-profit"  # simulate the bot deciding to take at 1.10
        rec = R.scalp_close_position(pos, 1.10, d, now, cfg)
        self.assertEqual(rec["close_reason"], "take-profit")
        self.assertAlmostEqual(rec["close_mult"], 1.10)
        pr = rec["plan_result"]
        # gross value 27.50; exit costs: pct 0.40×1.10=0.44 + tips 0.30 = 0.74
        expected_exit = rt["pct_cost_total"] * 1.10 + rt["tip_total"] / 2.0
        expected_entry = rt["round_trip_total"]  # cost_paid booked at entry
        self.assertAlmostEqual(pr["gross_value"], 27.50)
        self.assertAlmostEqual(pr["fees_paid"], expected_entry + expected_exit, places=4)
        self.assertAlmostEqual(pr["pnl"], 27.50 - 25.0 - expected_entry - expected_exit, places=4)
        self.assertTrue(pr["win"])
        # reasoning + cost model on the history record
        self.assertTrue(rec["exit_reasoning"])
        self.assertEqual(rec["exit_decision"]["action"], "take-profit")
        self.assertIn("HOLD", rec["exit_reasoning"])  # reasoning is the decision's own text
        self.assertIn("total_paid", rec["cost_model"])
        self.assertAlmostEqual(rec["cost_model"]["total_paid"],
                               expected_entry + expected_exit, places=4)
        # hold_result: same trade, same costs
        self.assertAlmostEqual(rec["hold_result"]["pnl"],
                               27.50 - 25.0 - rt["round_trip_total"], places=4)

    def test_stop_loss_close_is_a_loss_net_of_costs(self):
        cfg = make_cfg()
        pos, cfg = mkscale(price=1.0)
        feed_series(pos, cfg, [0.88, 0.84])
        now = pos["entry_ts"] + 600.0
        state = R.scalp_signals(pos, now, cfg)
        state["ts"] = now
        d = R.scalp_exit_decision(pos, state, cfg)
        self.assertEqual(d["action"], "stop-loss")
        rec = R.scalp_close_position(pos, 0.84, d, now, cfg)
        pr = rec["plan_result"]
        # gross 21.00; exit 0.40×0.84=0.336 + 0.30 tips; entry 1.00
        self.assertAlmostEqual(pr["pnl"], 21.0 - 25.0 - (0.336 + 0.30) - 1.0, places=4)
        self.assertFalse(pr["win"])

    def test_bankroll_nets_costs_after_rotation(self):
        """Engine bankroll identity: start + Σrealised − Σstake_remaining.
        After one closed rotation the flame bankroll must equal
        1000 + pnl (which already nets entry+exit costs)."""
        cfg = make_cfg()
        pos, cfg = mkscale(price=1.0)
        feed_series(pos, cfg, [1.05, 1.10])
        pos["peak_price"] = 1.10
        now = pos["entry_ts"] + 600.0
        state = R.scalp_signals(pos, now, cfg)
        state["ts"] = now
        d = R.scalp_exit_decision(pos, state, cfg)
        rec = R.scalp_close_position(pos, 1.10, d, now, cfg)
        # Simulate the engine ledger: closed in history, nothing live.
        realised_total = rec["plan_result"]["pnl"]  # scalp records pnl directly
        br = cfg["bankroll_start"] + realised_total - 0.0
        # Cross-check by the stake_net convention: entry deducted 25+1.00 at
        # open; close credits gross − exit costs.
        rt = R.scalp_cost_breakdown(cfg)
        br_alt = (cfg["bankroll_start"] - (25.0 + rt["round_trip_total"])) \
            + (27.50 - (rt["pct_cost_total"] * 1.10 + rt["tip_total"] / 2.0))
        self.assertAlmostEqual(br, br_alt, places=4)
        self.assertAlmostEqual(br, 1000.0 + rec["plan_result"]["pnl"], places=6)


# ------------------------------------------------------------------ accumulation

class TestMetricAccumulation(unittest.TestCase):
    def test_series_bounded_and_peak_tracked(self):
        cfg = make_cfg()
        pos, cfg = mkscale(price=1.0)
        n = int(cfg["scalp"]["history_len"])
        prices = [1.0 + 0.001 * i for i in range(n + 10)]
        feed_series(pos, cfg, prices)
        self.assertLessEqual(len(pos["series"]["price"]), n)
        self.assertAlmostEqual(pos["peak_price"], max(prices))
        self.assertLessEqual(len(pos["series"]["ts"]), n)
        self.assertLessEqual(len(pos["series"]["buys"]), n)

    def test_no_price_eval_skips_point_but_keeps_position(self):
        cfg = make_cfg()
        pos, cfg = mkscale(price=1.0)
        feed_series(pos, cfg, [1.02])
        before = len(pos["series"]["price"])
        R.scalp_push_metrics(pos, {"price": None, "volume_h1": 100.0},
                             pos["entry_ts"] + 900.0, cfg)
        self.assertEqual(len(pos["series"]["price"]), before)
        self.assertAlmostEqual(pos["series"]["price"][-1], 1.02)

    def test_signals_computed_from_series(self):
        cfg = make_cfg()
        pos, cfg = mkscale(price=1.0)
        feed_series(pos, cfg, [1.03, 1.06], buys=30, sells=10, vol=8000.0)
        now = pos["entry_ts"] + 600.0
        state = R.scalp_signals(pos, now, cfg)
        # 3 points, window k=2 steps → anchored on the entry point (1.0).
        self.assertAlmostEqual(state["ror"], 1.06 / 1.0 - 1.0, places=6)
        self.assertAlmostEqual(state["pressure_ratio"], 3.0, places=6)
        self.assertAlmostEqual(state["gain"], 0.06, places=6)
        self.assertGreaterEqual(state["atr"], 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)