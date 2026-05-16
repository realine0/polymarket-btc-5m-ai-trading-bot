# POLYMARKET BTC 5-MINUTE SESSION TRADING BOT — MASTER PROJECT PLAN

## PART 1: Project Overview & Architecture

### 1.1 Project Purpose

This bot autonomously trades on Polymarket's BTC 5-minute Up/Down session markets. It monitors real-time Bitcoin price data from multiple sources, discovers active sessions, consults an AI model for trade decisions, executes trades, and closes all positions before session expiry. The bot operates in two modes: **demo** (paper trading with real market data, no real orders) and **live** (real orders with real money).

### 1.2 Target Market Type

**Market:** Polymarket BTC 5-Minute Sessions
**Structure:** Each session is a binary market asking "Will Bitcoin price be above $X at the end of this 5-minute window?"
**Outcomes:** Two tokens per session — "Up" (or "Yes") and "Down" (or "No")
**Resolution:** Automatic, based on Chainlink BTC/USD oracle price at session end
**Resolution Rule:** If BTC price ≥ strike price at session end → Up wins (redeems $1). If BTC price < strike price → Down wins (redeems $1).
**Session Cadence:** Sessions run continuously, one after another, 24/7.

### 1.3 Core Strategy

The bot exploits the time lag between real-time BTC price movements and Polymarket session token pricing. When BTC price moves in a direction that makes one outcome more likely, the bot buys the underpriced token early and sells it at a profit as the market reprices — all before the session ends.

**Example flow:**
1. Session starts. Strike = $67,000. BTC = $67,000. Up token ≈ $0.50, Down token ≈ $0.50.
2. BTC drops to $66,920. Up token drops to ~$0.35. Down token rises to ~$0.65.
3. Bot detects BTC momentum reversing upward (via Binance feed, which leads Chainlink by milliseconds to seconds).
4. Bot buys Up token at $0.35.
5. BTC recovers to $66,960. Up token rises to $0.42.
6. Bot sells Up token at $0.42. Profit: $0.07/share minus fees.
7. Session ends. Bot holds no tokens.

### 1.4 High-Level Architecture

```
┌─────────────────────────────────────────────────────────┐
│                      BOT CORE                           │
│                                                         │
│  ┌──────────────┐  ┌──────────────┐  ┌───────────────┐  │
│  │   Session     │  │    Data      │  │   AI Strategy │  │
│  │   Manager     │  │  Collector   │  │    Engine     │  │
│  │              │  │              │  │               │  │
│  │ - Find       │  │ - Chainlink  │  │ - Build       │  │
│  │   sessions   │  │   WS price   │  │   context     │  │
│  │ - Track      │  │ - Binance    │  │ - Call AI     │  │
│  │   lifecycle  │  │   WS price   │  │ - Parse       │  │
│  │ - Transition │  │ - Order book │  │   config      │  │
│  │   to next    │  │   WS stream  │  │ - Validate    │  │
│  └──────┬───────┘  │ - Session    │  │   response    │  │
│         │          │   metadata   │  └───────┬───────┘  │
│         │          └──────┬───────┘          │          │
│         │                 │                  │          │
│         ▼                 ▼                  ▼          │
│  ┌─────────────────────────────────────────────────┐    │
│  │              Trade Executor                      │    │
│  │                                                  │    │
│  │  - Execute AI decisions (buy/sell)               │    │
│  │  - Monitor open positions                        │    │
│  │  - Take profit / stop loss                       │    │
│  │  - DEMO: simulate fills from real orderbook      │    │
│  │  - LIVE: send real orders via SDK                │    │
│  └──────────────────────┬──────────────────────────┘    │
│                         │                               │
│  ┌──────────────────────▼──────────────────────────┐    │
│  │              Risk Manager                        │    │
│  │                                                  │    │
│  │  - Force exit 20s before session end             │    │
│  │  - Enforce position size limits                  │    │
│  │  - Enforce max loss per session                  │    │
│  │  - Heartbeat management (3 independent)          │    │
│  │  - Balance verification                          │    │
│  │  - Error handling & circuit breaker              │    │
│  └──────────────────────┬──────────────────────────┘    │
│                         │                               │
│  ┌──────────────────────▼──────────────────────────┐    │
│  │              Reporter                            │    │
│  │                                                  │    │
│  │  - Per-session P&L                               │    │
│  │  - Cumulative performance                        │    │
│  │  - Trade log with timestamps                     │    │
│  │  - AI decision log                               │    │
│  └─────────────────────────────────────────────────┘    │
│                                                         │
└─────────────────────────────────────────────────────────┘
```

### 1.5 Technology Stack

**Language:** Python 3.11+
**Trading SDK:** `py-clob-client` (official Polymarket Python SDK)
**Persistent Storage:** SQLite3 (Python stdlib — no external dependency)
**AI Model:** `gpt-4.1-nano-2025-04-14` via custom OpenAI-compatible endpoint (`/v1/chat/completions`)
**AI Context Window:** 1,047,576 tokens
**AI Max Output:** 32,768 tokens
**WebSocket:** `websockets` library (Python)
**HTTP:** `httpx` or `requests` for REST calls
**Async Framework:** `asyncio` for concurrent WebSocket connections and event loops
**Configuration:** Environment variables + YAML/JSON config file

### 1.6 External Services & Endpoints

