# PART 2: Rules & Constants Reference

This part serves as the single source of truth for every rule, constant, limit, and constraint the bot must obey. The AI agent coding this bot should reference this part whenever implementing any validation, limit check, or business logic.

---

## 2.1 Polymarket Platform Rules

### 2.1.1 Authentication Rules

```
AUTH_RULE_001: L1 Authentication
- Purpose: One-time API credential creation
- Method: EIP-712 signature with private key
- Function: client.create_or_derive_api_creds()
- Output: api_key, api_secret, api_passphrase
- Storage: Must be stored securely, reused across sessions
- Note: Each wallet can only have ONE active API key at a time
- Creating a new key invalidates the previous one

AUTH_RULE_002: L2 Authentication
- Purpose: All authenticated API requests (trading, queries)
- Method: HMAC-SHA256 signature
- Headers required on every authenticated request:
  - POLY_ADDRESS: wallet address
  - POLY_SIGNATURE: HMAC-SHA256 signature of request
  - POLY_TIMESTAMP: Unix timestamp of request
  - POLY_API_KEY: API key from L1 creation
  - POLY_PASSPHRASE: passphrase from L1 creation
- SDK handles this automatically when credentials are provided

AUTH_RULE_003: Signature Types
- Type 0 (EOA): Standalone wallet, bot's own private key
  - Requires POL token for gas on Polygon
  - Simplest setup
- Type 1 (POLY_PROXY): Polymarket account via Magic Link
  - Requires private key export
  - Supports gasless transactions
- Type 2 (GNOSIS_SAFE): Polymarket account via browser wallet
  - Uses proxy wallet as funder address
  - Supports gasless transactions
  - Recommended for production
- Bot must pass correct signature_type when initializing ClobClient

AUTH_RULE_004: Private Key Requirement
- Private key is needed for EVERY order placement (EIP-712 signing)
- Not just for initial setup — ongoing requirement
- Bot must have continuous access to private key at runtime
- Never log or expose private key in output/reports

AUTH_RULE_005: API Key Recovery
- deriveApiKey(nonce) recovers existing credentials if nonce is known
- If both credentials and nonce are lost, create new ones (invalidates old)
- Bot should store the nonce used during initial setup
```

### 2.1.2 Order Rules

