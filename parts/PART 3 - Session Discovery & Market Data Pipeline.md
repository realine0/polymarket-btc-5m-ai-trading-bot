# PART 3: Session Discovery & Market Data Pipeline

This part covers how the bot finds active BTC 5-minute sessions, extracts all required metadata, and transitions between sessions. The AI agent coding this module should reference PART 2 for all constants and rules.

---

## 3.1 Session Discovery Overview

The bot needs to continuously know which BTC 5m session is currently active, what its parameters are, and when the next session starts. There are two discovery methods that work together:

**Primary method:** Gamma API polling — used at startup and as fallback.
**Secondary method:** WebSocket `new_market` events — used for real-time session transition detection.

The bot should use both: Gamma API for initial discovery and WebSocket events for seamless transitions between sessions.

---

## 3.2 Gamma API Discovery

### 3.2.1 Finding the BTC 5m Series

At startup, the bot must first identify the BTC 5-minute series. This is a one-time discovery that gives us the series slug and metadata needed to find individual sessions.

```
DISCOVERY_STEP_001: Find BTC 5m Series

Approach A — Search by keyword:
  GET https://gamma-api.polymarket.com/public-search
  Parameters:
    q: "Bitcoin 5-minute"
    events_status: "active"
    limit_per_type: 10
    recurrence: "5m"  (if supported, filter recurring 5m events)

Approach B — List events with tag filter:
  GET https://gamma-api.polymarket.com/events
  Parameters:
    tag: "crypto"
    active: true
    closed: false
    limit: 50

Approach C — Direct slug if known:
  GET https://gamma-api.polymarket.com/events?slug=btc-5-minute-up-down
  (Exact slug to be determined from live data)

For all approaches:
  - Parse response for events containing "Bitcoin" + "5" + "minute" in title
  - Or events where series.recurrence indicates 5m cadence
  - Store the series slug, series ID, and event structure for reuse
```

### 3.2.2 Finding the Active Session

Once the series is identified, find the currently active session (market) within it.

```
DISCOVERY_STEP_002: Find Active Session Market

Step 1 — Get event with markets:
  GET https://gamma-api.polymarket.com/events/{event_id}
  OR
  GET https://gamma-api.polymarket.com/events?slug={series_slug}&active=true

Step 2 — From the event response, iterate through markets[] array
  For each market in event.markets[]:
    Check: market.active == true
    Check: market.closed == false
    Check: market.acceptingOrders == true
    Check: market.enableOrderBook == true
    Check: end_date is in the future
    Check: market contains "Bitcoin" or "BTC" in question field

Step 3 — If multiple active markets found:
    Pick the one with the nearest end_date (current session)
    Store the next one as upcoming session for pre-loading

Step 4 — Extract session metadata (see 3.3)
```

### 3.2.3 Polling Strategy

```
DISCOVERY_STEP_003: Polling for Session Transitions

During active session:
  - No need to poll Gamma API (WebSocket handles transitions)
  - Only poll if WebSocket new_market event is missed

Between sessions (if gap exists):
  - Poll Gamma API every 10 seconds
  - Look for new active market with acceptingOrders == true

Fallback polling (if WebSocket is disconnected):
  - Poll every 5 seconds during last 30 seconds of current session
  - Goal: discover next session as soon as it's created
```

---

## 3.3 Session Metadata Extraction

When a session market is found (either via Gamma API or WebSocket), the following data must be extracted and stored.

### 3.3.1 From Gamma API Market Object

