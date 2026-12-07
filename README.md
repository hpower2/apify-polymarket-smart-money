# Polymarket Smart Money, Whale Flow & Mispricing Scanner

Scan live **Polymarket** prediction markets in real time to detect **smart-money whale flow**, **bid-ask mispricing spreads**, and **24-hour momentum breakouts** — scored with a composite `edge_score` (`0–100`).

Built for **quant researchers, prediction-market traders, AI agents (MCP), and n8n automation pipelines**. **Zero paid API keys required.**

---

## Why Use This Actor?

- **Smart-Money Flow Detection (`volume_to_liquidity_ratio`)**: Identifies markets where 24h trading volume heavily exceeds resting order-book liquidity — a primary indicator of informed whale positioning.
- **Bid-Ask Spread & Overround Scanner**: Calculates live `bid_ask_spread`, `spread_bps`, and implied probability `overround` to surface market-making and arbitrage edges.
- **24h Momentum Breakouts**: Flags sudden repricing events (`oneDayPriceChange` / `momentum_24h_pct`) across active markets.
- **Composite `edge_score` (0–100) & Signal Classification**: Ranks every market into `HIGH_CONVICTION_FLOW`, `MISPRICED_SPREAD`, `MOMENTUM_BREAKOUT`, or `NEUTRAL`.
- **Zero External API Keys**: Connects directly to the public Polymarket Gamma API (`https://gamma-api.polymarket.com/markets`).

---

## Pay-Per-Event (PPE) Pricing

| Event | Description | Price (USD) |
|---|---|---|
| `actor-start` | Charged once per Actor run | `$0.005` |
| `market-analyzed` | Charged per Polymarket market analyzed & returned | `$0.002` |

---

## Input Example (Copy-Paste JSON)

```json
{
  "maxMarkets": 25,
  "minVolume24h": 5000,
  "minLiquidity": 1000,
  "searchQuery": "",
  "signalFilter": [],
  "includeClosed": false
}
```

### Output Example

```json
{
  "market_id": "1144471",
  "question": "Will Satoshi move any Bitcoin in 2026?",
  "slug": "will-satoshi-move-any-bitcoin-in-2026",
  "url": "https://polymarket.com/event/will-satoshi-move-any-bitcoin-in-2026",
  "end_date": "2027-01-01T04:59:00Z",
  "active": true,
  "closed": false,
  "implied_probabilities": {
    "Yes": 0.0405,
    "No": 0.9595
  },
  "primary_probability": 0.0405,
  "overround": 0.0,
  "volume_24h": 2328122.06,
  "volume_total": 20338476.01,
  "liquidity": 269042.1,
  "volume_to_liquidity_ratio": 8.6534,
  "best_bid": 0.04,
  "best_ask": 0.041,
  "bid_ask_spread": 0.001,
  "spread_bps": 10.0,
  "price_change_24h": -0.013,
  "momentum_24h_pct": -1.3,
  "edge_score": 42.98,
  "signal": "HIGH_CONVICTION_FLOW",
  "signals_triggered": ["HIGH_CONVICTION_FLOW"],
  "scanned_at": "2026-12-07T05:38:07+00:00"
}
```

---

## Use with Apify MCP (Claude Desktop / Cursor)

Add the Apify MCP server to your `claude_desktop_config.json` or `.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "apify": {
      "command": "npx",
      "args": [
        "-y",
        "@apify/actors-mcp-server",
        "--actors",
        "hpower2/polymarket-smart-money"
      ],
      "env": {
        "APIFY_TOKEN": "<YOUR_APIFY_TOKEN>"
      }
    }
  }
}
```

Then prompt Claude or Cursor:
> *"Scan the top 20 Polymarket markets with at least $25,000 in 24h volume and summarize all HIGH_CONVICTION_FLOW signals."*

---

## Use with n8n

Use the **HTTP Request** node (or the official **Apify** n8n node) to trigger a synchronous dataset run:

- **Method:** `POST`
- **URL:** `https://api.apify.com/v2/acts/hpower2~polymarket-smart-money/run-sync-get-dataset-items?token={{$env.APIFY_TOKEN}}`
- **Body (JSON):**
```json
{
  "maxMarkets": 20,
  "minVolume24h": 10000,
  "signalFilter": ["HIGH_CONVICTION_FLOW", "MISPRICED_SPREAD"]
}
```
Pipe the output straight into Slack, Telegram, Discord, or Google Sheets for automated smart-money alerts.

---

## Run Locally (Standalone — Zero Dependencies)

```bash
python3 -u -m src --input-json '{"maxMarkets": 10, "minVolume24h": 5000}'
```

Run tests:

```bash
pytest -v
```
