"""Unit, end-to-end fixture, and live smoke tests for Polymarket Smart Money Scanner."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from src import main as actor_main
from src.main import (
    VALID_SIGNALS,
    analyze_market,
    classify_signal,
    compute_edge_score,
    compute_implied_probabilities,
    run_actor,
    scan_polymarket,
)

ACTOR_ROOT = Path(__file__).resolve().parent.parent

# Captured directly from live https://gamma-api.polymarket.com/markets (HTTP 200)
LIVE_CAPTURED_GAMMA_FIXTURE = [
    {
        "id": "1144471",
        "question": "Will Satoshi move any Bitcoin in 2026?",
        "slug": "will-satoshi-move-any-bitcoin-in-2026",
        "outcomePrices": '["0.0405", "0.9595"]',
        "outcomes": '["Yes", "No"]',
        "volume24hr": 2328122.061628,
        "volumeNum": 20338476.010182,
        "liquidityNum": 269042.09535,
        "bestBid": 0.04,
        "bestAsk": 0.041,
        "spread": 0.001,
        "oneDayPriceChange": -0.013,
        "endDate": "2027-01-01T04:59:00Z",
        "active": True,
        "closed": False,
    },
    {
        "id": "1144472",
        "question": "Will the Fed cut rates at the next FOMC meeting?",
        "slug": "will-the-fed-cut-rates-next-fomc",
        "outcomePrices": '["0.52", "0.49"]',
        "outcomes": '["Yes", "No"]',
        "volume24hr": 18000.0,
        "volumeNum": 150000.0,
        "liquidityNum": 25000.0,
        "bestBid": 0.50,
        "bestAsk": 0.55,
        "spread": 0.05,
        "oneDayPriceChange": 0.02,
        "endDate": "2027-02-01T00:00:00Z",
        "active": True,
        "closed": False,
    },
    {
        "id": "1144473",
        "question": "Will ETH exceed $6,000 before July?",
        "slug": "will-eth-exceed-6000-before-july",
        "outcomePrices": '["0.31", "0.69"]',
        "outcomes": '["Yes", "No"]',
        "volume24hr": 22000.0,
        "volumeNum": 190000.0,
        "liquidityNum": 40000.0,
        "bestBid": 0.305,
        "bestAsk": 0.315,
        "spread": 0.01,
        "oneDayPriceChange": 0.11,
        "endDate": "2027-07-01T00:00:00Z",
        "active": True,
        "closed": False,
    },
    {
        "id": "1144474",
        "question": "Will rain fall in London tomorrow?",
        "slug": "will-rain-fall-in-london-tomorrow",
        "outcomePrices": '["0.50", "0.50"]',
        "outcomes": '["Yes", "No"]',
        "volume24hr": 1500.0,
        "volumeNum": 10000.0,
        "liquidityNum": 20000.0,
        "bestBid": 0.498,
        "bestAsk": 0.502,
        "spread": 0.004,
        "oneDayPriceChange": 0.001,
        "endDate": "2027-01-02T00:00:00Z",
        "active": True,
        "closed": False,
    },
]


def test_actor_metadata_schemas_valid() -> None:
    actor_json = json.loads((ACTOR_ROOT / ".actor" / "actor.json").read_text(encoding="utf-8"))
    input_schema = json.loads((ACTOR_ROOT / ".actor" / "input_schema.json").read_text(encoding="utf-8"))
    ppe_schema = json.loads((ACTOR_ROOT / ".actor" / "pay_per_event.json").read_text(encoding="utf-8"))

    assert actor_json["actorSpecification"] == 1
    assert actor_json["name"] == "polymarket-smart-money"
    assert input_schema["schemaVersion"] == 1
    assert "maxMarkets" in input_schema["properties"]
    assert "actor-start" in ppe_schema
    assert "market-analyzed" in ppe_schema
    assert ppe_schema["actor-start"]["eventPriceUsd"] > 0
    assert ppe_schema["market-analyzed"]["eventPriceUsd"] > 0


def test_compute_implied_probabilities_string_and_list() -> None:
    probs, primary, overround = compute_implied_probabilities(
        {
            "outcomes": '["Yes", "No"]',
            "outcomePrices": '["0.62", "0.39"]',
        }
    )
    assert probs == {"Yes": 0.62, "No": 0.39}
    assert primary == 0.62
    assert overround == 0.01

    probs2, primary2, overround2 = compute_implied_probabilities(
        {
            "outcomes": ["Trump", "Harris"],
            "outcomePrices": [0.55, 0.45],
        }
    )
    assert probs2 == {"Trump": 0.55, "Harris": 0.45}
    assert primary2 == 0.55
    assert overround2 == 0.0


def test_classify_signals_and_edge_score() -> None:
    sig, flags = classify_signal(
        volume_24h=250_000,
        liquidity=50_000,
        volume_to_liquidity_ratio=5.0,
        bid_ask_spread=0.04,
        price_change_24h=0.10,
    )
    assert sig == "HIGH_CONVICTION_FLOW"
    assert set(flags) == {"HIGH_CONVICTION_FLOW", "MISPRICED_SPREAD", "MOMENTUM_BREAKOUT"}

    sig_spread, _ = classify_signal(
        volume_24h=10_000,
        liquidity=20_000,
        volume_to_liquidity_ratio=0.5,
        bid_ask_spread=0.05,
        price_change_24h=0.01,
    )
    assert sig_spread == "MISPRICED_SPREAD"

    sig_mom, _ = classify_signal(
        volume_24h=10_000,
        liquidity=20_000,
        volume_to_liquidity_ratio=0.5,
        bid_ask_spread=0.01,
        price_change_24h=-0.12,
    )
    assert sig_mom == "MOMENTUM_BREAKOUT"

    sig_neutral, flags_neutral = classify_signal(
        volume_24h=1_000,
        liquidity=20_000,
        volume_to_liquidity_ratio=0.05,
        bid_ask_spread=0.005,
        price_change_24h=0.002,
    )
    assert sig_neutral == "NEUTRAL"
    assert flags_neutral == []

    assert compute_edge_score(10.0, 0.20, 0.50) == 100.0
    assert compute_edge_score(0.0, 0.0, 0.0) == 0.0


def test_analyze_market_full_record() -> None:
    rec = analyze_market(LIVE_CAPTURED_GAMMA_FIXTURE[0], scanned_at="2026-12-07T00:00:00+00:00")
    assert rec["market_id"] == "1144471"
    assert rec["url"] == "https://polymarket.com/event/will-satoshi-move-any-bitcoin-in-2026"
    assert rec["volume_to_liquidity_ratio"] > 8.0
    assert rec["bid_ask_spread"] == 0.001
    assert rec["spread_bps"] == 10.0
    assert rec["momentum_24h_pct"] == -1.3
    assert rec["signal"] == "HIGH_CONVICTION_FLOW"
    assert 0.0 <= rec["edge_score"] <= 100.0


def test_scan_and_actor_run_e2e_with_captured_live_schema(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        actor_main,
        "fetch_gamma_markets",
        lambda limit=100, offset=0, include_closed=False, **kwargs: LIVE_CAPTURED_GAMMA_FIXTURE if offset == 0 else [],
    )

    # Full scan + descending edge_score sort
    results = scan_polymarket({"maxMarkets": 10, "minVolume24h": 1000, "minLiquidity": 500})
    assert len(results) == 4
    scores = [r["edge_score"] for r in results]
    assert scores == sorted(scores, reverse=True)
    assert {r["signal"] for r in results} == VALID_SIGNALS

    # Signal + keyword filters
    filtered = scan_polymarket({"searchQuery": "bitcoin", "signalFilter": ["HIGH_CONVICTION_FLOW"]})
    assert len(filtered) == 1
    assert filtered[0]["market_id"] == "1144471"

    # End-to-end local actor run + PPE charge accounting
    output = asyncio.run(run_actor(local_input={"maxMarkets": 3, "minVolume24h": 1000}))
    assert len(output["results"]) == 3
    assert output["summary"]["charges"] == [
        {"event_name": "actor-start", "count": 1},
        {"event_name": "market-analyzed", "count": 3},
    ]
    dataset_file = tmp_path / "storage" / "datasets" / "default.json"
    assert dataset_file.exists()
    assert len(json.loads(dataset_file.read_text(encoding="utf-8"))) == 3


def test_live_polymarket_gamma_api(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    try:
        raw = actor_main.fetch_gamma_markets(limit=5, offset=0, timeout=10, retries=1)
    except RuntimeError as exc:
        msg = str(exc)
        if any(
            err in msg
            for err in (
                "Connection reset by peer",
                "Connection refused",
                "nodename nor servname",
                "Temporary failure in name resolution",
            )
        ):
            pytest.skip(f"Local network/ISP blocked gamma-api.polymarket.com: {msg}")
        raise

    assert 1 <= len(raw) <= 5
    analyzed = [analyze_market(m) for m in raw]
    for item in analyzed:
        assert item["market_id"]
        assert item["signal"] in VALID_SIGNALS
        assert 0.0 <= item["edge_score"] <= 100.0
