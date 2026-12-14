"""Config loading for the cockpit engine. Pure stdlib."""
import json
import os

DEFAULTS = {
    "bankroll_start": 1000.0,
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