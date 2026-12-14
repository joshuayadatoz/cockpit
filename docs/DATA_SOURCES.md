# DATA_SOURCES.md — COCKPIT v1 feed spec (BUILD-1 data probe)

> Probe date: **2026-12-14**, Windows 11 box (DESKTOP-5Q4P2C0), Python 3.12.2, `requests` 2.32.2.
> Every endpoint below was actually called from this box. Raw samples + probe logs in `C:\Work\projectsearch\outK\`.
> Spec source: `coin_J_exit_fix.md` (cockpit §1.4 + exit prescription). Death lamps: (1) dev-wallet movement, (2) LP drain −20% liq, (3) holder concentration top-10 +5pts. Engine polls **hourly**, **free tier only**.

---

## TL;DR — recommended v1 feed stack

| Need | PRIMARY | FALLBACK | Notes |
|---|---|---|---|
| Price / priceChange (h1/h6/h24) | **DexScreener** `tokens/v1` + `latest/dex/tokens` | GeckoTerminal list `price_change_percentage` | DS is keyless, no visible rate limit |
| Volume (h1/h6/h24) | **DexScreener** `volume.{h1,h6,h24}` | GT list `volume_usd.{h1,h6,h24}` | both free |
| Liquidity (LP-drain lamp) | **DexScreener** `liquidity.usd` (poll hourly, diff) | GT list `reserve_in_usd` | DS gives base+quote+usd |
| Buys/sells (txns) | **DexScreener** `txns.{h1,h6,h24}.{buys,sells}` | GT list `transactions.*` (has buyers/sellers/unique too) | |
| FDV / mcap | **DexScreener** `fdv` / `marketCap` | GT list `fdv_usd` / `market_cap_usd` | |
| New-pairs / watchlist | **DexScreener** `token-profiles/latest/v1` + `token-boosts/latest/v1` | GT `networks/{net}/pools` (newest) + `search/pools` | DS boosts have `amount`/`totalAmount` |
| Holder concentration (lamp 3) | **GeckoTerminal Pro** `tokens/{addr}/info` → `holders.distribution_percentage.top_10` | **GMGN** token skill; or approximate from DS txns | needs a key — see gaps |
| Dev/creator wallet (lamp 1) | **GeckoTerminal Pro** `tokens/{addr}/info` → `developer_address` + `developer_holding_percentage` | GMGN token skill | needs a key — see gaps |
| pairCreatedAt (72h / day-14 rules) | **DexScreener** `pairCreatedAt` (epoch ms) | GT list `pool_created_at` (ISO) | |

**Bottom line:** DexScreener carries ~80% of the engine keyless. GeckoTerminal keyless adds list/search/networks. The two hard lamps (holder concentration, dev wallet) plus OHLCV history live behind **one free-ish key** — GeckoTerminal/Coingecko Pro Demo key (`pro-api.coingecko.com`) — OR GMGN's free Agent API key. Recommend grabbing the Coingecko Demo key as the single upgrade; it unlocks `/info` (holders + developer_address + security) which is exactly lamps 1 & 3.

---

## 1. DexScreener — PRIMARY (all working, keyless)

Base: `https://api.dexscreener.com`. No auth. **No rate-limit headers observed**; responses are Cloudflare-cached (`cache-control: public, max-age=30..60`, `cf-cache-status: HIT/EXPIRED`). Latency 18–220 ms. Treat as effectively unlimited at hourly polling but be polite (≥1 s between calls, cache 60 s).

### Endpoints (all returned HTTP 200 JSON from this box)