```
ORDER_RULE_001: Order Types
- GTC (Good-Til-Cancelled): Rests on book until filled or cancelled
  - Use for: passive limit orders, maker strategy
- GTD (Good-Til-Date): Expires at specified Unix timestamp
  - Use for: time-bound orders aligned with session end
  - IMPORTANT: Security threshold of 60 seconds
  - To expire in N seconds, set expiration = now + 60 + N
  - Example: 30s effective lifetime → expiration = now + 90
- FOK (Fill-Or-Kill): Fill entirely immediately or cancel entire order
  - BUY: specify dollar amount to spend
  - SELL: specify number of shares to sell
  - Use for: aggressive entry/exit, guaranteed full fill or nothing
- FAK (Fill-And-Kill): Fill what's available immediately, cancel rest
  - Use for: partial fills acceptable
  - At least one match is required or order is rejected

ORDER_RULE_002: Post-Only Orders
- Only works with GTC and GTD
- If order would cross the spread (match immediately), it is REJECTED
- Guarantees maker status (never taker)
- Cannot combine with FOK or FAK
- Use for: ensuring maker fee advantage

ORDER_RULE_003: Tick Size Compliance
- Every order price MUST conform to the market's tick size
- Non-conforming prices are REJECTED
- Possible tick sizes: "0.1", "0.01", "0.001", "0.0001"
- Always fetch tick_size at runtime: client.get_tick_size(token_id)
- Also available in market object: minimum_tick_size field
- CRITICAL: tick_size can change mid-session (tick_size_change WS event)
  - If price > 0.96 or price < 0.04, tick size changes
  - Bot must update cached tick_size immediately upon receiving this event

ORDER_RULE_004: Minimum Order Size
- Each market has a minimum_order_size
- Orders below this threshold are REJECTED
- Fetch from market object or order book response: min_order_size field
- Typical minimum: 5 shares

ORDER_RULE_005: Price Range
- All prices are between 0.00 and 1.00 (exclusive of extremes)
- Price represents implied probability
- Price must be a multiple of tick_size
- Examples with tick_size "0.01": valid = 0.01, 0.50, 0.99
  invalid = 0.005, 0.123

ORDER_RULE_006: Balance Reservation
- When you place an order, the full order value is reserved from balance
- maxOrderSize = balance - sum(openOrderSize - filledAmount)
- You cannot place orders exceeding available (unreserved) balance
- Error if exceeded: INVALID_ORDER_NOT_ENOUGH_BALANCE

ORDER_RULE_007: Allowance Requirement
- Before first trade, funder address must approve Exchange contract
- BUY orders: USDC.e allowance >= spending amount
- SELL orders: conditional token allowance >= selling amount
- This is a one-time setup per token type
- Without allowance, orders are rejected

ORDER_RULE_008: Batch Orders
- Maximum 15 orders per batch request (POST /orders)
- Each order in batch is independently validated
- Per-order errors returned individually in response array

ORDER_RULE_009: Negative Risk Flag
- Binary markets (like BTC 5m Up/Down): typically neg_risk = false
- Multi-outcome markets (3+ outcomes): neg_risk = true
- ALWAYS check at runtime: client.get_neg_risk(token_id)
- Pass correct value in order options, wrong value = rejection

ORDER_RULE_010: Fee Inclusion
- SDK automatically fetches and includes feeRateBps in signed orders
- If using REST API directly, must manually fetch and include
- feeRateBps is part of the signed payload — signature validates it
- Never hardcode fee rates — always fetch dynamically

ORDER_RULE_011: Order Amounts Format
- makerAmount and takerAmount use 6-decimal fixed-point math
- USDC.e has 6 decimals
- $1.00 = "1000000", $0.50 = "500000", $100 = "100000000"
- SDK handles conversion automatically

ORDER_RULE_012: Duplicate Orders
- Identical orders (same params) are rejected: INVALID_ORDER_DUPLICATED
- Use different salt or nonce to differentiate

ORDER_RULE_013: Order Cancellation
- Cancel single: client.cancel(order_id)
- Cancel multiple: client.cancel_orders([id1, id2, ...])
- Cancel all: client.cancel_all()
- Cancel by market: client.cancel_market_orders(market=condition_id)
- Only unfilled portion can be cancelled (partial fills are permanent)
- Fallback: onchain cancellation via Exchange contract if API unavailable
```

### 2.1.3 Heartbeat Rules

```
HEARTBEAT_RULE_001: REST API Heartbeat (Order Protection)
- Endpoint: client.post_heartbeat(heartbeat_id)
- Interval: Every 5 seconds
- Timeout: If no valid heartbeat within 10 seconds (+5s buffer)
  → ALL open orders are automatically cancelled
- First request: use empty string "" as heartbeat_id
- Subsequent requests: use heartbeat_id from previous response
- If expired/invalid ID sent: server returns 400 with correct ID
  → Update local ID and retry immediately
- This is CRITICAL — failure means all orders vanish
- LIVE mode only (not needed in DEMO mode)

HEARTBEAT_RULE_002: CLOB WebSocket Heartbeat
- Applies to: Market Channel WS + User Channel WS
- Send: text message "PING" every 10 seconds
- Expect: server responds with "PONG"
- If PING not sent within ~10 seconds: connection is closed
- Must reconnect and resubscribe if connection drops

HEARTBEAT_RULE_003: RTDS WebSocket Heartbeat
- Applies to: RTDS (price stream) WebSocket
- Send: text message "PING" every 5 seconds
- Failure: connection drops
- Must reconnect and resubscribe if connection drops
```

### 2.1.4 Fee Rules

