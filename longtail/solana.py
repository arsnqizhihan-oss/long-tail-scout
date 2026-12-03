"""Solana JSON-RPC client (standard library only, public endpoint, no key).

On-chain source of record for token supply and holder concentration.
Every number from here is tagged source=solana-rpc in the output.

The public mainnet-beta endpoint rate-limits getTokenLargestAccounts
aggressively (JSON-RPC error 429), so this client retries with backoff
and caches results on disk (TTL 1h) to stay within limits.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

DEFAULT_RPC_URL = "https://api.mainnet-beta.solana.com"
_CACHE_TTL = 3600  # seconds


class SolanaRpcError(Exception):
    pass


class SolanaRpcClient:
    def __init__(self, rpc_url: str = DEFAULT_RPC_URL, timeout: int = 30,
                 cache_path: str | None = None):
        self.rpc_url = rpc_url
        self.timeout = timeout
        self._id = 0
        self.cache_path = cache_path
        self._cache: dict = {}
        if cache_path and os.path.exists(cache_path):
            try:
                with open(cache_path, encoding="utf-8") as f:
                    self._cache = json.load(f)
            except (OSError, ValueError):
                self._cache = {}

    # -- cache ----------------------------------------------------------
    def _cache_get(self, key: str):
        entry = self._cache.get(key)
        if not entry:
            return None
        if time.time() - entry.get("ts", 0) > _CACHE_TTL:
            return None
        return entry.get("value")

    def _cache_set(self, key: str, value) -> None:
        self._cache[key] = {"ts": time.time(), "value": value}
        if self.cache_path:
            try:
                os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
                with open(self.cache_path, "w", encoding="utf-8") as f:
                    json.dump(self._cache, f)
            except OSError:
                pass

    # -- transport ------------------------------------------------------
    def call(self, method: str, params: list) -> dict:
        self._id += 1
        body = json.dumps(
            {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        ).encode("utf-8")
        req = urllib.request.Request(
            self.rpc_url,
            data=body,
            headers={"Content-Type": "application/json"},
        )
        backoff = [2, 5, 12, 30]
        last_err: Exception | None = None
        for attempt in range(len(backoff) + 1):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                if "error" in payload:
                    code = payload["error"].get("code")
                    if code == 429 and attempt < len(backoff):
                        time.sleep(backoff[attempt])
                        continue
                    raise SolanaRpcError(f"{method}: {payload['error']}")
                return payload.get("result")
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code == 429 and attempt < len(backoff):
                    time.sleep(backoff[attempt])
                    continue
                raise SolanaRpcError(f"{method}: HTTP {e.code}") from e
            except (urllib.error.URLError, TimeoutError) as e:
                last_err = e
                if attempt < len(backoff):
                    time.sleep(backoff[attempt])
                    continue
        raise SolanaRpcError(f"{method} failed: {last_err}")

    def get_slot(self) -> int:
        return int(self.call("getSlot", []))

    def get_token_supply(self, mint: str) -> dict | None:
        """Return {'supply': float, 'decimals': int} or None on failure."""
        cached = self._cache_get(f"supply:{mint}")
        if cached is not None:
            return cached
        try:
            res = self.call("getTokenSupply", [mint])
            value = res["value"]
            out = {"supply": float(value["uiAmountString"]),
                   "decimals": int(value["decimals"])}
            self._cache_set(f"supply:{mint}", out)
            return out
        except Exception:
            return None

    def get_largest_accounts(self, mint: str) -> list[dict] | None:
        """Top 20 holders as [{'address', 'amount_ui'}] or None on failure."""
        cached = self._cache_get(f"largest:{mint}")
        if cached is not None:
            return cached
        try:
            res = self.call("getTokenLargestAccounts", [mint, {"commitment": "confirmed"}])
            out = [
                {"address": e["address"], "amount_ui": float(e["uiAmountString"])}
                for e in res["value"]
            ]
            self._cache_set(f"largest:{mint}", out)
            return out
        except Exception:
            return None

    def top10_pct(self, mint: str, total_supply: float) -> float | None:
        """Share of total supply held by the top 10 accounts (0-100)."""
        holders = self.get_largest_accounts(mint)
        if not holders or not total_supply:
            return None
        top10 = sum(h["amount_ui"] for h in holders[:10])
        return round(top10 / total_supply * 100, 2)
