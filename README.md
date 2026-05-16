# Polymarket BTC 5-Minute AI Trading Bot

An experimental Python trading bot for Polymarket's BTC 5-minute Up/Down prediction markets. It discovers active BTC sessions, streams live market data, asks an OpenAI-compatible AI model for structured trade decisions, applies risk controls, and can run in either paper-trading or live-trading mode.

> This project is research software, not financial advice. Prediction markets and crypto trading can lose money quickly. Start in demo mode and review the code before connecting a funded wallet.

## Why This Exists

BTC 5-minute markets move fast. The interesting edge is not only predicting direction, but reacting to the short window where spot BTC, oracle timing, order-book depth, and market-implied probability can diverge. This bot was built as a compact framework for testing that idea with:

- real-time Polymarket session discovery
- live order-book and price-feed ingestion
- AI-assisted trade reasoning
- configurable risk limits
- forced exits before session resolution
- paper trading for fast iteration

## Features

- **Demo and live modes**: paper trade with real market data before risking funds.
- **AI strategy engine**: sends structured market context to an OpenAI-compatible chat-completions endpoint.
- **Session discovery**: finds current BTC 5-minute Up/Down sessions through Polymarket APIs.
- **Market data pipeline**: combines Gamma/CLOB API data and WebSocket streams.
- **Trade execution layer**: supports live order placement through `py-clob-client`.
- **Risk manager**: max position sizing, session loss limits, hourly loss limits, cooldowns, spread checks, and force exits.
- **Reporting**: session and daily performance summaries.

## Architecture

```text
config/
  settings.yaml          Strategy, risk, endpoint, and runtime settings
  .env.example           Safe template for local secrets

src/
  main.py                Application entry point and orchestration
  session_discovery.py   Current/next BTC session discovery
  data_collector.py      WebSocket and REST market data collection
  ai_engine.py           Prompting and AI decision parsing
  ai_client.py           OpenAI-compatible API client
  trade_executor.py      Demo/live order execution
  risk_manager.py        Circuit breakers and forced exits
  reporting/             Stats, display, and reports
```

Additional implementation notes are in [`parts/`](parts/).

## Installation

Python 3.11+ is recommended.

```bash
git clone https://github.com/realine0/polymarket-btc-5m-ai-trading-bot.git
cd polymarket-btc-5m-ai-trading-bot

python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Configuration

Create a local secrets file:

```bash
cp config/.env.example config/.env
chmod 600 config/.env
```

Fill in:

```bash
AI_BASE_URL=https://api.openai.com
AI_API_KEY=your_ai_api_key
```

Live trading also requires:

```bash
POLYMARKET_PRIVATE_KEY=0x...
POLYMARKET_WALLET_ADDRESS=0x...
POLYMARKET_FUNDER_ADDRESS=0x...
POLYMARKET_SIGNATURE_TYPE=0
```

Main strategy settings live in [`config/settings.yaml`](config/settings.yaml). The default mode is `demo`.

## Running

Demo mode:

```bash
python -m src.main --config config/settings.yaml
```

Live mode:

1. Set `mode: "live"` in `config/settings.yaml`.
2. Add wallet credentials to `config/.env`.
3. Start with small size limits.
4. Monitor the first sessions manually.

```bash
python -m src.main --config config/settings.yaml
```

## Safety Model

The bot is designed to fail closed where possible:

- no live trading unless `mode` is explicitly set to `live`
- secrets are loaded from environment variables only
- `.env` and log files are ignored by Git
- forced position exit before session end
- max position percentage per trade
- session and hourly loss limits
- spread and liquidity checks before entry
- stale data detection

These controls are not a guarantee. Review and test the implementation before any real-money use.

## Public Repo Notes

This repository intentionally does not include:

- API keys
- wallet private keys
- Polymarket API credentials
- local logs
- generated reports
- virtual environments or dependency caches

Use `config/.env.example` as the template for local configuration.

## Roadmap Ideas

- backtesting against archived BTC and Polymarket order-book data
- strategy evaluation dashboard
- better prompt/version tracking
- automated parameter sweeps in demo mode
- richer execution simulator with partial fills and latency assumptions
- containerized deployment profile

## Disclaimer

This software is provided for educational and research purposes. You are responsible for compliance with applicable laws, exchange rules, and risk management. Use at your own risk.