```
FEE_RULE_001: Crypto Market Fee Formula
- Applies to ALL crypto markets including BTC 5m sessions
- Formula: fee = C × p × feeRate × (p × (1 - p))^exponent
  - C = number of shares traded
  - p = price of shares
  - feeRate = 0.25 (crypto markets)
  - exponent = 2 (crypto markets)
- Fee is charged to TAKER only
- Maker pays NO fee (and earns rebates)

FEE_RULE_002: Effective Fee Rates (Crypto)
- At price $0.50 (maximum): 1.56%
- At price $0.40 or $0.60: ~1.44%
- At price $0.30 or $0.70: ~1.10%
- At price $0.20 or $0.80: ~0.64%
- At price $0.10 or $0.90: ~0.20%
- At price $0.05 or $0.95: ~0.06%
- At price $0.01 or $0.99: ~0.00%
- Symmetric around $0.50

FEE_RULE_003: Fee Collection Method
- BUY orders: fee collected in shares (you receive fewer shares)
- SELL orders: fee collected in USDC (you receive less USDC)

FEE_RULE_004: Fee Precision
- Rounded to 4 decimal places
- Minimum fee: 0.0001 USDC
- Anything smaller rounds to zero

FEE_RULE_005: Maker Rebate
- 20% of collected taker fees redistributed daily to makers
- Calculated per market (compete only with makers in same market)
- Paid in USDC directly to wallet
- Eligibility: place limit orders that get filled (your liquidity taken)

FEE_RULE_006: Bot P&L Calculation Must Include Fees
- Every simulated or real trade P&L must subtract fees
- Formula for net profit:
  profit = (sell_price - buy_price) × shares - buy_fee - sell_fee
- In demo mode, calculate fees using real formula, do not skip
```

### 2.1.5 Rate Limit Rules

```
RATE_LIMIT_RULE_001: Throttling Behavior
- Cloudflare enforced — sliding time windows
- Exceeded requests are THROTTLED (delayed/queued), not immediately rejected
- But excessive overuse triggers 429 Too Many Requests

RATE_LIMIT_RULE_002: Trading Limits
- POST /order: burst 3,500/10s, sustained 36,000/10min
- DELETE /order: burst 3,000/10s, sustained 30,000/10min
- POST /orders (batch): burst 1,000/10s, sustained 15,000/10min
- DELETE /cancel-all: burst 250/10s, sustained 6,000/10min

RATE_LIMIT_RULE_003: Market Data Limits
- /book: 1,500 req/10s
- /price: 1,500 req/10s
- /midpoint: 1,500 req/10s
- /prices-history: 1,000 req/10s

RATE_LIMIT_RULE_004: Gamma API Limits
- /events: 500 req/10s
- /markets: 300 req/10s
- /public-search: 350 req/10s

RATE_LIMIT_RULE_005: Balance Limits
- GET balance-allowance: 200 req/10s
- UPDATE balance-allowance: 50 req/10s

RATE_LIMIT_RULE_006: Bot Expected Usage
- Estimated ~70-75 requests per 5-minute session
- Well within all rate limits
- No special rate limit handling needed under normal operation
- Implement exponential backoff only as safety net for 429 responses
```

## 2.2 Bot Safety Rules

### 2.2.1 Position Safety