| Endpoint | Shape | Sample file |
|---|---|---|
| `GET /latest/dex/search?q=<term>` | `{schemaVersion, pairs:[…]}` up to 30 pairs | `ds_search_dogwifhat.json` |
| `GET /latest/dex/tokens/<tokenAddress>` | `{schemaVersion, pairs:[…]}` up to 30 pairs | `ds_tokens_real.json` |
| `GET /token-profiles/latest/v1` | `[ {url, chainId, tokenAddress, icon, header, description, links, openGraph, updatedAt, cto?} ]` (30) | `ds_token_profiles.json` |
| `GET /token-boosts/latest/v1` | `[ {url, chainId, tokenAddress, description, icon, header, links, amount:int, totalAmount:int} ]` (~21) | `ds_token_boosts.json` |
| `GET /latest/dex/pairs/<chainId>/<pairAddress>` | `{schemaVersion, pair:{…}, pairs:[…]}` | `ds_pairs_real.json` |
| `GET /tokens/v1/<chainId>/<addr1,addr2,…>` | `[ {pair…} ]` (one pair per token) | `ds_tokens_v1_single.json`, `ds_tokens_v1_multi.json` |

> Note: `/latest/dex/tokens/<addr>` and `/latest/dex/pairs/...` return `{"pairs": null}` (200, not 404) when the address is unknown/delisted. Handle `pairs == null`.

### Pair object — EXACT field map (from `ds_pairs_real.json`, WIF/RAYDIUM)

```
chainId        "solana"
dexId          "raydium"
url            "https://dexscreener.com/solana/<pairAddress>"
pairAddress    "EP2ib6dYdEeqD8MfE2ezHCxX3kP3K2eLKkirfPm5eyMx"
baseToken      { address, name, symbol }          # symbol may be "$WIF"
quoteToken     { address, name, symbol }
priceNative    "0.001976"                          # string
priceUsd       "0.1138"                            # string  <-- priceUSD
txns           { m5:{buys,sells}, h1:{buys,sells}, h6:{buys,sells}, h24:{buys,sells} }   # ints
volume         { h24, h6, h1 }                     # floats (USD); m5 present on /search
priceChange    { h1, h6, h24 }                     # percentages (float); m5 on /search
liquidity      { base, quote, usd }                # usd float <-- LP-drain lamp source
fdv            113693998                           # int
marketCap      113693998                           # int
pairCreatedAt  1700510070000                       # epoch MILLISECONDS <-- 72h / day-14 rules
info           { imageUrl, header, openGraph? }    # socials/image
labels         ["wp"]                              # optional (search/v1 only)
```

Engine field map:
- `priceUSD` ← `priceUsd` (cast to float)
- `priceChange.h1/h6/h24` ← `priceChange.h1/h6/h24`
- `volume.h1/h6/h24` ← `volume.h1/h6/h24`
- `liquidity.usd` ← `liquidity.usd`  (**LP-drain lamp**: snapshot hourly, flag `(now-prev)/prev <= -0.20`)
- `txns.buys/sells` ← `txns.h1.buys` etc.
- `fdv` ← `fdv`; `pairCreatedAt` ← `pairCreatedAt` (ms → age)
- **No creator/owner/holder field on the pair.** (profiles union has `cto` = community-takeover flag, not a wallet.)

### Working one-liners
```
curl -s "https://api.dexscreener.com/latest/dex/search?q=dogwifhat"
curl -s "https://api.dexscreener.com/latest/dex/tokens/EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"
curl -s "https://api.dexscreener.com/tokens/v1/solana/EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"
curl -s "https://api.dexscreener.com/token-profiles/latest/v1"
curl -s "https://api.dexscreener.com/token-boosts/latest/v1"
```

---

## 2. GeckoTerminal — SECONDARY (list/search keyless; detail/ohlcv/holders need Pro key)

Base: `https://api.geckoterminal.com/api/v2`. No auth for list endpoints. **Rate limit ≈ 20 calls/min, NO rate-limit headers** (429 body says "exceeded the Rate Limit… coingecko.com/en/api/pricing"; `retry-after: 0`). At 3 s spacing we still hit 429; at ~4–5 s it recovers. **Budget ≤ 15 calls/min.**

### Endpoints