| Service | Endpoint | Auth | Purpose |
|---|---|---|---|
| Polymarket CLOB API | `https://clob.polymarket.com` | L2 (HMAC) | Trading, order book, market data |
| Polymarket Gamma API | `https://gamma-api.polymarket.com` | None | Session/market discovery |
| RTDS WebSocket | `wss://ws-live-data.polymarket.com` | None | Real-time BTC price (Chainlink + Binance) |
| Market Channel WS | `wss://ws-subscriptions-clob.polymarket.com/ws/market` | None | Order book updates, new markets, resolutions |
| User Channel WS | `wss://ws-subscriptions-clob.polymarket.com/ws/user` | L2 creds | Order/trade status updates (LIVE mode only) |
| AI API | Custom base URL (user-configured) | API key | Strategy decisions |

### 1.7 Operating Modes

**DEMO Mode:**
- All market data is real (live prices, live order book, live sessions).
- No real orders are sent to Polymarket.
- Fills are simulated using real-time best bid/ask prices.
- Fees are calculated using the real fee formula.
- Virtual balance is tracked.
- Full reporting is generated.
- Purpose: Validate strategy, tune AI, identify bugs — zero financial risk.

**LIVE Mode:**
- Everything is real — real orders, real money, real fills.
- Identical decision pipeline to DEMO mode.
- Switch from DEMO to LIVE by changing a single configuration flag.
- Additional safety: heartbeat management, balance verification, allowance checks.

### 1.8 Concurrency Model

The bot runs multiple concurrent async tasks:

| Task | Description | Frequency |
|---|---|---|
| `rtds_price_stream` | RTDS WebSocket for Chainlink + Binance prices | Continuous stream |
| `market_ws_stream` | Market Channel WebSocket for order book + events | Continuous stream |
| `user_ws_stream` | User Channel WebSocket for trade/order updates (LIVE only) | Continuous stream |
| `session_monitor` | Polls/monitors for active and upcoming sessions | Every 5-10 seconds |
| `heartbeat_ws_rtds` | PING to RTDS WebSocket | Every 5 seconds |
| `heartbeat_ws_clob` | PING to Market/User Channel WebSocket | Every 10 seconds |
| `heartbeat_rest_api` | `post_heartbeat()` to CLOB REST API (LIVE only) | Every 5 seconds |
| `strategy_loop` | Main decision loop — collect data, call AI, execute | Every 1-3 seconds during active session |
| `risk_monitor` | Monitors positions, enforces time-based exits, stop-losses | Every 1 second during active position |

### 1.9 Directory Structure

```
polymarket-btc-bot/
├── config/
│   ├── settings.yaml          # Bot configuration
│   └── .env                   # Secrets (API keys, private key)
├── src/
│   ├── main.py                # Entry point
│   ├── session_manager.py     # Session discovery & lifecycle
│   ├── data_collector.py      # WebSocket connections & data aggregation
│   ├── ai_engine.py           # AI prompt building & response parsing
│   ├── trade_executor.py      # Order execution (demo + live)
│   ├── risk_manager.py        # Safety systems
│   ├── reporter.py            # P&L tracking & reporting
│   ├── models.py              # Data models / dataclasses
│   ├── constants.py           # All rules, limits, constants
│   └── utils.py               # Helpers (time, parsing, etc.)
├── logs/
│   └── sessions/              # Per-session trade logs
├── tests/
│   └── ...
├── requirements.txt
└── README.md
```

### 1.10 Data Flow — One Session Lifecycle

```
[Session Discovery]
       │
       ▼
  Gamma API: Find active BTC 5m session
  Extract: condition_id, token_ids (Up/Down), strike_price,
           start_time, end_time, tick_size, neg_risk
       │
       ▼
[Data Collection Starts]
       │
       ├── Subscribe RTDS WS: Chainlink btc/usd + Binance btcusdt
       ├── Subscribe Market WS: session token_ids (order book)
       └── (LIVE) Subscribe User WS: session condition_id
       │
       ▼
[Strategy Loop — repeats every 1-3 seconds]
       │
       ├── Collect snapshot:
       │   - Current BTC price (Chainlink + Binance)
       │   - Strike price
       │   - Time remaining in session
       │   - Up/Down token prices (best bid, best ask, midpoint)
       │   - Order book depth (top 5 levels)
       │   - Recent price momentum (last 30s-60s direction & speed)
       │   - Current volatility estimate
       │   - Bot's current balance
       │   - Bot's current position (if any)
       │   - Today's cumulative P&L
       │
       ├── Send snapshot to AI → Receive trade config
       │   Config includes: action (buy/sell/hold/exit),
       │   direction (up/down), size (% of balance),
       │   take_profit, stop_loss, max_hold_time,
       │   confidence (low/medium/high), order_type
       │
       ├── Validate AI response against risk rules
       │
       ├── Execute decision:
       │   - If BUY: place order (DEMO: simulate, LIVE: real)
       │   - If SELL/EXIT: close position
       │   - If HOLD: do nothing
       │
       └── Update position tracking
       │
       ▼
[Position Monitor — if position is open]
       │
       ├── Check take_profit hit → SELL
       ├── Check stop_loss hit → SELL
       ├── Check max_hold_time exceeded → SELL
       └── Check 20s before session end → FORCE SELL
       │
       ▼
[Session End]
       │
       ├── Verify no tokens held (critical safety check)
       ├── Generate session report
       ├── Update cumulative stats
       └── Transition to next session
```