```
SAFETY_RULE_001: Forced Exit Before Session End
- Bot MUST close all positions 20 seconds before session end_time
- This is non-negotiable — overrides all AI decisions
- Implementation: separate high-priority timer/task
- If position cannot be closed (no liquidity), log critical error
- Use FOK market order at aggressive price for forced exit
- If FOK fails, immediately try FAK at even more aggressive price
- If all fails, log CRITICAL — manual intervention needed

SAFETY_RULE_002: No Positions After Session Close
- After session closes, tokens cannot be sold on order book
- Winning tokens can be redeemed for $1 but ONLY if the right outcome won
- If bot holds losing tokens after close: 100% loss on those tokens
- Verification: after forced exit, verify zero token balance
- In LIVE mode: check via client.get_balance_allowance(CONDITIONAL, token_id)

SAFETY_RULE_003: Maximum Position Size
- Never risk more than X% of total balance on a single trade
- Default: 10% of balance (configurable)
- AI can suggest lower but NEVER higher than this limit
- Even if AI says "use 50% of balance", cap at configured maximum

SAFETY_RULE_004: Maximum Loss Per Session
- If cumulative loss in current session exceeds X% of balance: stop trading
- Default: 5% of starting session balance (configurable)
- Sit out remainder of session, wait for next session
- Log reason for stopping

SAFETY_RULE_005: Maximum Loss Per Hour
- If cumulative loss over last hour exceeds X%: pause bot
- Default: 15% of starting balance (configurable)
- Require manual restart or cooldown period
- Prevents catastrophic loss spirals

SAFETY_RULE_006: Single Token Exposure
- Bot should only hold ONE direction at a time (Up OR Down, never both)
- Holding both is wasteful (they sum to ~$1 minus fees)
- Before buying opposite direction, sell current position first

SAFETY_RULE_007: AI Decision Override
- Risk manager can OVERRIDE any AI decision that violates safety rules
- AI says "buy with 50% balance" but max is 10% → cap at 10%
- AI says "hold past 20s deadline" → force exit anyway
- AI says "buy" but max session loss already hit → reject, hold cash
- Log every override with reason
```

### 2.2.2 Connection Safety

```
CONNECTION_RULE_001: WebSocket Reconnection
- All 3 WebSocket connections must auto-reconnect on drop
- Reconnection strategy: exponential backoff (1s, 2s, 4s, 8s, max 30s)
- After reconnect: resubscribe to all previous subscriptions
- If reconnection fails after 10 attempts: log error, continue with REST fallback

CONNECTION_RULE_002: Stale Data Detection
- If no price update received for 10+ seconds: mark data as stale
- Do NOT trade on stale data — AI should receive staleness flag
- If stale for 30+ seconds: close any open positions as safety measure

CONNECTION_RULE_003: REST API Fallback
- If WebSocket price stream fails, poll REST endpoints as fallback
- GET /price for token prices
- GET /book for order book
- Poll interval: every 2 seconds (well within rate limits)
- Resume WebSocket when connection recovers
```

### 2.2.3 Error Handling Rules

```
ERROR_RULE_001: Retry-able Errors
- 429 Too Many Requests → backoff and retry (1s, 2s, 4s, max 30s)
- 425 Too Early (matching engine restart) → backoff and retry
  - Expected: Tuesdays 7:00 AM ET, ~90 seconds duration
  - Max retries: 10, starting delay: 1s, doubling each time, max 30s
- 500 Internal Server Error → retry up to 3 times with backoff
- WebSocket disconnection → reconnect with backoff

ERROR_RULE_002: Adapt-able Errors (change strategy, don't retry same action)
- FOK_ORDER_NOT_FILLED_ERROR → reduce size or switch to FAK
- INVALID_ORDER_NOT_ENOUGH_BALANCE → reduce position size
- INVALID_POST_ONLY_ORDER → price too aggressive, adjust
- MARKET_NOT_READY → wait, check acceptingOrders flag
- ORDER_DELAYED → expected on some markets, wait for fill
- INVALID_ORDER_MIN_TICK_SIZE → refetch tick_size, recalculate price
- INVALID_ORDER_MIN_SIZE → increase order size above minimum

ERROR_RULE_003: Fatal Errors (stop trading, alert user)
- address banned → halt bot immediately
- address in closed only mode → halt bot
- 401 Unauthorized (persistent) → credentials invalid, halt
- Trading is currently disabled (503) → halt until resolved
- Cannot close position before session end → CRITICAL alert

ERROR_RULE_004: Error Logging
- Every error must be logged with:
  - Timestamp
  - Error code/message
  - Context (which operation, which session, which order)
  - Action taken (retried, adapted, halted)
```

