"""Polymarket Smart Money, Whale Flow & Mispricing Scanner.

Queries the live Polymarket Gamma API, computes implied probabilities,
24h volume-to-liquidity flow ratio, bid-ask spread, 24h momentum,
composite edge_score (0-100), and signal classification.

Works both as an Apify Store Pay-Per-Event (PPE) Actor (using the `apify` SDK)
and standalone locally without requiring the `apify` package or any paid API keys.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GAMMA_MARKETS_URL = "https://gamma-api.polymarket.com/markets"
USER_AGENT = "apify-polymarket-smart-money/1.0 (+https://github.com/hpower2/apify-polymarket-smart-money)"

VALID_SIGNALS = {
    "HIGH_CONVICTION_FLOW",
    "MISPRICED_SPREAD",
    "MOMENTUM_BREAKOUT",
    "NEUTRAL",
}


def log(message: str) -> None:
    """Emit a timestamped, unbuffered log line."""
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] {message}", flush=True)


def _to_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_json_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
            return parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            return []
    return []


def compute_implied_probabilities(raw_market: dict[str, Any]) -> tuple[dict[str, float], float, float]:
    """Return (implied_probabilities, primary_probability, overround)."""
    outcomes = _parse_json_list(raw_market.get("outcomes"))
    prices = _parse_json_list(raw_market.get("outcomePrices"))

    implied: dict[str, float] = {}
    for idx, price_val in enumerate(prices):
        label = str(outcomes[idx]) if idx < len(outcomes) else f"Outcome_{idx + 1}"
        prob = max(0.0, min(1.0, _to_float(price_val, 0.0)))
        implied[label] = round(prob, 4)

    primary_prob = next(iter(implied.values()), 0.0)
    overround = round(sum(implied.values()) - 1.0, 4) if implied else 0.0
    return implied, primary_prob, overround


def classify_signal(
    volume_24h: float,
    liquidity: float,
    volume_to_liquidity_ratio: float,
    bid_ask_spread: float,
    price_change_24h: float,
) -> tuple[str, list[str]]:
    """Classify the primary trading signal and return all triggered signal flags."""
    triggered: list[str] = []

    if volume_to_liquidity_ratio >= 2.0 and volume_24h >= 50_000.0:
        triggered.append("HIGH_CONVICTION_FLOW")
    if bid_ask_spread >= 0.03 and liquidity >= 5_000.0:
        triggered.append("MISPRICED_SPREAD")
    if abs(price_change_24h) >= 0.07:
        triggered.append("MOMENTUM_BREAKOUT")

    primary = triggered[0] if triggered else "NEUTRAL"
    return primary, triggered


def compute_edge_score(
    volume_to_liquidity_ratio: float,
    bid_ask_spread: float,
    price_change_24h: float,
) -> float:
    """Compute a 0-100 composite edge score from flow, spread, and 24h momentum.

    Weights:
      - Smart-money flow (volume_24h / liquidity): up to 40 pts (saturates at 5.0x)
      - Bid-ask spread mispricing: up to 30 pts (saturates at 0.08 / 800 bps)
      - 24h price momentum: up to 30 pts (saturates at 0.15 / 15% move)
    """
    flow_pts = min(40.0, (max(0.0, volume_to_liquidity_ratio) / 5.0) * 40.0)
    spread_pts = min(30.0, (max(0.0, bid_ask_spread) / 0.08) * 30.0)
    momentum_pts = min(30.0, (abs(price_change_24h) / 0.15) * 30.0)
    return round(min(100.0, max(0.0, flow_pts + spread_pts + momentum_pts)), 2)


def analyze_market(raw_market: dict[str, Any], scanned_at: str | None = None) -> dict[str, Any]:
    """Transform a raw Polymarket Gamma market dict into an enriched analytics record."""
    scanned_ts = scanned_at or datetime.now(timezone.utc).isoformat()
    implied_probs, primary_prob, overround = compute_implied_probabilities(raw_market)

    volume_24h = _to_float(raw_market.get("volume24hr", raw_market.get("volume24hrClob", 0.0)))
    volume_total = _to_float(raw_market.get("volumeNum", raw_market.get("volume", 0.0)))
    liquidity = _to_float(raw_market.get("liquidityNum", raw_market.get("liquidity", 0.0)))

    vol_liq_ratio = round(volume_24h / max(liquidity, 1.0), 4)

    best_bid = _to_float(raw_market.get("bestBid"), 0.0)
    best_ask = _to_float(raw_market.get("bestAsk"), 0.0)
    raw_spread = raw_market.get("spread")
    if raw_spread is not None and raw_spread != "":
        bid_ask_spread = max(0.0, _to_float(raw_spread, 0.0))
    elif best_ask > 0.0 and best_bid >= 0.0 and best_ask >= best_bid:
        bid_ask_spread = best_ask - best_bid
    else:
        bid_ask_spread = 0.0
    bid_ask_spread = round(bid_ask_spread, 4)
    spread_bps = round(bid_ask_spread * 10_000.0, 1)

    price_change_24h = round(_to_float(raw_market.get("oneDayPriceChange"), 0.0), 4)
    momentum_24h_pct = round(price_change_24h * 100.0, 2)

    edge_score = compute_edge_score(vol_liq_ratio, bid_ask_spread, price_change_24h)
    signal, signals_triggered = classify_signal(
        volume_24h=volume_24h,
        liquidity=liquidity,
        volume_to_liquidity_ratio=vol_liq_ratio,
        bid_ask_spread=bid_ask_spread,
        price_change_24h=price_change_24h,
    )

    slug = str(raw_market.get("slug") or "")
    market_url = f"https://polymarket.com/event/{slug}" if slug else "https://polymarket.com"

    return {
        "market_id": str(raw_market.get("id") or ""),
        "question": str(raw_market.get("question") or ""),
        "slug": slug,
        "url": market_url,
        "end_date": raw_market.get("endDate") or raw_market.get("endDateIso"),
        "active": bool(raw_market.get("active", True)),
        "closed": bool(raw_market.get("closed", False)),
        "implied_probabilities": implied_probs,
        "primary_probability": primary_prob,
        "overround": overround,
        "volume_24h": round(volume_24h, 2),
        "volume_total": round(volume_total, 2),
        "liquidity": round(liquidity, 2),
        "volume_to_liquidity_ratio": vol_liq_ratio,
        "best_bid": round(best_bid, 4),
        "best_ask": round(best_ask, 4),
        "bid_ask_spread": bid_ask_spread,
        "spread_bps": spread_bps,
        "price_change_24h": price_change_24h,
        "momentum_24h_pct": momentum_24h_pct,
        "edge_score": edge_score,
        "signal": signal,
        "signals_triggered": signals_triggered,
        "scanned_at": scanned_ts,
    }


def fetch_gamma_markets(
    limit: int = 100,
    offset: int = 0,
    include_closed: bool = False,
    timeout: int = 20,
    retries: int = 3,
) -> list[dict[str, Any]]:
    """Fetch a page of markets from the live Polymarket Gamma API with retry."""
    params = {
        "limit": str(limit),
        "offset": str(offset),
        "order": "volume24hr",
        "ascending": "false",
    }
    if not include_closed:
        params["active"] = "true"
        params["closed"] = "false"

    url = f"{GAMMA_MARKETS_URL}?{urllib.parse.urlencode(params)}"
    last_err: Exception | None = None

    for attempt in range(1, retries + 1):
        try:
            log(f"GET {url} (attempt {attempt}/{retries})")
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/json",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
                data = json.loads(body.decode("utf-8"))
                if not isinstance(data, list):
                    raise ValueError(f"Expected list from Gamma API, got {type(data).__name__}")
                log(f"Fetched {len(data)} markets ({len(body)} bytes, HTTP {resp.status})")
                return data
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
            last_err = exc
            log(f"Attempt {attempt}/{retries} failed: {exc}")
            if attempt < retries:
                time.sleep(min(2.0 * attempt, 5.0))

    raise RuntimeError(f"Failed to fetch Polymarket Gamma markets after {retries} attempts: {last_err}")


def scan_polymarket(actor_input: dict[str, Any]) -> list[dict[str, Any]]:
    """Execute the full Polymarket smart-money scan based on validated input."""
    max_markets = max(1, min(500, int(actor_input.get("maxMarkets", 50))))
    min_volume_24h = max(0.0, _to_float(actor_input.get("minVolume24h", 1000.0), 1000.0))
    min_liquidity = max(0.0, _to_float(actor_input.get("minLiquidity", 500.0), 500.0))
    search_query = str(actor_input.get("searchQuery") or "").strip().lower()
    raw_signal_filter = actor_input.get("signalFilter") or []
    signal_filter = {s for s in raw_signal_filter if s in VALID_SIGNALS}
    include_closed = bool(actor_input.get("includeClosed", False))

    log(
        f"Starting Polymarket scan: maxMarkets={max_markets}, minVolume24h={min_volume_24h}, "
        f"minLiquidity={min_liquidity}, searchQuery='{search_query}', "
        f"signalFilter={sorted(signal_filter)}, includeClosed={include_closed}"
    )

    scanned_at = datetime.now(timezone.utc).isoformat()
    results: list[dict[str, Any]] = []
    page_size = 100
    max_pages = 5 if (search_query or signal_filter) else max(2, (max_markets // page_size) + 2)

    for page_idx in range(max_pages):
        offset = page_idx * page_size
        raw_page = fetch_gamma_markets(
            limit=page_size,
            offset=offset,
            include_closed=include_closed,
        )
        if not raw_page:
            break

        for raw_market in raw_page:
            analyzed = analyze_market(raw_market, scanned_at=scanned_at)

            if analyzed["volume_24h"] < min_volume_24h:
                continue
            if analyzed["liquidity"] < min_liquidity:
                continue
            if search_query:
                haystack = f"{analyzed['question']} {analyzed['slug']}".lower()
                if search_query not in haystack:
                    continue
            if signal_filter and analyzed["signal"] not in signal_filter:
                continue

            results.append(analyzed)

        if len(raw_page) < page_size:
            break
        if len(results) >= max_markets * 2 and not search_query:
            break

    results.sort(key=lambda item: (item["edge_score"], item["volume_24h"]), reverse=True)
    final_results = results[:max_markets]
    log(f"Scan complete: {len(final_results)} markets selected (from {len(results)} matching candidates)")
    return final_results


class _LocalActorAdapter:
    """Fallback adapter allowing standalone local runs without the `apify` package."""

    def __init__(self, local_input: dict[str, Any] | None = None) -> None:
        self._input = local_input or {}
        self.charges: list[dict[str, Any]] = []
        self.dataset: list[dict[str, Any]] = []
        self.kv_store: dict[str, Any] = {}

    async def __aenter__(self) -> "_LocalActorAdapter":
        log("Running in standalone local mode (apify SDK not active)")
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        out_dir = Path("storage/datasets")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / "default.json"
        payload = json.dumps(self.dataset, indent=2)
        out_file.write_text(payload, encoding="utf-8")
        log(f"Wrote {len(self.dataset)} records ({len(payload.encode('utf-8'))} bytes) to {out_file}")

    async def get_input(self) -> dict[str, Any]:
        return self._input

    async def charge(self, event_name: str, count: int = 1) -> None:
        self.charges.append({"event_name": event_name, "count": count})
        log(f"[PPE] Charged event='{event_name}' count={count}")

    async def push_data(self, data: list[dict[str, Any]] | dict[str, Any]) -> None:
        if isinstance(data, list):
            self.dataset.extend(data)
        else:
            self.dataset.append(data)

    async def set_value(self, key: str, value: Any) -> None:
        self.kv_store[key] = value


async def run_actor(local_input: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run the actor via Apify SDK when available, or via local fallback."""
    use_apify = False
    apify_actor_cls: Any = None

    if local_input is None and os.environ.get("APIFY_IS_AT_HOME") == "1":
        try:
            from apify import Actor as ApifyActor  # type: ignore[import-not-found]
            apify_actor_cls = ApifyActor
            use_apify = True
        except ImportError:
            use_apify = False
    elif local_input is None:
        try:
            from apify import Actor as ApifyActor  # type: ignore[import-not-found]
            apify_actor_cls = ApifyActor
            use_apify = True
        except ImportError:
            use_apify = False

    if use_apify and apify_actor_cls is not None:
        async with apify_actor_cls:
            actor_input = await apify_actor_cls.get_input() or {}
            if hasattr(apify_actor_cls, "charge"):
                await apify_actor_cls.charge(event_name="actor-start", count=1)
            results = await asyncio.to_thread(scan_polymarket, actor_input)
            if results:
                await apify_actor_cls.push_data(results)
                if hasattr(apify_actor_cls, "charge"):
                    await apify_actor_cls.charge(event_name="market-analyzed", count=len(results))
            summary = {
                "total_markets": len(results),
                "top_signal": results[0]["signal"] if results else "NEUTRAL",
                "top_edge_score": results[0]["edge_score"] if results else 0.0,
            }
            await apify_actor_cls.set_value("OUTPUT", summary)
            return {"results": results, "summary": summary}

    adapter = _LocalActorAdapter(local_input=local_input)
    async with adapter:
        actor_input = await adapter.get_input()
        await adapter.charge(event_name="actor-start", count=1)
        results = await asyncio.to_thread(scan_polymarket, actor_input)
        if results:
            await adapter.push_data(results)
            await adapter.charge(event_name="market-analyzed", count=len(results))
        summary = {
            "total_markets": len(results),
            "top_signal": results[0]["signal"] if results else "NEUTRAL",
            "top_edge_score": results[0]["edge_score"] if results else 0.0,
            "charges": adapter.charges,
        }
        await adapter.set_value("OUTPUT", summary)
        return {"results": results, "summary": summary}


def _parse_cli_input(argv: list[str] | None = None) -> dict[str, Any] | None:
    parser = argparse.ArgumentParser(description="Polymarket Smart Money Scanner Actor")
    parser.add_argument("--input-json", type=str, default=None, help="JSON string of Actor input")
    args, _ = parser.parse_known_args(argv)
    if args.input_json:
        return json.loads(args.input_json)
    env_input = os.environ.get("APIFY_LOCAL_INPUT")
    if env_input:
        return json.loads(env_input)
    return None


async def main(argv: list[str] | None = None) -> None:
    local_input = _parse_cli_input(argv)
    output = await run_actor(local_input=local_input)
    log(f"Actor finished successfully: {json.dumps(output['summary'])}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
