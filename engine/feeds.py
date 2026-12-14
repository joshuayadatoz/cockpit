"""Feed layer: DexScreener (primary, keyless) + GeckoTerminal/Coingecko Pro (enrichment).

Feed spec: DATA_SOURCES.md (BUILD-1 probe, docs/DATA_SOURCES.md).
- DexScreener: base https://api.dexscreener.com, no auth, ≥1.1s between calls.
- GT Pro /info: https://pro-api.coingecko.com/api/v3/onchain/networks/{net}/tokens/{addr}/info
  with header x-cg-pro-api-key (env CG_PRO_API_KEY, optional → graceful degradation).
- GT list (secondary): https://api.geckoterminal.com/api/v2 — throttle ≤15/min.

All prices/percentages from both feeds are STRINGS → cast to float here.
DS `pairCreatedAt` is epoch MILLISECONDS → normalised to epoch seconds.
DS returns {"pairs": null} (200) on unknown addresses → null-checked.
"""
import time

try:
    import requests
    HAS_REQUESTS = True
except ImportError:  # offline unit tests inject a fake fetcher instead
    requests = None
    HAS_REQUESTS = False

DS_BASE = "https://api.dexscreener.com"
GT_BASE = "https://api.geckoterminal.com/api/v2"
CG_PRO_BASE = "https://pro-api.coingecko.com/api/v3"

# Canonical CEX stable-quote addresses used by the CEX-listing heuristic (rough in v1).
CEX_STABLE_ADDRESSES = {
    # USDT
    "0xdac17f958d2ee523a2206206994597c13d831ec7",  # eth USDT (canonical, 0x-prefixed)
    "usdt--bc438e5f9e540424bc1cf21e15f4d7f40a908c68",  # sol USDT (native-ish)
    "c2132d05d31c914a87c6611c10748aeb04b58e8f",  # bsc USDT (binance-peg)
    "94b0086a013c82f44beaa1fa415e7a9c1743e5bc",  # sol bridged USDT (old)
    "2791bca1f2de4661ed88a30c99a7a9449aa84174",  # polygon USDC/USDT-ish (POL USDC)
    # FDUSD
    "bbcfe5c812b1e35bc1f0ef2e544d436ef9dfad00",  # bsc FDUSD
}
CEX_DEX_IDS = {"binance", "binance_us", "coinbase", "krystal", "gate", "kucoin", "mxc", "bitget"}
CEX_QUOTE_SYMBOLS = {"USDT", "USD1", "USDC", "FDUSD", "DAI", "USDE"}


def _f(x, default=0.0):
    """Cast DS/GT string-or-number to float safely."""
    if x is None:
        return default
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


class FeedError(Exception):
    """A feed call failed (network / HTTP / parse)."""

    def __init__(self, endpoint, detail):
        self.endpoint = endpoint
        self.detail = detail
        super().__init__(f"{endpoint}: {detail}")