```
METADATA_FIELD_001: Core Identifiers
  condition_id = market.conditionId          # Unique market identifier
  question_id  = market.questionID           # Used for resolution
  market_slug  = market.slug                 # URL-friendly identifier

METADATA_FIELD_002: Token IDs
  # Gamma API stores token IDs as JSON string in clobTokenIds field
  clob_token_ids = JSON.parse(market.clobTokenIds)
  # Result: array of two token ID strings
  # Example: ["71321045679252...", "52114319501245..."]
  
  # Map to outcomes using market.outcomes field
  outcomes = JSON.parse(market.outcomes)
  # Example: ["Up", "Down"] or ["Yes", "No"]
  
  # Token mapping:
  # clob_token_ids[0] → outcomes[0] (typically "Up" or "Yes")
  # clob_token_ids[1] → outcomes[1] (typically "Down" or "No")
  
  up_token_id   = clob_token_ids[0]   # VERIFY by matching outcome name
  down_token_id = clob_token_ids[1]   # VERIFY by matching outcome name

  # ALTERNATIVE: Use CLOB API for verified mapping
  # clob_market = client.get_market(condition_id)
  # clob_market.tokens[] has {token_id, outcome, price, winner}
  # This is the AUTHORITATIVE source for token_id ↔ outcome mapping

METADATA_FIELD_003: Strike Price
  # Strike price can be found in several fields — check in this priority:
  
  Priority 1: market.groupItemThreshold
    # May contain the numeric strike value as string
    # Example: "67000" or "67234.50"
    # Parse as float
  
  Priority 2: market.line
    # Numeric field, may contain strike price
    # Example: 67000.0
  
  Priority 3: market.groupItemTitle
    # May contain formatted text like "Above $67,000" or "$67,234.50"
    # Parse with regex: extract dollar amount
  
  Priority 4: market.question
    # Full question text like "Will Bitcoin price be above $67,234.50 at..."
    # Parse with regex: r'\$[\d,]+\.?\d*'
    # Extract the dollar amount
  
  Priority 5: market.description
    # Resolution description may contain strike price
    # Parse with regex as fallback
  
  # Implementation: try each priority in order, use first successful parse
  # Store as float: strike_price = 67234.50
  
  # VALIDATION: strike_price must be > 0 and reasonable for BTC
  # (between $10,000 and $500,000 as sanity check)

METADATA_FIELD_004: Session Timing
  start_time = parse_iso(market.startDateIso or market.startDate)
  end_time   = parse_iso(market.endDateIso or market.endDate)
  
  # Alternative timing fields:
  # market.gameStartTime — may indicate session start
  # market.eventStartTime — event-level start time
  # market.acceptingOrdersTimestamp — when orders first accepted
  
  # Calculate:
  session_duration = end_time - start_time  # Should be ~300 seconds
  time_remaining   = end_time - now()
  force_exit_time  = end_time - 20 seconds
  
  # VALIDATION:
  # session_duration should be approximately 300 seconds (5 minutes)
  # If significantly different, log warning — may not be a 5m session

METADATA_FIELD_005: Trading Parameters
  tick_size        = market.orderPriceMinTickSize or market.minimum_tick_size
  min_order_size   = market.orderMinSize or market.minimum_order_size
  maker_base_fee   = market.makerBaseFee      # in basis points
  taker_base_fee   = market.takerBaseFee      # in basis points
  seconds_delay    = market.secondsDelay      # matching delay (may be 0)
  accepting_orders = market.acceptingOrders   # boolean
  neg_risk         = market.negRisk or false  # typically false for binary

METADATA_FIELD_006: Automation Flags
  automatically_resolved = market.automaticallyResolved  # should be true
  automatically_active   = market.automaticallyActive    # auto-activation
  clear_book_on_start    = market.clearBookOnStart       # clears orderbook at start
  manual_activation      = market.manualActivation       # requires manual start

METADATA_FIELD_007: Market Prices (from Gamma API, approximate)
  outcome_prices = JSON.parse(market.outcomePrices)
  # Example: ["0.45", "0.55"]
  # These are approximate — use CLOB API or WebSocket for live prices
  
  best_bid = market.bestBid    # approximate best bid
  best_ask = market.bestAsk    # approximate best ask
  spread   = market.spread     # approximate spread
  last_trade = market.lastTradePrice
```

### 3.3.2 From CLOB API (Authoritative Trading Data)

After obtaining the condition_id from Gamma API, fetch authoritative trading data from the CLOB API.

