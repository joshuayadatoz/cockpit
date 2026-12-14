"""Config loading for the cockpit engine. Pure stdlib."""
import json
import os

DEFAULTS = {
    "bankroll_start": 1000.0,
    # "ladder" (v1 behaviour, byte-compatible) or "scalp" (SCALP MODE, Rung 1).
    # Parallel instances: separate config + --data-dir (e.g. data_scalp).
    "mode": "ladder",
    "play_size": 25.0,
    "max_positions": 8,
    "auto_select": True,
    "max_auto_entries_per_hour": 2,
    "gt_pro_api_key_env": "CG_PRO_API_KEY",
    "poll_interval_sec": 3600,
    "ds_batch_size": 10,
    "ds_min_seconds_between_calls": 1.1,
    "gt_min_seconds_between_calls": 4.5,
    "http_timeout_sec": 20,
    "user_agent": "cockpit-engine/1.0",
    "rules": {
        "ladder": [
            {"mult": 2.0, "fraction": 0.5},
            {"mult": 4.0, "fraction": 0.25},
            {"mult": 10.0, "fraction": 0.15},
        ],
        "moonbag_fraction": 0.1,
        "trail_stop_pct": 0.40,
        "stake_out_mult": 5.0,
        "no_2x_hours": 72,
        "expiry_days": 14,
        "lamps": {
            "lp_drain_pct": -0.20,
            "top10_rise_pts": 5.0,
            "dev_flag": "any move / holding drop",
            "approx_liq_shrink_pct": -0.15,
            "approx_sell_imbalance": 2.0,
        },
    },
    "auto_select_filters": {
        "liquidity_floor_usd": 30000,
        "liquidity_cap_usd": 5000000,
        "min_pair_age_hours": 1,
        "max_pair_age_hours": 72,
        "min_vol_h24_usd": 50000,
        "min_buy_sell_ratio_h24": 1.1,
        "require_boost": False,
        "max_per_cycle": 3,
    },
    "data_dir": "data",
    # ---------------------------------------------------------------- scalp mode
    # Every knob the scalp cycle uses. Engine files are NOT locked per data dir —
    # run a parallel scalp instance with config_scalp.json + --data-dir data_scalp.
    "scalp": {
        "play_size": 25.0,                 # £ per scalp rotation
        "max_positions": 4,                # concurrent scalp positions (3–5 suggested)
        "cycle_seconds": 300,              # scalp loop cadence (1–5 min)
        "max_entries_per_cycle": 2,        # rotation intake cap per cycle
        "max_auto_entries_per_hour": 12,   # rolling-1h intake budget (scalp is thirstier)
        "min_score": 2.0,                  # minimum auto-select score to enter
        # Entry filters — merged OVER auto_select_filters (age window is the
        # freshness loosening: scalp wants FRESH movers, default 1–24h).
        "filters": {
            "min_pair_age_hours": 1,
            "max_pair_age_hours": 24,
            "liquidity_floor_usd": 30000,
            "liquidity_cap_usd": 2000000,
            "min_vol_h24_usd": 50000,
            "min_buy_sell_ratio_h24": 1.1,
            "require_boost": False,
            "max_per_cycle": 2
        },
        # --- the dynamic exit (THE core) -------------------------------------
        "stop_loss_pct": 0.15,             # −15% from entry → stop-loss close
        "time_stop_minutes": 30,           # no progress after N minutes → rotate out
        "time_stop_flat_pct": 0.01,        # "no progress" = gain below +1%
        "target_base_pct": 0.08,           # mid-score take-profit target
        "target_span_pct": 0.22,           # ± swing of target around base (score −1..+1)
        "target_floor_pct": 0.03,          # floor sanity bound (never target < 3%)
        "target_ceiling_pct": 0.40,        # hard ceiling cap
        "trail_arm_pct": 0.10,             # trail arms once peak gain ≥ +10%
        "trail_drawdown_pct": 0.35,        # trail-close when price ≤ peak×(1−35%)
        "fade_ror_pct": 0.02,              # rate-of-rise ≤ −2%/signal-window → fade take
        "history_len": 20,                 # per-position metric series cap (evals)
        "evals_per_signal": 2,             # evals in the fast rate-of-rise window
        "min_evals": 2,                    # evals needed before exit can fire
        "fee_drag_horizon_evals": 4,       # expected-remaining-move horizon
        "fee_drag_margin": 0.5,            # remaining move must beat cost × (1+margin)
        # Signal weights (sum-normalised; all documented in docs/SCALP_DESIGN.md).
        "weights": {
            "momentum": 1.0,
            "pressure": 0.6,
            "dist_from_peak": 0.8,
            "volume_trend": 0.4,
            "age": 0.4
        },
        # Normalisers mapping raw signals → [−1, +1] (or [0, −1] for age).
        "norms": {
            "momentum": 0.05,              # ±5% per fast window = full ±1
            "pressure": 1.0,               # buy/sell skew ratio
            "dist_from_peak": 0.25,        # 25% below peak = full −1
            "volume_trend": 2.0,           # ±200% h1-volume trend
            "age_minutes": 120             # 120 min old = full −1 age drag
        },
        # --- cost model (the honesty layer) ----------------------------------
        "costs": {
            "dex_fee_pct_per_leg": 0.003,  # 0.30% DEX fee per leg
            "slippage_pct_per_leg": 0.005,  # ~0.5% slippage estimate per leg
            "tip_gbp_per_leg": 0.30        # fixed tip (£) per leg (TG-bot style)
        }
    },
}


def deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: str) -> dict:
    """Load cockpit/config.json (path relative to cockpit root) merged over defaults."""
    cfg = dict(DEFAULTS)
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            cfg = deep_merge(DEFAULTS, json.load(f))
    cfg["_config_path"] = path
    cfg["_cockpit_dir"] = os.path.dirname(os.path.abspath(path))
    cfg["_data_dir"] = cfg["data_dir"] if os.path.isabs(cfg["data_dir"]) else os.path.join(cfg["_cockpit_dir"], cfg["data_dir"])
    key_env = cfg.get("gt_pro_api_key_env", "CG_PRO_API_KEY")
    cfg["_gt_pro_key"] = os.environ.get(key_env, "") or None
    cfg["_gt_pro_key_env"] = key_env
    return cfg


def gt_key_present(cfg: dict) -> bool:
    return bool(cfg.get("_gt_pro_key"))