class Feeds:
    """DexScreener + GT/CG-Pro feed client.

    `fetcher` (optional) is an injectable callable(url, headers) -> requests.Response-like
    object with .status_code and .json() — used by tests to run fully offline.
    """

    def __init__(self, cfg: dict, fetcher=None):
        self.cfg = cfg
        self.timeout = cfg.get("http_timeout_sec", 20)
        self.headers = {"User-Agent": cfg.get("user_agent", "cockpit-engine/1.0"),
                        "Accept": "application/json"}
        self._fetcher = fetcher
        self._last_ds = 0.0
        self._last_gt = 0.0
        self.gt_key = cfg.get("_gt_pro_key")
        # feed health tracking (echoed to state.json)
        self.health = {"ds": {"calls": 0, "errors": 0, "last_ok_ts": None, "last_error": None},
                       "gt_pro": {"calls": 0, "errors": 0, "last_ok_ts": None, "last_error": None,
                                  "key_present": bool(self.gt_key)}}

    # ------------------------------------------------------------------ core HTTP

    def _get(self, url, kind="ds", extra_headers=None):
        h = dict(self.headers)
        if extra_headers:
            h.update(extra_headers)
        if kind == "ds":
            wait = self.cfg.get("ds_min_seconds_between_calls", 1.1) - (time.time() - self._last_ds)
            if wait > 0:
                time.sleep(wait)
            self._last_ds = time.time()
        else:
            wait = self.cfg.get("gt_min_seconds_between_calls", 4.5) - (time.time() - self._last_gt)
            if wait > 0:
                time.sleep(wait)
            self._last_gt = time.time()
        if self._fetcher is not None:
            resp = self._fetcher(url, h)
        else:
            if not HAS_REQUESTS:
                raise FeedError(url, "requests not installed and no fetcher injected")
            resp = requests.get(url, headers=h, timeout=self.timeout)
        health = self.health["ds"] if kind == "ds" else self.health["gt_pro"]
        health["calls"] += 1
        if getattr(resp, "status_code", 200) != 200:
            health["errors"] += 1
            health["last_error"] = f"HTTP {resp.status_code} {url}"
            raise FeedError(url, f"HTTP {resp.status_code}")
        try:
            health["last_ok_ts"] = int(time.time())
            return resp.json()
        except ValueError as e:
            health["errors"] += 1
            health["last_error"] = f"JSON parse: {url}"
            raise FeedError(url, f"JSON parse error: {e}")

    # ------------------------------------------------------------- DexScreener

    def ds_tokens(self, chain_id: str, token_addresses) -> dict:
        """Batch: GET /tokens/v1/<chain>/<addr1,addr2,...> → {tokenAddress: bestPair}.

        Returns one pair per token (the pair with highest liquidity.usd).
        """
        addrs = [a for a in token_addresses if a]
        # DS recommends ≤ ~30 addresses per call; chunk by configured batch size.
        out = {}
        bs = max(1, int(self.cfg.get("ds_batch_size", 10)))
        for i in range(0, len(addrs), bs):
            chunk = addrs[i:i + bs]
            url = f"{DS_BASE}/tokens/v1/{chain_id}/{','.join(chunk)}"
            try:
                data = self._get(url, kind="ds")
            except FeedError:
                continue  # whole batch failed; caller sees missing tokens
            if not isinstance(data, list):
                continue
            for pair in data:
                if not isinstance(pair, dict):
                    continue
                bt = pair.get("baseToken") or {}
                addr = bt.get("address")
                if not addr:
                    continue
                norm = normalise_pair(pair)
                prev = out.get(addr)
                if prev is None or norm["liquidity_usd"] > prev["liquidity_usd"]:
                    out[addr] = norm
        return out

    def ds_search(self, term: str):
        """GET /latest/dex/search?q=term → list of normalised pairs (may be empty)."""
        from urllib.parse import quote
        url = f"{DS_BASE}/latest/dex/search?q={quote(term)}"
        try:
            data = self._get(url, kind="ds")
        except FeedError:
            return []
        pairs = data.get("pairs") if isinstance(data, dict) else None
        if not pairs:
            return []
        return [normalise_pair(p) for p in pairs]

    def ds_token_profiles(self):
        """GET /token-profiles/latest/v1 → list (30)."""
        try:
            data = self._get(f"{DS_BASE}/token-profiles/latest/v1", kind="ds")
        except FeedError:
            return []
        return data if isinstance(data, list) else []

    def ds_token_boosts(self):
        """GET /token-boosts/latest/v1 → list with amount/totalAmount."""
        try:
            data = self._get(f"{DS_BASE}/token-boosts/latest/v1", kind="ds")
        except FeedError:
            return []
        return data if isinstance(data, list) else []

    # ------------------------------------------------- GeckoTerminal / CG Pro

    def gt_token_info(self, chain_id: str, token_address: str):
        """CG Pro /onchain/networks/{net}/tokens/{addr}/info → attrs dict or None.

        Needs x-cg-pro-api-key. Returns None (graceful) when no key or on error.
        attrs include: developer_address, developer_holding_percentage,
        holders.distribution_percentage.top_10, mint_authority, freeze_authority,
        is_honeypot, gt_score.
        """
        if not self.gt_key:
            return None
        url = f"{CG_PRO_BASE}/onchain/networks/{chain_id}/tokens/{token_address}/info"
        try:
            data = self._get(url, kind="gt", extra_headers={"x-cg-pro-api-key": self.gt_key})
        except FeedError:
            return None
        try:
            return data["data"]["attributes"]
        except (KeyError, TypeError):
            return None

    def gt_search_pools(self, term: str):
        """Keyless GT search (secondary feed). Returns normalised-ish list or []."""
        from urllib.parse import quote
        url = f"{GT_BASE}/search/pools?query={quote(term)}"
        try:
            data = self._get(url, kind="gt")
        except FeedError:
            return []
        out = []
        for item in (data.get("data") or []):
            at = item.get("attributes") or {}
            out.append({
                "id": item.get("id"),
                "type": item.get("type"),
                "price_usd": _f(at.get("base_token_price_usd")),
                "liquidity_usd": _f(at.get("reserve_in_usd")),
                "volume_h24": _f((at.get("volume_usd") or {}).get("h24")),
                "fdv": _f(at.get("fdv_usd")),
                "pool_created_at": at.get("pool_created_at"),
                "name": at.get("name"),
            })
        return out