## 2.3 Timing Constants

```
TIMING_CONST_001: Session Duration
- Standard BTC 5m session: 300 seconds (5 minutes)

TIMING_CONST_002: Force Exit Deadline
- 20 seconds before session end_time
- Effective trading window: 280 seconds (4 minutes 40 seconds)

TIMING_CONST_003: Strategy Loop Interval
- When no position: every 2-3 seconds
- When position open: every 1 second
- Configurable

TIMING_CONST_004: AI Call Timeout
- Maximum time to wait for AI response: 5 seconds
- If AI doesn't respond in 5s: use default action (HOLD/no trade)
- AI model: gpt-4.1-nano — fast inference expected

TIMING_CONST_005: WebSocket Heartbeat Intervals
- RTDS: every 5 seconds
- CLOB Market/User: every 10 seconds
- REST API heartbeat: every 5 seconds

TIMING_CONST_006: GTD Expiration Buffer
- Security threshold: 60 seconds
- Effective expiration = now + 60 + desired_lifetime
- For session-aligned orders: expiration = session_end - 20 + 60

TIMING_CONST_007: Matching Engine Restart
- Schedule: Tuesdays, 7:00 AM ET (14:00 Turkey time)
- Duration: ~90 seconds
- Bot should note this window and avoid trading during it

TIMING_CONST_008: Data Staleness Thresholds
- Warning: no price update for 10 seconds
- Critical: no price update for 30 seconds → close positions
```

## 2.4 API Endpoint Constants

```
ENDPOINT_CONST_001: Base URLs
- CLOB_API_HOST = "https://clob.polymarket.com"
- GAMMA_API_HOST = "https://gamma-api.polymarket.com"
- RTDS_WS_URL = "wss://ws-live-data.polymarket.com"
- MARKET_WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
- USER_WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/user"
- CHAIN_ID = 137 (Polygon Mainnet)

ENDPOINT_CONST_002: RTDS Subscription Topics
- Chainlink BTC: topic="crypto_prices_chainlink", filters='{"symbol":"btc/usd"}'
- Binance BTC: topic="crypto_prices", filters="btcusdt"

ENDPOINT_CONST_003: Market WS Subscription
- type: "market"
- assets_ids: [YES_TOKEN_ID, NO_TOKEN_ID]
- custom_feature_enabled: true (enables best_bid_ask, new_market, market_resolved)

ENDPOINT_CONST_004: User WS Subscription (LIVE mode only)
- type: "user"
- auth: {apiKey, secret, passphrase}
- markets: [CONDITION_ID]
```

## 2.5 Default Configuration Values

```
CONFIG_DEFAULT_001: Trading Defaults
- mode: "demo"
- starting_balance: 100.00 (USDC)
- max_position_pct: 0.10 (10% of balance per trade)
- max_session_loss_pct: 0.05 (5% of session starting balance)
- max_hourly_loss_pct: 0.15 (15% of starting balance)
- force_exit_seconds_before_end: 20
- preferred_order_type: "FOK"
- slippage_tolerance: 0.02 (2 cents max slippage)

CONFIG_DEFAULT_002: AI Defaults
- ai_model: "gpt-4.1-nano-2025-04-14"
- ai_base_url: (user configured)
- ai_api_key: (user configured)
- ai_timeout_seconds: 5
- ai_call_interval_seconds: 3 (when no position)
- ai_call_interval_active_seconds: 2 (when position open)

CONFIG_DEFAULT_003: Session Discovery Defaults
- discovery_method: "gamma_api"
- discovery_poll_interval: 10 (seconds)
- btc_5m_search_tags: ["crypto", "bitcoin", "btc"]
- btc_5m_series_slug: (to be determined from live data)

CONFIG_DEFAULT_004: Logging Defaults
- log_level: "INFO"
- log_trades: true
- log_ai_decisions: true
- log_price_stream: false (too verbose)
- session_log_dir: "./logs/sessions/"
```