```
METADATA_STEP_001: Fetch CLOB Market Data

  clob_market = client.get_market(condition_id)
  
  # Extract authoritative token mapping:
  for token in clob_market.tokens:
      if token.outcome in ["Up", "Yes"]:
          up_token_id = token.token_id
          up_price    = token.price
      elif token.outcome in ["Down", "No"]:
          down_token_id = token.token_id
          down_price    = token.price

METADATA_STEP_002: Fetch Trading Parameters

  tick_size = client.get_tick_size(up_token_id)
  neg_risk  = client.get_neg_risk(up_token_id)
  fee_rate  = client.get_fee_rate_bps(up_token_id)

METADATA_STEP_003: Fetch Order Book (Initial Snapshot)

  up_book   = client.get_order_book(up_token_id)
  down_book = client.get_order_book(down_token_id)
  
  # Extract:
  up_best_bid   = up_book.bids[0].price if up_book.bids else None
  up_best_ask   = up_book.asks[0].price if up_book.asks else None
  down_best_bid = down_book.bids[0].price if down_book.bids else None
  down_best_ask = down_book.asks[0].price if down_book.asks else None

METADATA_STEP_004: Verify Market is Tradeable

  Checks:
  - clob_market.enable_order_book == true
  - clob_market.active == true
  - clob_market.closed == false
  - clob_market.accepting_orders == true
  - tick_size is valid ("0.1", "0.01", "0.001", or "0.0001")
  - Both token IDs are non-empty
  - Order book has at least some liquidity (bids and asks exist)
  
  If any check fails: skip this session, wait for next
```

---

## 3.4 Session Data Model

```python
SESSION_DATA_MODEL:

@dataclass
class SessionInfo:
    # Core identifiers
    condition_id: str
    question_id: str
    market_slug: str
    
    # Token mapping
    up_token_id: str
    down_token_id: str
    
    # Strike and timing
    strike_price: float
    start_time: datetime
    end_time: datetime
    force_exit_time: datetime  # end_time - 20 seconds
    
    # Trading parameters
    tick_size: str            # "0.01" etc
    min_order_size: float
    neg_risk: bool
    fee_rate_bps: int
    seconds_delay: int
    
    # Status flags
    accepting_orders: bool
    automatically_resolved: bool
    clear_book_on_start: bool
    
    # Computed
    session_duration_seconds: int
    
    @property
    def time_remaining(self) -> float:
        return (self.end_time - datetime.utcnow()).total_seconds()
    
    @property
    def is_force_exit_time(self) -> bool:
        return datetime.utcnow() >= self.force_exit_time
    
    @property
    def is_expired(self) -> bool:
        return datetime.utcnow() >= self.end_time
    
    @property
    def is_tradeable(self) -> bool:
        return (self.accepting_orders 
                and not self.is_expired 
                and not self.is_force_exit_time)
```

---

## 3.5 Session Lifecycle Management

### 3.5.1 State Machine

```
SESSION_LIFECYCLE_STATES:

  DISCOVERING → LOADING → ACTIVE → CLOSING → COMPLETED → DISCOVERING
       │                    │          │
       │                    │          └── Force exit triggered
       │                    └── Trading happens here
       └── Looking for next session

State: DISCOVERING
  - No active session known
  - Poll Gamma API every 10 seconds
  - Listen for new_market WebSocket events
  - When found: transition to LOADING

State: LOADING
  - Session found, loading metadata
  - Fetch CLOB market data, token IDs, tick size, order book
  - Subscribe to Market WS for session's token IDs
  - Subscribe to User WS for session's condition ID (LIVE mode)
  - When all data loaded: transition to ACTIVE

State: ACTIVE
  - Main trading phase
  - Strategy loop runs every 1-3 seconds
  - Data collector feeds live prices and order book
  - AI makes decisions, trade executor acts
  - Monitor time_remaining continuously
  - When time_remaining <= 20s: transition to CLOSING

State: CLOSING
  - Force exit all positions (SAFETY_RULE_001)
  - Cancel all open orders for this session
  - Verify zero token balance
  - When positions confirmed closed: transition to COMPLETED

State: COMPLETED
  - Generate session report
  - Update cumulative P&L
  - Unsubscribe from session's WS channels
  - Transition to DISCOVERING for next session
```