| Endpoint | Keyless? | Sample file |
|---|---|---|
| `GET /networks` | ✅ 200 (100 networks; solana+eth present) | `gt_networks.json` |
| `GET /search/pools?query=<term>` | ✅ 200 (20 pools) | `gt_search_dogwifhat.json` |
| `GET /networks/<chain>/pools?page=1` | ✅ 200 (20 pools/page) | `gt_eth_pools.json`, `gt_solana_pools.json` |
| `GET /networks/<chain>/pools/<pool_id>` (detail) | ❌ 404 keyless → Pro | `gt_pool_detail_v2.json` (404) |
| `GET /networks/<chain>/pools/<pool_id>/ohlcv/<tf>` | ❌ 404 keyless → Pro | `gt_ohlcv_day_v2.json` (404) |
| `GET /networks/<chain>/tokens/<token_id>` (info) | ❌ 404 keyless → Pro | `gt_token_detail_v2.json` (404) |
| `GET /networks/<chain>/tokens/<token_id>/holders` | ❌ 404/429 keyless | `gt_token_holders_v2.json` |
| `GET /networks/<chain>/tokens/<token_id>/top_holders` | ❌ 429/404 keyless | `gt_token_top_holders_v2.json` |

> **Pool id format** = `<network>_<address>` e.g. `solana_EP2ib6…`, `eth_0xe055…`. Token id = `solana_<address>`. These come from list/search `relationships.base_token.data.id`.
> **Important:** even pools returned by GT's own `/search` and `/networks/.../pools` 404 on the detail/ohlcv path keyless — the detail routes are gated, not broken. Confirmed with curl on the highest-liquidity ETH/USDC pool.

### Pool object (list/search) — EXACT attr map (from `gt_eth_pools.json`)

```
attributes:
  base_token_price_usd        "0.999..."   (string)   <-- priceUSD
  base_token_price_native_currency / _quote_token
  quote_token_price_usd / _native_currency / _base_token
  address                     "0xe055..."
  name                        "USDC / WETH 0.01%"
  pool_created_at             "2021-12-30T20:32:10Z"  (ISO)  <-- age rules
  fdv_usd                     "46713319744.33"
  market_cap_usd              "69659916080.60"  (nullable)
  price_change_percentage     { m5, m15, m30, h1, h6, h24 }   (strings, %)
  transactions                { m5,m15,m30,h1,...: {buys, sells, buyers, sellers, unique_traders} }
  volume_usd                  { m5, m15, m30, h1, h6, h24 }   (strings, USD)
  reserve_in_usd              "3073241.078"   <-- liquidity (LP-drain lamp source)
relationships:
  base_token.data.id  "eth_0xa0b8..."   token
  quote_token.data.id "eth_0xc02a..."   token
  dex.data.id         "uniswap_v3"
```

Engine field map (GT list):
- `priceUSD` ← `base_token_price_usd`
- `priceChange.h1/h6/h24` ← `price_change_percentage.h1/h6/h24`
- `volume.h1/h6/h24` ← `volume_usd.h1/h6/h24`
- `liquidity.usd` ← `reserve_in_usd`
- `txns` ← `transactions.h1.{buys,sells}` (GT also gives buyers/sellers/unique_traders — richer than DS)
- `fdv` ← `fdv_usd`; `pairCreatedAt` ← `pool_created_at`
- **No creator/holder on the list object.**

### Working one-liners
```
curl -s "https://api.geckoterminal.com/api/v2/networks"
curl -s "https://api.geckoterminal.com/api/v2/search/pools?query=dogwifhat"
curl -s "https://api.geckoterminal.com/api/v2/networks/solana/pools?page=1"
curl -s "https://api.geckoterminal.com/api/v2/networks/eth/pools?page=1"
```

### GeckoTerminal → Coingecko Pro API (the key upgrade)
GT docs now live at **`docs.coingecko.com`** (`docs.geckoterminal.com` is NXDOMAIN from this box). The onchain endpoints are served from **`https://pro-api.coingecko.com/api/v3/onchain/...`** with header `x-cg-pro-api-key`. Keyless it returns **401 `{"error_code":10002,"error_message":"API Key Missing"}`** (confirmed). A **free Demo API key** exists (docs: "Get Free API Key", 89 endpoints, "limited rate limits and credits"). `demo-api.coingecko.com` does NOT resolve from this box — use `pro-api.coingecko.com` with the Demo key.