# ---------------------------------------------------------------- pair normalise

def normalise_pair(pair: dict) -> dict:
    """DS pair object → flat engine dict. Exact field map per DATA_SOURCES.md §1."""
    bt = pair.get("baseToken") or {}
    qt = pair.get("quoteToken") or {}
    liq = pair.get("liquidity") or {}
    txns = pair.get("txns") or {}
    h24 = txns.get("h24") or {}
    vol = pair.get("volume") or {}
    pc = pair.get("priceChange") or {}
    created = pair.get("pairCreatedAt")
    created_s = (created / 1000.0) if created else None  # ms → s
    return {
        "chainId": pair.get("chainId"),
        "dexId": pair.get("dexId"),
        "pairAddress": pair.get("pairAddress"),
        "url": pair.get("url"),
        "tokenAddress": bt.get("address"),
        "symbol": bt.get("symbol"),
        "tokenName": bt.get("name"),
        "quoteSymbol": qt.get("symbol"),
        "quoteAddress": qt.get("address"),
        "priceUsd": _f(pair.get("priceUsd")),
        "priceChange_h1": _f(pc.get("h1")),
        "priceChange_h6": _f(pc.get("h6")),
        "priceChange_h24": _f(pc.get("h24")),
        "volume_h1": _f(vol.get("h1")),
        "volume_h6": _f(vol.get("h6")),
        "volume_h24": _f(vol.get("h24")),
        "liquidity_usd": _f(liq.get("usd")),
        "liquidity_base": _f(liq.get("base")),
        "liquidity_quote": _f(liq.get("quote")),
        "fdv": _f(pair.get("fdv")),
        "marketCap": _f(pair.get("marketCap")),
        "pairCreatedAt": created_s,
        "txns_h24_buys": int(h24.get("buys") or 0),
        "txns_h24_sells": int(h24.get("sells") or 0),
        "txns_h1_buys": int((txns.get("h1") or {}).get("buys") or 0),
        "txns_h1_sells": int((txns.get("h1") or {}).get("sells") or 0),
    }


def is_cex_pair(pair: dict) -> bool:
    """Rough CEX-listing heuristic (v1). pair = normalised dict.

    Flags when the quote is a canonical CEX stable address, or a CEX-ish quote
    symbol on a known CEX dexId. Documented as ROUGH (symbol collisions possible).
    """
    qa = (pair.get("quoteAddress") or "").lower()
    qs = (pair.get("quoteSymbol") or "").upper()
    dex = (pair.get("dexId") or "").lower()
    if qa in CEX_STABLE_ADDRESSES or qa.startswith("0x") and qa[2:] in CEX_STABLE_ADDRESSES:
        return True
    if qs in CEX_QUOTE_SYMBOLS and dex in CEX_DEX_IDS:
        return True
    return False