### 3.5.2 Session Transition Logic

```
SESSION_TRANSITION_001: Detecting Next Session

Method A — WebSocket new_market event:
  - Bot is subscribed to Market WS with custom_feature_enabled=true
  - When new_market event arrives:
    - Check if event is a BTC 5m session (parse question, check slug)
    - If yes: extract condition_id, token_ids, question from event payload
    - Immediately begin LOADING state for new session
  - This is the fastest detection method

Method B — Gamma API polling (fallback):
  - During COMPLETED state, poll Gamma API every 5-10 seconds
  - Look for new active market in the BTC 5m series
  - Filter: active=true, closed=false, acceptingOrders=true
  - When found: begin LOADING state

Method C — Predictive pre-loading:
  - BTC 5m sessions run continuously
  - Next session starts approximately when current session ends
  - During last 30 seconds of current session:
    - Start polling for next session
    - Pre-load metadata if found
  - Minimizes gap between sessions

SESSION_TRANSITION_002: Handling Gaps Between Sessions

  - Sometimes there's a brief gap between sessions (few seconds)
  - During gap: bot is in DISCOVERING state
  - No trading occurs during gap
  - Log gap duration for monitoring
  - Resume trading when next session is found and ACTIVE

SESSION_TRANSITION_003: WebSocket Subscription Updates

  When transitioning to new session:
  
  Step 1: Unsubscribe from old session tokens
    Send to Market WS:
    {
      "assets_ids": [old_up_token_id, old_down_token_id],
      "operation": "unsubscribe"
    }
  
  Step 2: Subscribe to new session tokens
    Send to Market WS:
    {
      "assets_ids": [new_up_token_id, new_down_token_id],
      "operation": "subscribe",
      "custom_feature_enabled": true
    }
  
  Step 3: (LIVE mode) Update User WS subscription
    Send to User WS:
    {
      "markets": [old_condition_id],
      "operation": "unsubscribe"
    }
    Then:
    {
      "markets": [new_condition_id],
      "operation": "subscribe"
    }
  
  Note: Dynamic subscribe/unsubscribe works without reconnecting
```

---

## 3.6 Market Resolution Detection

```
RESOLUTION_DETECTION_001: WebSocket market_resolved Event

  When Market WS sends market_resolved event:
  {
    "event_type": "market_resolved",
    "market": "0x...",
    "winning_asset_id": "TOKEN_ID_OF_WINNER",
    "winning_outcome": "Yes" or "No" (or "Up" / "Down")
  }
  
  Bot should:
  1. Verify this is for the current/recent session (match condition_id)
  2. Log the resolution result
  3. If bot still holds tokens (should never happen due to forced exit):
     - If holding winning tokens: can redeem for $1 each
     - If holding losing tokens: total loss, log CRITICAL error
  4. Update session report with resolution result
  5. Calculate theoretical P&L (would the position have won if held?)

RESOLUTION_DETECTION_002: Polling Fallback

  If WebSocket event missed:
  - After session end_time passes, poll CLOB API:
    market = client.get_market(condition_id)
    Check: market.closed == true
    Check: market.tokens[].winner for winning token
  - Poll every 5 seconds until resolution confirmed
```

---

## 3.7 Strike Price Parsing

The strike price is critical for the bot's strategy. Since its exact field location may vary, implement a robust multi-source parser.