**Endpoints that matter for the lamps (from docs, `cgdoc_*.txt`):**

`GET /onchain/networks/{network}/tokens/{address}/info` → returns (sample in `cgdoc_reference_token-info-contract-address.txt`):
```
holders: { count, distribution_percentage: { top_10, "11_20", "21_40", rest }, last_updated }
developer_address            "J3k4T9XHhhAGrZ64ukcya19FApC8jf8xaTWwYJfjTR4p"   <-- LAMP 1 (dev wallet)
developer_holding_percentage "10.72"
mint_authority               "no"      freeze_authority "no"
is_honeypot                  "unknown" is_nsfw
gt_score, gt_score_details:{pool,transaction,creation,info,holders}
launchpad_details: { graduation_percentage, completed, completed_at, migrated_destination_pool_address }
socials: twitter_handle, telegram_handle, websites...
```
→ **Lamp 3 (holder concentration):** `holders.distribution_percentage.top_10`.
→ **Lamp 1 (dev wallet):** `developer_address` + `developer_holding_percentage` (watch this wallet's transfers / % change).

`GET /onchain/networks/{network}/tokens/{address}/top_holders` → `data.attributes.holders[]`:
```
{ rank, address, label, amount, percentage, value, explorer_url, ... }
```
→ per-wallet top holders (note: **top_holders is NOT in the Demo endpoint list** — may need paid; `/info` distribution is in the overview and is the safer lamp-3 source).

`GET /onchain/networks/{network}/pools/{pool_address}/ohlcv/{timeframe}` → `ohlcv_list:[[ts,o,h,l,c,v],...]` (timeframes incl `day`,`hour`; used for ladder/price history).

Demo endpoint overview saved: `cgdoc_demo_reference_endpoint-overview.txt` (full list incl `/onchain/networks/{net}/new_pools`, `/trending_pools`, `/pools`, `/tokens/{addr}/info`, `/pools/{addr}/ohlcv/{tf}`, `/pools/{addr}/trades`, `/search/pools`).

---

## 3. GMGN — verdict: free Agent API key (MCP/skills), NOT raw REST from this box

Docs: **`https://docs.gmgn.ai`** (GitBook; append `.md` to any page URL; MCP server at `docs.gmgn.ai/index/~gitbook/mcp`). Samples: `gmgn_agent_api.md`, `gmgn_callout.md`, `gmgn_generate_key.md`, `gmgn_gmgn_fees.txt`.

### Two products
1. **GMGN Agent API (Skills/MCP)** — `npx skills add GMGNAI/gmgn-skills` or `npx gmgn-cli`. Auth: generate an **Ed25519 key pair**, upload the **public key at `https://gmgn.ai/ai`**, get a **GMGN API Key** (free; page loads 200 from this box). Query skills (`gmgn-market` / `token` / `portfolio`) need **API key only**; trading (`gmgn-swap`) needs API key **+ private key**. Capabilities include: token info, **real-time prices, contract security, liquidity pool status, Top Holders & Traders profiles**, candlesticks `1m`–`1d`, trending list. Chains: SOL, BSC, Base (ETH "in progress"). **No paid tier documented for queries** — only swap fees (priority/tip, anti-MEV). → **This is the free path that has holders + security + dev info.**
2. **GMGN Callout OpenAPI** — base `https://openapi.gmgn.ai` (test `openapi.wenmoon.cc`), auth `X-APIKEY` + `timestamp` + `client_id`, read endpoints `/v1/callout/{global,get_record,token}`. **Rate limit "per account plan; call-out partners enabled on the Pro tier (~16 QPS)."** Read-only signal/callout feed — **not** the market-data engine feed. AK/SK no longer issued to new integrations.

### Reachability from this box
- `docs.gmgn.ai` ✅ 200 (`.md` pages fetch fine).
- `gmgn.ai/ai` ✅ 200 (key creation page).
- `openapi.gmgn.ai/` ✅ resolves, returns `404 page not found` at root (expected — needs `/v1/callout/...` + key).
- `api.gmgn.ai` / `agent.gmmn.ai` ❌ NXDOMAIN (not the real hosts).
- Raw web API `gmgn.ai/defi/quotation/v1/...` and `gmgn.ai/api/v1/token_profiles/...` ❌ **Cloudflare 403 "Just a moment…"** (bot challenge) from this box → **the legacy REST endpoints are NOT reliably scriptable here.**

**GMGN verdict:** Free tier exists (Agent API key, queries only), but it's consumed via **MCP/skills/CLI**, not a clean raw-REST the engine can `requests.get`. Raw REST is Cloudflare-challenged from this box. **Use GMGN as an optional enrichment (holders/security) via the skills CLI if Josh sets up a key; otherwise fall back to GeckoTerminal Pro `/info` for the same lamps.** Not a v1 hard dependency.

---

## 4. Public RPC spot-check (all reachable)

| RPC | Call | Result |
|---|---|---|
| `https://api.mainnet-beta.solana.com` | `getHealth` / `getVersion` | `ok` / solana-core `4.5.0-rc.1` ✅ |
| `https://ethereum-rpc.publicnode.com` | `eth_chainId` | `0x1` ✅ |
| `https://mainnet.base.org` | `eth_chainId` | `0x2105` ✅ |
| `https://bsc-dataseed.binance.org` | `eth_chainId` | `0x38` ✅ |

Useful for direct on-chain reads (dev-wallet transfer scan, LP position) if the engine ever needs to go under the aggregators. Not required for v1.

---

## 5. Death-lamp observability from free data

| Lamp | Best free source | Observable keyless? | How |
|---|---|---|---|
| **(2) LP drain −20%** | DexScreener `liquidity.usd` (hourly snapshot + diff) | ✅ **YES keyless** | store prev `liquidity.usd`; flag `(now−prev)/prev ≤ −0.20`. GT `reserve_in_usd` as cross-check. |
| **(3) Holder concentration top-10 +5pts** | GT Pro `tokens/{addr}/info` → `holders.distribution_percentage.top_10` | ⚠️ **needs Pro/Demo key** (or GMGN) | keyless fallback: **approximate** from DS `txns` buy/sell imbalance + `liquidity` shrink (weak proxy). |
| **(1) Dev-wallet movement** | GT Pro `tokens/{addr}/info` → `developer_address` + `developer_holding_percentage` | ⚠️ **needs Pro/Demo key** (or GMGN) | keyless fallback: no creator field in DS/GT list → **must resolve creator from the token's launch/DexScreener profile or a one-time RPC/solscan read**, then poll that wallet. |

**Lamps 1 & 3 are the gap.** Both are solved by ONE thing: a **Coingecko/GeckoTerminal Demo API key** hitting `pro-api.coingecko.com/api/v3/onchain/networks/{net}/tokens/{addr}/info`, which returns `developer_address`, `developer_holding_percentage`, and `holders.distribution_percentage.top_10` in a single call. Recommend the engine treat that as the "enrichment" call per tracked token (cheap: one call per token per hour, well within Demo limits for a small watchlist).

---

## 6. Gaps the engine must approximate / handle

1. **No creator/dev wallet in DexScreener or GT *list* responses.** → Resolve once via GT Pro `/info` (`developer_address`) or GMGN, cache per token.
2. **No holder distribution keyless.** → GT Pro `/info` `holders.distribution_percentage.top_10`; else approximate from txns/liquidity.
3. **GT detail/ohlcv/holders 404 keyless** — don't mistake for broken; they're Pro-gated. Keyless GT = list/search/networks only.
4. **GT rate limit ~20/min, no headers** — throttle ≤15/min, honour 429 + `retry-after`.
5. **DS `pairs:null`** on unknown addresses (200, not 404) — null-check.
6. **GMGN raw REST is Cloudflare-challenged** from this box — only the skills/CLI (with key) or the Pro callout API are scriptable; treat GMGN as optional.
7. **`top_holders` may be paid** even on Coingecko (not in Demo list) — prefer `/info` distribution for lamp 3.
8. **Time bases differ:** DS `pairCreatedAt` = epoch **ms**; GT `pool_created_at` = ISO 8601. Normalise to epoch seconds for the 72h / day-14 rules.
9. **Price types:** DS `priceUsd` is a string; GT `base_token_price_usd` is a string; cast to float. GT percentages/`volume_usd` are strings too.
10. **demo-api.coingecko.com doesn't resolve** — use `pro-api.coingecko.com` with the Demo key.

---

## 7. Exact working commands (all returned data from this box)

```bash
# DexScreener
curl -s "https://api.dexscreener.com/latest/dex/search?q=dogwifhat"
curl -s "https://api.dexscreener.com/latest/dex/tokens/EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"
curl -s "https://api.dexscreener.com/tokens/v1/solana/EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"
curl -s "https://api.dexscreener.com/latest/dex/pairs/solana/EP2ib6dYdEeqD8MfE2ezHCxX3kP3K2eLKkirfPm5eyMx"
curl -s "https://api.dexscreener.com/token-profiles/latest/v1"
curl -s "https://api.dexscreener.com/token-boosts/latest/v1"

# GeckoTerminal (keyless list/search)
curl -s "https://api.geckoterminal.com/api/v2/networks"
curl -s "https://api.geckoterminal.com/api/v2/search/pools?query=dogwifhat"
curl -s "https://api.geckoterminal.com/api/v2/networks/solana/pools?page=1"
curl -s "https://api.geckoterminal.com/api/v2/networks/eth/pools?page=1"

# GeckoTerminal/Coingecko Pro (needs x-cg-pro-api-key; 401 without)
curl -s "https://pro-api.coingecko.com/api/v3/onchain/networks/solana/tokens/EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm/info" -H "x-cg-pro-api-key: <KEY>"

# Public RPC
curl -s -X POST "https://api.mainnet-beta.solana.com" -H "content-type: application/json" -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"getHealth\"}"
curl -s -X POST "https://ethereum-rpc.publicnode.com" -H "content-type: application/json" -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"eth_chainId\"}"
```
```python
# Python (requests) — the pattern that worked
import requests
r = requests.get("https://api.dexscreener.com/latest/dex/search?q=dogwifhat",
                 headers={"User-Agent":"cockpit/1.0","Accept":"application/json"}, timeout=20)
pairs = r.json()["pairs"]
```

---

## Sample index (`outK/`)
- DexScreener: `ds_search_dogwifhat.json`, `ds_tokens_real.json`, `ds_pairs_real.json`, `ds_token_profiles.json`, `ds_token_boosts.json`, `ds_tokens_v1_single.json`, `ds_tokens_v1_multi.json`
- GeckoTerminal: `gt_networks.json`, `gt_search_dogwifhat.json`, `gt_eth_pools.json`, `gt_solana_pools.json`, 404/429 detail samples `gt_*_v2.json`
- Coingecko docs: `cgdoc_reference_token-info-contract-address.txt` (holders+developer_address), `cgdoc_reference_top-token-holders-token-address.txt`, `cgdoc_reference_pool-ohlcv-contract-address.txt`, `cgdoc_demo_reference_endpoint-overview.txt`, `cg_links.txt`
- GMGN: `gmgn_agent_api.md`, `gmgn_callout.md`, `gmgn_generate_key.md`, `gmgn_gmgn_fees.txt`, `gmgn_gmgn_ai_page.txt`
- Probe logs: `probe_dexscreener_out.txt`, `probe_ds2_out.txt`, `probe_geckoterminal_out.txt`, `probe_gt2/3/4_out.txt`, `probe_proapi_out.txt`, `probe_docs4/5_out.txt`, `probe_gmgn_rpc_out.txt`, `probe_gmgn2/3_out.txt`, `probe_shape_out.txt`