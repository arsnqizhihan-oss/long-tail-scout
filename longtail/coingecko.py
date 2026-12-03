"""CoinGecko Pro API client (standard library only).

Data source of record for prices, volumes, pool stats and discovery.
Every number the agent reports from CoinGecko is tagged source=coingecko
in the output so a judge can trace it.
"""

from __future__ import annotations

import json
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = "https://pro-api.coingecko.com/api/v3"


def _clean_text(value: str | None) -> tuple[str | None, bool]:
    """Strip invisible Unicode control/format chars (e.g. U+202E right-to-left
    override, a known token-impersonation trick). Returns (cleaned, had_hidden)."""
    if value is None:
        return None, False
    had_hidden = False
    out = []
    for ch in str(value):
        if unicodedata.category(ch) in ("Cf", "Cc", "Cs") or ord(ch) == 0xFEFF:
            had_hidden = True
            continue
        out.append(ch)
    return "".join(out).strip(), had_hidden


class CoinGeckoError(Exception):
    pass


class CoinGeckoClient:
    def __init__(self, api_key: str, timeout: int = 30):
        if not api_key:
            raise CoinGeckoError("COINGECKO_API_KEY is empty — set it in .env")
        self.api_key = api_key
        self.timeout = timeout

    # -- low-level ------------------------------------------------------
    def get(self, path: str, params: dict | None = None) -> dict:
        url = BASE_URL + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(
            url, headers={"x-cg-pro-api-key": self.api_key, "Accept": "application/json"}
        )
        last_err: Exception | None = None
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code == 429 and attempt < 3:  # rate limited: back off
                    time.sleep(2 ** attempt)
                    continue
                raise CoinGeckoError(f"CoinGecko {path} -> HTTP {e.code}") from e
            except (urllib.error.URLError, TimeoutError) as e:
                last_err = e
                time.sleep(1 + attempt)
        raise CoinGeckoError(f"CoinGecko {path} failed: {last_err}")

    # -- health / prices ------------------------------------------------
    def ping(self) -> bool:
        data = self.get("/ping")
        return data.get("gecko_says", "") != ""

    def sol_price_usd(self) -> float:
        data = self.get("/simple/price", {"ids": "solana", "vs_currencies": "usd"})
        return float(data["solana"]["usd"])

    # -- discovery ------------------------------------------------------
    def _normalize_pool(self, pool: dict, tokens: dict) -> dict:
        """Flatten one GeckoTerminal-style pool object into our schema."""
        attr = pool.get("attributes", {})
        rel = pool.get("relationships", {})
        base_id = rel.get("base_token", {}).get("data", {}).get("id", "")
        base = tokens.get(base_id, {})
        quote_id = rel.get("quote_token", {}).get("data", {}).get("id", "")
        quote = tokens.get(quote_id, {})
        dex_id = rel.get("dex", {}).get("data", {}).get("id", "")

        def fnum(x, default=None):
            try:
                return float(x) if x is not None else default
            except (TypeError, ValueError):
                return default

        pct = attr.get("price_change_percentage") or {}
        vol = attr.get("volume_usd") or {}
        txns = attr.get("transactions") or {}
        h24 = txns.get("h24") or {}
        symbol, hidden_sym = _clean_text(base.get("symbol"))
        name, hidden_name = _clean_text(base.get("name"))

        return {
            "pool_address": attr.get("address"),
            "pool_id": pool.get("id"),
            "dex": dex_id,
            "name": attr.get("name"),
            "mint": base.get("address"),
            "symbol": symbol,
            "token_name": name,
            "has_hidden_unicode": bool(hidden_sym or hidden_name),
            "decimals": base.get("decimals"),
            "quote_symbol": quote.get("symbol"),
            "price_usd": fnum(attr.get("base_token_price_usd")),
            "price_change_h1": fnum(pct.get("h1"), 0.0),
            "price_change_h6": fnum(pct.get("h6"), 0.0),
            "price_change_h24": fnum(pct.get("h24"), 0.0),
            "volume_h24_usd": fnum(vol.get("h24"), 0.0),
            "volume_h1_usd": fnum(vol.get("h1"), 0.0),
            "reserve_usd": fnum(attr.get("reserve_in_usd"), 0.0),
            "fdv_usd": fnum(attr.get("fdv_usd")),
            "mcap_usd": fnum(attr.get("market_cap_usd")),
            "pool_created_at": attr.get("pool_created_at"),
            "txns_h24": {
                "buys": int(h24.get("buys") or 0),
                "sells": int(h24.get("sells") or 0),
                "buyers": int(h24.get("buyers") or 0),
                "sellers": int(h24.get("sellers") or 0),
            },
        }

    def _pools(self, path: str, limit: int, pages: int = 1) -> list[dict]:
        out: list[dict] = []
        for page in range(1, pages + 1):
            data = self.get(
                path, {"include": "base_token,quote_token,dex", "page": page}
            )
            tokens = {}
            for inc in data.get("included", []):
                if inc.get("type") == "token":
                    tokens[inc["id"]] = inc.get("attributes", {})
            out.extend(self._normalize_pool(p, tokens) for p in data.get("data", []))
            if len(data.get("data", [])) < 20:
                break
        return [p for p in out if p["mint"] and p["price_usd"]][:limit]

    def new_pools(self, limit: int = 20, pages: int = 1) -> list[dict]:
        """Newest pools on Solana (mostly fresh pump.fun launches)."""
        return self._pools("/onchain/networks/solana/new_pools", limit, pages)

    def token_pools(self, address: str, limit: int = 10, pages: int = 3) -> list[dict]:
        """Pools for one token where the token is the base asset,
        most liquid first. (A token can have several pools; the API
        returns newest first, so the most liquid pool is often not on
        page 1 — fetch several pages and sort by reserve.)"""
        pools = self._pools(
            f"/onchain/networks/solana/tokens/{address}/pools", 60, pages=pages
        )
        base_side = [p for p in pools if p["mint"] == address]
        base_side.sort(key=lambda p: p["reserve_usd"] or 0, reverse=True)
        return base_side[:limit]

    def trending_pools(self, limit: int = 20) -> list[dict]:
        """Trending pools on Solana (highest recent activity)."""
        return self._pools("/onchain/networks/solana/trending_pools", limit)

    def pools_multi(self, addresses: list[str]) -> dict[str, float]:
        """Current USD price per pool address (for paper-trade refresh)."""
        return {a: d["price_usd"] for a, d in self.pools_detail(addresses).items()}

    def pools_detail(self, addresses: list[str]) -> dict[str, dict]:
        """Current price + TVL per pool address (for paper-trade refresh
        and liquidity-drain detection)."""
        if not addresses:
            return {}
        joined = ",".join(addresses[:30])
        data = self.get(f"/onchain/networks/solana/pools/multi/{joined}")
        out: dict[str, dict] = {}
        for item in data.get("data", []):
            attr = item.get("attributes", {})
            try:
                out[attr["address"]] = {
                    "price_usd": float(attr["base_token_price_usd"]),
                    "reserve_usd": float(attr.get("reserve_in_usd") or 0),
                }
            except (KeyError, TypeError, ValueError):
                continue
        return out

    def tokens_multi(self, addresses: list[str]) -> list[dict]:
        """Token detail + top pools for up to 30 addresses (one call).

        Used to detect whether a pump.fun token has graduated to a
        Raydium / PumpSwap pool (top_pools includes the dex of each pool).
        """
        if not addresses:
            return []
        joined = ",".join(addresses[:30])
        try:
            data = self.get(
                f"/onchain/networks/solana/tokens/multi/{joined}",
                {"include": "top_pools"},
            )
        except CoinGeckoError:
            data = self.get(f"/onchain/networks/solana/tokens/multi/{joined}")
        out = []
        for item in data.get("data", []):
            attr = item.get("attributes", {})
            top_pools = []
            for rel_pool in (item.get("relationships", {}).get("top_pools", {}).get("data", []) or []):
                top_pools.append(rel_pool.get("id", ""))
            out.append(
                {
                    "address": attr.get("address"),
                    "name": attr.get("name"),
                    "symbol": attr.get("symbol"),
                    "fdv_usd": attr.get("fdv_usd"),
                    "market_cap_usd": attr.get("market_cap_usd"),
                    "top_pools": top_pools,
                    "included_pools": [
                        (inc.get("id"), inc.get("attributes", {}).get("name"))
                        for inc in data.get("included", [])
                        if inc.get("type") == "pool"
                    ],
                }
            )
        return out