```
STRIKE_PARSER_001: Implementation

def parse_strike_price(market: dict) -> Optional[float]:
    """
    Attempts to extract BTC strike price from market data.
    Tries multiple sources in priority order.
    Returns float strike price or None if unparseable.
    """
    
    # Priority 1: groupItemThreshold (most likely numeric)
    threshold = market.get("groupItemThreshold")
    if threshold:
        try:
            value = float(str(threshold).replace(",", ""))
            if 10000 < value < 500000:  # sanity check for BTC range
                return value
        except (ValueError, TypeError):
            pass
    
    # Priority 2: line field (numeric)
    line = market.get("line")
    if line is not None:
        try:
            value = float(line)
            if 10000 < value < 500000:
                return value
        except (ValueError, TypeError):
            pass
    
    # Priority 3: groupItemTitle (text like "Above $67,000")
    title = market.get("groupItemTitle") or ""
    match = re.search(r'\$?([\d,]+\.?\d*)', title)
    if match:
        try:
            value = float(match.group(1).replace(",", ""))
            if 10000 < value < 500000:
                return value
        except ValueError:
            pass
    
    # Priority 4: question field (full question text)
    question = market.get("question") or ""
    match = re.search(r'\$?([\d,]+\.?\d*)', question)
    if match:
        try:
            value = float(match.group(1).replace(",", ""))
            if 10000 < value < 500000:
                return value
        except ValueError:
            pass
    
    # Priority 5: description field
    description = market.get("description") or ""
    match = re.search(r'\$?([\d,]+\.?\d*)', description)
    if match:
        try:
            value = float(match.group(1).replace(",", ""))
            if 10000 < value < 500000:
                return value
        except ValueError:
            pass
    
    return None  # Could not parse — log error, skip session

STRIKE_PARSER_002: Validation Rules
  - Strike price must be positive
  - Strike price must be in reasonable BTC range ($10,000 - $500,000)
  - Strike price should be close to current BTC price
    (within 5% — if BTC is $67,000, strike should be $63,650 - $70,350)
  - If validation fails: log warning, still use the value but flag it
  - If parsing fails entirely: skip this session, log error
```

---

## 3.8 Error Handling for Discovery

```
DISCOVERY_ERROR_001: Gamma API Unavailable
  - Retry with exponential backoff (1s, 2s, 4s, max 30s)
  - After 5 failed attempts: log error, rely on WebSocket new_market events
  - After 10 failed attempts: log CRITICAL, bot enters standby mode

DISCOVERY_ERROR_002: No Active Session Found
  - Normal during session transitions (brief gaps)
  - Log INFO: "No active BTC 5m session found, waiting..."
  - Continue polling every 5-10 seconds
  - If no session found for 5+ minutes: log WARNING
  - If no session found for 30+ minutes: log ERROR, possible platform issue

DISCOVERY_ERROR_003: Session Metadata Incomplete
  - If condition_id missing: cannot trade, skip
  - If token_ids missing: cannot trade, skip
  - If strike_price unparseable: cannot trade, skip
  - If timing data missing: cannot trade, skip
  - If tick_size unavailable: try fetching from CLOB API directly
  - If only non-critical data missing (e.g., maker_base_fee): 
    use defaults, log warning, proceed

DISCOVERY_ERROR_004: Market Not Accepting Orders
  - acceptingOrders == false
  - This can happen briefly when session is being set up
  - Poll every 2 seconds until acceptingOrders becomes true
  - If still false after 60 seconds: skip session, wait for next

DISCOVERY_ERROR_005: CLOB Market Not Found
  - CLOB API returns 404 for condition_id from Gamma API
  - Market may not be deployed to CLOB yet
  - Retry every 5 seconds up to 10 times
  - If still not found: skip session
```

---

## 3.9 Implementation Checklist

```
IMPLEMENTATION_CHECKLIST_PART_3:

□ Gamma API client with search, events listing, and event detail fetching
□ Strike price parser with 5-priority fallback chain
□ Session metadata extractor (Gamma → CLOB → merged SessionInfo)
□ CLOB market data fetcher (token mapping, tick size, neg risk, fee rate)
□ Session lifecycle state machine (DISCOVERING → LOADING → ACTIVE → CLOSING → COMPLETED)
□ WebSocket new_market event handler for real-time session detection
□ WebSocket market_resolved event handler for resolution tracking
□ Dynamic WebSocket subscribe/unsubscribe for session transitions
□ Gamma API polling fallback for session discovery
□ Predictive pre-loading during last 30 seconds of current session
□ Error handling for all discovery failure modes
□ Logging for all state transitions and errors
□ SessionInfo dataclass with computed properties (time_remaining, is_force_exit_time, etc.)
```