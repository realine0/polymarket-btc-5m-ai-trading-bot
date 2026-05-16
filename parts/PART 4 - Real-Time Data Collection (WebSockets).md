# PART 4: Real-Time Data Collection (WebSockets)

This part covers all three WebSocket connections the bot maintains, the data they provide, how to process incoming messages, and how to aggregate everything into a unified snapshot for the AI strategy engine. The AI agent coding this module should reference PART 2 for heartbeat rules and constants.

---

## 4.1 WebSocket Architecture Overview

The bot maintains three independent WebSocket connections running as concurrent async tasks. Each has its own heartbeat, reconnection logic, and message processing pipeline.

```
WS CONNECTION MAP:

┌─────────────────────────────────────────────────────────────────┐
│                                                                 │
│  WS-1: RTDS Price Stream                                       │
│  Endpoint: wss://ws-live-data.polymarket.com                   │
│  Auth: None                                                     │
│  Heartbeat: PING every 5 seconds                               │
│  Provides: BTC price from Chainlink + Binance                  │
│  Used in: Both DEMO and LIVE modes                             │
│                                                                 │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  WS-2: Market Channel                                          │
│  Endpoint: wss://ws-subscriptions-clob.polymarket.com/ws/market│
│  Auth: None                                                     │
│  Heartbeat: PING every 10 seconds                              │
│  Provides: Order book updates, new markets, resolutions        │
│  Used in: Both DEMO and LIVE modes                             │
│                                                                 │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  WS-3: User Channel                                            │
│  Endpoint: wss://ws-subscriptions-clob.polymarket.com/ws/user  │
│  Auth: L2 credentials (apiKey, secret, passphrase)             │
│  Heartbeat: PING every 10 seconds                              │
│  Provides: Order placement/cancel/fill confirmations           │
│  Used in: LIVE mode only                                       │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘

All three feed into:

┌─────────────────────────────────────────────────────────────────┐
│                                                                 │
│  MarketDataSnapshot (unified state object)                     │
│  Updated on every incoming message                             │
│  Read by Strategy Loop every 1-3 seconds                       │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

---

## 4.2 WS-1: RTDS Price Stream

### 4.2.1 Connection Setup

```
RTDS_SETUP_001: Connect and Subscribe

Step 1 — Connect:
  ws = await websockets.connect("wss://ws-live-data.polymarket.com")

Step 2 — Subscribe to Chainlink BTC/USD:
  await ws.send(json.dumps({
    "action": "subscribe",
    "subscriptions": [
      {
        "topic": "crypto_prices_chainlink",
        "type": "*",
        "filters": "{\"symbol\":\"btc/usd\"}"
      }
    ]
  }))

Step 3 — Subscribe to Binance BTCUSDT:
  await ws.send(json.dumps({
    "action": "subscribe",
    "subscriptions": [
      {
        "topic": "crypto_prices",
        "type": "update",
        "filters": "btcusdt"
      }
    ]
  }))

Note: Both subscriptions can be sent in a single message
by including both objects in the subscriptions array.
```

### 4.2.2 Message Processing

```
RTDS_MESSAGE_001: Chainlink Price Update

Incoming message format:
{
  "topic": "crypto_prices_chainlink",
  "type": "update",
  "timestamp": 1753314088421,
  "payload": {
    "symbol": "btc/usd",
    "timestamp": 1753314088395,
    "value": 67234.50
  }
}

Processing:
  1. Verify topic == "crypto_prices_chainlink"
  2. Verify payload.symbol == "btc/usd"
  3. Extract price = payload.value (float)
  4. Extract source_timestamp = payload.timestamp (Unix ms)
  5. Update shared state:
     snapshot.chainlink_price = price
     snapshot.chainlink_timestamp = source_timestamp
     snapshot.chainlink_last_update = now()
  6. Add to price history buffer for momentum calculation

RTDS_MESSAGE_002: Binance Price Update

Incoming message format:
{
  "topic": "crypto_prices",
  "type": "update",
  "timestamp": 1753314064237,
  "payload": {
    "symbol": "btcusdt",
    "timestamp": 1753314064213,
    "value": 67235.10
  }
}

Processing:
  1. Verify topic == "crypto_prices"
  2. Verify payload.symbol == "btcusdt"
  3. Extract price = payload.value (float)
  4. Extract source_timestamp = payload.timestamp (Unix ms)
  5. Update shared state:
     snapshot.binance_price = price
     snapshot.binance_timestamp = source_timestamp
     snapshot.binance_last_update = now()
  6. Add to price history buffer for momentum calculation

RTDS_MESSAGE_003: Why Two Sources Matter

  Chainlink = resolution oracle (ground truth for settlement)
  Binance = leading indicator (updates faster, often leads Chainlink)
  
  Strategy uses the delta between them:
  - If Binance moves up but Chainlink hasn't yet → early signal
  - Bot can act before Polymarket session tokens reprice
  - This temporal edge is the core alpha source
  
  Both prices are fed to the AI for decision-making
```

### 4.2.3 RTDS Heartbeat

```
RTDS_HEARTBEAT_001: Implementation

async def rtds_heartbeat_loop(ws):
    while True:
        try:
            await ws.send("PING")
            await asyncio.sleep(5)
        except websockets.ConnectionClosed:
            break  # Reconnection handler takes over

Interval: every 5 seconds
No response expected (fire-and-forget PING)
If send fails: connection is dead, trigger reconnection
```

---

## 4.3 WS-2: Market Channel

### 4.3.1 Connection Setup

```
MARKET_WS_SETUP_001: Connect and Subscribe

Step 1 — Connect:
  ws = await websockets.connect(
    "wss://ws-subscriptions-clob.polymarket.com/ws/market"
  )

Step 2 — Initial subscription (when session is known):
  await ws.send(json.dumps({
    "assets_ids": [up_token_id, down_token_id],
    "type": "market",
    "custom_feature_enabled": true
  }))

Note: custom_feature_enabled MUST be true to receive:
  - best_bid_ask events
  - new_market events (for session transition detection)
  - market_resolved events (for resolution tracking)

Step 3 — If session not yet known at connect time:
  Send subscription with empty assets_ids or a known token_id
  Update subscription dynamically when session is discovered
```

### 4.3.2 Dynamic Subscription Management

```
MARKET_WS_SUBSCRIBE_001: Subscribe to New Session

When new session is discovered (new token_ids):
  await ws.send(json.dumps({
    "assets_ids": [new_up_token_id, new_down_token_id],
    "operation": "subscribe",
    "custom_feature_enabled": true
  }))

MARKET_WS_UNSUBSCRIBE_001: Unsubscribe from Old Session

When old session completes:
  await ws.send(json.dumps({
    "assets_ids": [old_up_token_id, old_down_token_id],
    "operation": "unsubscribe"
  }))

Order: subscribe to new FIRST, then unsubscribe from old
This ensures no gap in data coverage during transition
```

### 4.3.3 Message Processing — All Event Types

```
MARKET_MSG_001: book (Full Order Book Snapshot)

Received: on initial subscription and after trades
{
  "event_type": "book",
  "asset_id": "TOKEN_ID",
  "market": "CONDITION_ID",
  "bids": [
    {"price": "0.48", "size": "30"},
    {"price": "0.47", "size": "50"},
    ...
  ],
  "asks": [
    {"price": "0.52", "size": "25"},
    {"price": "0.53", "size": "60"},
    ...
  ],
  "timestamp": "123456789000",
  "hash": "0x..."
}

Processing:
  1. Identify which token this is for (match asset_id to up/down)
  2. Replace entire local order book for that token
  3. Parse all bid/ask levels: price as float, size as float
  4. Sort bids descending by price, asks ascending by price
  5. Update snapshot:
     If asset_id == up_token_id:
       snapshot.up_bids = parsed_bids
       snapshot.up_asks = parsed_asks
       snapshot.up_best_bid = bids[0].price if bids else None
       snapshot.up_best_ask = asks[0].price if asks else None
     Same for down_token_id
  6. Calculate spread:
     snapshot.up_spread = up_best_ask - up_best_bid
  7. Store hash for order book state tracking


MARKET_MSG_002: price_change (Order Book Level Update)

Received: when new order placed or order cancelled
{
  "event_type": "price_change",
  "market": "CONDITION_ID",
  "price_changes": [
    {
      "asset_id": "TOKEN_ID",
      "price": "0.50",
      "size": "200",
      "side": "BUY",
      "hash": "...",
      "best_bid": "0.50",
      "best_ask": "1"
    }
  ],
  "timestamp": "1757908892351"
}

Processing:
  For each price_change in price_changes:
    1. Identify token (match asset_id)
    2. If size == "0": remove this price level from local book
    3. If size > "0": update/add this price level in local book
    4. Update best_bid and best_ask from the event data
       (these are authoritative — use them directly)
    5. Update snapshot with new best_bid, best_ask, spread
    6. Store hash for state tracking


MARKET_MSG_003: best_bid_ask (Top-of-Book Update)

Received: when best prices change (requires custom_feature_enabled)
{
  "event_type": "best_bid_ask",
  "market": "CONDITION_ID",
  "asset_id": "TOKEN_ID",
  "best_bid": "0.73",
  "best_ask": "0.77",
  "spread": "0.04",
  "timestamp": "1766789469958"
}

Processing:
  1. Identify token
  2. Update snapshot directly:
     snapshot.{up|down}_best_bid = float(best_bid)
     snapshot.{up|down}_best_ask = float(best_ask)
     snapshot.{up|down}_spread = float(spread)
  3. This is the FASTEST way to get price updates
  4. Used as primary price source for trading decisions


MARKET_MSG_004: last_trade_price (Trade Execution)

Received: when a trade is matched
{
  "event_type": "last_trade_price",
  "asset_id": "TOKEN_ID",
  "market": "CONDITION_ID",
  "price": "0.456",
  "side": "BUY",
  "size": "219.217767",
  "fee_rate_bps": "0",
  "timestamp": "1750428146322"
}

Processing:
  1. Identify token
  2. Update snapshot:
     snapshot.{up|down}_last_trade_price = float(price)
     snapshot.{up|down}_last_trade_side = side
     snapshot.{up|down}_last_trade_size = float(size)
     snapshot.{up|down}_last_trade_time = timestamp
  3. Useful for: detecting market activity, volume tracking


MARKET_MSG_005: tick_size_change (Tick Size Update)

Received: when price reaches extremes (>0.96 or <0.04)
{
  "event_type": "tick_size_change",
  "asset_id": "TOKEN_ID",
  "market": "CONDITION_ID",
  "old_tick_size": "0.01",
  "new_tick_size": "0.001",
  "timestamp": "100000000"
}

Processing:
  1. IMMEDIATELY update cached tick_size for this market
  2. snapshot.tick_size = new_tick_size
  3. Any pending orders with old tick size should be cancelled and
     re-created with new tick size
  4. Log: "Tick size changed from {old} to {new}"
  5. CRITICAL: failing to update means next order will be rejected


MARKET_MSG_006: new_market (New Session Created)

Received: when a new market is deployed (requires custom_feature_enabled)
{
  "event_type": "new_market",
  "id": "1031769",
  "question": "Will Bitcoin price be above $67,234.50 at...",
  "market": "0x311d...",
  "slug": "btc-above-67234-session-...",
  "description": "This market will resolve...",
  "assets_ids": ["TOKEN_ID_YES", "TOKEN_ID_NO"],
  "outcomes": ["Yes", "No"],
  "event_message": {
    "id": "125819",
    "ticker": "btc-5min-up-down",
    "slug": "btc-5min-up-down",
    "title": "Will Bitcoin price be above ___ ?"
  },
  "timestamp": "1766790415550"
}

Processing:
  1. Check if this is a BTC 5m session:
     - Check question contains "Bitcoin" or "BTC"
     - Check slug or ticker matches known BTC 5m patterns
     - Check event_message.slug matches series slug
  2. If BTC 5m session detected:
     a. Extract condition_id = market field
     b. Extract token_ids = assets_ids array
     c. Extract question text for strike price parsing
     d. Signal Session Manager: NEW_SESSION_AVAILABLE
     e. Session Manager begins LOADING state
  3. If not a BTC 5m session: ignore


MARKET_MSG_007: market_resolved (Session Resolved)

Received: when market is resolved (requires custom_feature_enabled)
{
  "event_type": "market_resolved",
  "id": "1031769",
  "question": "Will Bitcoin price be above $67,234.50 at...",
  "market": "0x311d...",
  "assets_ids": ["TOKEN_ID_YES", "TOKEN_ID_NO"],
  "outcomes": ["Yes", "No"],
  "winning_asset_id": "TOKEN_ID_YES",
  "winning_outcome": "Yes",
  "timestamp": "1766790415550"
}

Processing:
  1. Check if this is for current/recent session (match condition_id)
  2. Record resolution result:
     snapshot.resolution_winner = winning_outcome
     snapshot.resolution_winning_token = winning_asset_id
  3. Signal Session Manager: SESSION_RESOLVED
  4. Signal Reporter: record actual outcome for P&L analysis
  5. If bot somehow still holds tokens: trigger emergency handling
```

### 4.3.4 Market Channel Heartbeat

```
MARKET_WS_HEARTBEAT_001: Implementation

async def market_ws_heartbeat_loop(ws):
    while True:
        try:
            await ws.send("PING")
            response = await asyncio.wait_for(ws.recv(), timeout=5)
            # Expect "PONG" response
            await asyncio.sleep(10)
        except (websockets.ConnectionClosed, asyncio.TimeoutError):
            break  # Reconnection handler takes over

Interval: every 10 seconds
Expected response: "PONG"

Note: Interleave heartbeat with message processing
The recv() in heartbeat may consume a data message instead of PONG
Implementation must handle this — route data messages to processor
and wait for PONG separately, or use separate recv loop
```

---

## 4.4 WS-3: User Channel (LIVE Mode Only)

### 4.4.1 Connection Setup

```
USER_WS_SETUP_001: Connect and Subscribe

Step 1 — Connect:
  ws = await websockets.connect(
    "wss://ws-subscriptions-clob.polymarket.com/ws/user"
  )

Step 2 — Subscribe with auth:
  await ws.send(json.dumps({
    "auth": {
      "apiKey": API_KEY,
      "secret": API_SECRET,
      "passphrase": API_PASSPHRASE
    },
    "markets": [condition_id],
    "type": "user"
  }))

IMPORTANT:
  - User channel subscribes by CONDITION_ID, not token_id
  - One condition_id covers both Up and Down tokens
  - Auth credentials are sent in the subscription message itself
  - NEVER use User Channel in DEMO mode (unnecessary, wastes connection)
```

### 4.4.2 Message Processing

```
USER_MSG_001: trade (Trade Lifecycle Update)

Received: when order is matched, mined, confirmed, or failed
{
  "type": "TRADE",
  "event_type": "trade",
  "id": "trade-uuid",
  "taker_order_id": "0x...",
  "market": "CONDITION_ID",
  "asset_id": "TOKEN_ID",
  "side": "BUY",
  "size": "10",
  "price": "0.57",
  "status": "MATCHED",
  "outcome": "YES",
  "matchtime": "1672290701",
  "timestamp": "1672290701",
  "maker_orders": [
    {
      "order_id": "0x...",
      "matched_amount": "10",
      "price": "0.57",
      "asset_id": "TOKEN_ID",
      "outcome": "YES",
      "side": "BUY"
    }
  ]
}

Processing by status:
  
  MATCHED:
    1. Order has been matched by operator
    2. Update position tracking:
       - Record fill price, size, side
       - Update average entry price
       - Update total position size
    3. Trade is NOT yet onchain — wait for CONFIRMED
    4. Log: "Order matched: {side} {size} @ {price}"
  
  MINED:
    1. Transaction is in a block but not final
    2. Update trade status in local tracking
    3. Log: "Trade mined: {trade_id}"
  
  CONFIRMED:
    1. Trade is finalized and successful
    2. Mark trade as COMPLETE in local tracking
    3. Update definitive position and P&L
    4. Log: "Trade confirmed: {trade_id}"
  
  RETRYING:
    1. Transaction failed (revert or reorg), being retried
    2. Log WARNING: "Trade retrying: {trade_id}"
    3. Do NOT update position yet — wait for final status
    4. If position was assumed filled, prepare for possible reversal
  
  FAILED:
    1. Trade permanently failed
    2. Log ERROR: "Trade FAILED: {trade_id}"
    3. Reverse any position assumptions from MATCHED status
    4. Recalculate available balance
    5. Alert: trade that appeared matched has actually failed

Status flow:
  Normal: MATCHED → MINED → CONFIRMED
  Problem: MATCHED → RETRYING → MINED → CONFIRMED
  Fatal:   MATCHED → RETRYING → FAILED


USER_MSG_002: order (Order Lifecycle Update)

Received: when order is placed, updated, or cancelled
{
  "type": "PLACEMENT",
  "event_type": "order",
  "id": "0x...",
  "market": "CONDITION_ID",
  "asset_id": "TOKEN_ID",
  "side": "SELL",
  "price": "0.57",
  "original_size": "10",
  "size_matched": "0",
  "outcome": "YES",
  "timestamp": "1672290687"
}

Processing by type:

  PLACEMENT:
    1. Confirm order was accepted and is on the book
    2. Update local order tracking:
       - Store order_id, price, size, side
       - Mark as LIVE
    3. Log: "Order placed: {side} {original_size} @ {price}"
  
  UPDATE:
    1. Order partially filled
    2. Update size_matched in local tracking
    3. Calculate remaining unfilled amount
    4. Update position based on filled portion
    5. Log: "Order updated: {size_matched}/{original_size} filled"
  
  CANCELLATION:
    1. Order was cancelled (by bot or by system)
    2. Remove from local active orders
    3. Release reserved balance
    4. Log: "Order cancelled: {order_id}"
    5. If NOT cancelled by bot: investigate why
       (possible reasons: heartbeat timeout, market resolved,
        system cancellation, balance insufficient)
```

### 4.4.3 User Channel Heartbeat

```
USER_WS_HEARTBEAT_001: Same as Market Channel

Interval: every 10 seconds
Send: "PING"
Expect: "PONG"
Same implementation pattern as Market Channel heartbeat
```

---

## 4.5 Unified Market Data Snapshot

All WebSocket messages update a single shared state object that the Strategy Loop reads.

```
SNAPSHOT_DATA_MODEL:

@dataclass
class MarketDataSnapshot:
    # === BTC Price Data ===
    chainlink_price: Optional[float] = None
    chainlink_timestamp: Optional[int] = None     # Unix ms
    chainlink_last_update: Optional[datetime] = None
    
    binance_price: Optional[float] = None
    binance_timestamp: Optional[int] = None       # Unix ms
    binance_last_update: Optional[datetime] = None
    
    # === Price History (for momentum calculation) ===
    chainlink_price_history: deque  # maxlen=120 (last 2 min at ~1/sec)
    binance_price_history: deque    # maxlen=120
    # Each entry: (timestamp_ms, price)
    
    # === Up Token Order Book ===
    up_best_bid: Optional[float] = None
    up_best_ask: Optional[float] = None
    up_spread: Optional[float] = None
    up_bids: List[OrderLevel] = field(default_factory=list)  # full depth
    up_asks: List[OrderLevel] = field(default_factory=list)  # full depth
    up_last_trade_price: Optional[float] = None
    up_last_trade_side: Optional[str] = None
    up_last_trade_size: Optional[float] = None
    up_last_trade_time: Optional[int] = None
    
    # === Down Token Order Book ===
    down_best_bid: Optional[float] = None
    down_best_ask: Optional[float] = None
    down_spread: Optional[float] = None
    down_bids: List[OrderLevel] = field(default_factory=list)
    down_asks: List[OrderLevel] = field(default_factory=list)
    down_last_trade_price: Optional[float] = None
    down_last_trade_side: Optional[str] = None
    down_last_trade_size: Optional[float] = None
    down_last_trade_time: Optional[int] = None
    
    # === Session Info (from Session Manager) ===
    strike_price: Optional[float] = None
    session_end_time: Optional[datetime] = None
    time_remaining_seconds: Optional[float] = None
    tick_size: Optional[str] = None
    
    # === Resolution ===
    resolution_winner: Optional[str] = None
    resolution_winning_token: Optional[str] = None
    
    # === Data Quality ===
    last_any_update: Optional[datetime] = None
    
    # === Computed Properties ===
    
    @property
    def btc_price(self) -> Optional[float]:
        """Primary BTC price — Chainlink (resolution source)"""
        return self.chainlink_price
    
    @property
    def btc_price_leading(self) -> Optional[float]:
        """Leading BTC price — Binance (faster updates)"""
        return self.binance_price
    
    @property
    def price_delta_from_strike(self) -> Optional[float]:
        """How far BTC is from strike. Positive = above, negative = below"""
        if self.chainlink_price and self.strike_price:
            return self.chainlink_price - self.strike_price
        return None
    
    @property
    def binance_chainlink_delta(self) -> Optional[float]:
        """Difference between Binance and Chainlink prices.
        Positive = Binance leading up, Negative = Binance leading down"""
        if self.binance_price and self.chainlink_price:
            return self.binance_price - self.chainlink_price
        return None
    
    @property
    def is_data_stale(self) -> bool:
        """True if no price update in last 10 seconds"""
        if self.chainlink_last_update is None:
            return True
        return (datetime.utcnow() - self.chainlink_last_update).total_seconds() > 10
    
    @property
    def is_data_critical_stale(self) -> bool:
        """True if no price update in last 30 seconds"""
        if self.chainlink_last_update is None:
            return True
        return (datetime.utcnow() - self.chainlink_last_update).total_seconds() > 30
    
    @property
    def price_momentum_30s(self) -> Optional[float]:
        """Price change over last 30 seconds (using Chainlink).
        Returns dollars per second rate of change."""
        history = self.chainlink_price_history
        if len(history) < 2:
            return None
        now_ms = int(datetime.utcnow().timestamp() * 1000)
        cutoff_ms = now_ms - 30000
        recent = [(t, p) for t, p in history if t >= cutoff_ms]
        if len(recent) < 2:
            return None
        oldest_price = recent[0][1]
        newest_price = recent[-1][1]
        time_span_s = (recent[-1][0] - recent[0][0]) / 1000
        if time_span_s == 0:
            return None
        return (newest_price - oldest_price) / time_span_s
    
    @property
    def price_momentum_10s(self) -> Optional[float]:
        """Price change over last 10 seconds. Faster signal."""
        history = self.chainlink_price_history
        if len(history) < 2:
            return None
        now_ms = int(datetime.utcnow().timestamp() * 1000)
        cutoff_ms = now_ms - 10000
        recent = [(t, p) for t, p in history if t >= cutoff_ms]
        if len(recent) < 2:
            return None
        oldest_price = recent[0][1]
        newest_price = recent[-1][1]
        time_span_s = (recent[-1][0] - recent[0][0]) / 1000
        if time_span_s == 0:
            return None
        return (newest_price - oldest_price) / time_span_s
    
    @property
    def up_token_midpoint(self) -> Optional[float]:
        if self.up_best_bid and self.up_best_ask:
            return (self.up_best_bid + self.up_best_ask) / 2
        return None
    
    @property
    def down_token_midpoint(self) -> Optional[float]:
        if self.down_best_bid and self.down_best_ask:
            return (self.down_best_bid + self.down_best_ask) / 2
        return None
    
    @property
    def up_book_depth_bid(self) -> float:
        """Total bid liquidity for Up token (sum of all bid sizes)"""
        return sum(level.size for level in self.up_bids)
    
    @property
    def up_book_depth_ask(self) -> float:
        """Total ask liquidity for Up token"""
        return sum(level.size for level in self.up_asks)
    
    @property
    def down_book_depth_bid(self) -> float:
        return sum(level.size for level in self.down_bids)
    
    @property
    def down_book_depth_ask(self) -> float:
        return sum(level.size for level in self.down_asks)


@dataclass
class OrderLevel:
    price: float
    size: float
```

---

## 4.6 Thread Safety and Concurrency

```
CONCURRENCY_001: Snapshot Access Pattern

  The MarketDataSnapshot is written by 3 WebSocket tasks
  and read by the Strategy Loop task.
  
  Option A — asyncio.Lock:
    snapshot_lock = asyncio.Lock()
    
    # Writer (any WS handler):
    async with snapshot_lock:
        snapshot.chainlink_price = new_price
    
    # Reader (strategy loop):
    async with snapshot_lock:
        current_snapshot = copy.deepcopy(snapshot)
    # Work with the copy outside the lock
  
  Option B — Atomic snapshot replacement:
    # Writers update a mutable snapshot object
    # Reader takes a frozen copy at start of each strategy loop iteration
    # Since Python GIL + asyncio = single thread, simple copy is safe
    
    # In strategy loop:
    current = snapshot.copy()  # shallow copy is fine for this
    # Use current for all decisions in this iteration
  
  Recommended: Option B (simpler, no lock contention)
  Since all tasks run in a single asyncio event loop (single thread),
  there are no true race conditions. A shallow copy at read time
  is sufficient.

CONCURRENCY_002: Message Ordering

  WebSocket messages arrive in order per connection.
  Cross-connection ordering is NOT guaranteed.
  
  Example: Binance price update may arrive before Chainlink update
  for the same BTC price movement.
  
  This is actually desirable — Binance leading Chainlink is the
  signal the bot exploits.
  
  Implementation: timestamp each update source independently.
  Do not assume synchronized timing across sources.
```

---

## 4.7 WebSocket Reconnection Logic

```
RECONNECT_001: Generic Reconnection Handler

async def ws_connection_manager(
    url: str,
    subscribe_fn: Callable,
    message_handler: Callable,
    heartbeat_fn: Callable,
    name: str
):
    """
    Manages a single WebSocket connection with auto-reconnect.
    """
    retry_delay = 1  # seconds
    max_retry_delay = 30
    consecutive_failures = 0
    max_consecutive_failures = 20
    
    while True:
        try:
            async with websockets.connect(url) as ws:
                # Reset retry state on successful connect
                retry_delay = 1
                consecutive_failures = 0
                log.info(f"[{name}] Connected to {url}")
                
                # Send subscriptions
                await subscribe_fn(ws)
                log.info(f"[{name}] Subscribed")
                
                # Run heartbeat and message handler concurrently
                heartbeat_task = asyncio.create_task(heartbeat_fn(ws))
                
                try:
                    async for message in ws:
                        if message == "PONG":
                            continue  # Heartbeat response, skip
                        await message_handler(message)
                except websockets.ConnectionClosed as e:
                    log.warning(f"[{name}] Connection closed: {e}")
                finally:
                    heartbeat_task.cancel()
        
        except Exception as e:
            consecutive_failures += 1
            log.error(f"[{name}] Connection error ({consecutive_failures}): {e}")
            
            if consecutive_failures >= max_consecutive_failures:
                log.critical(f"[{name}] Max reconnection attempts reached")
                break  # Give up — main loop should handle this
            
            log.info(f"[{name}] Reconnecting in {retry_delay}s...")
            await asyncio.sleep(retry_delay)
            retry_delay = min(retry_delay * 2, max_retry_delay)

RECONNECT_002: Post-Reconnection Resubscription

  After reconnection, ALL subscriptions must be re-sent.
  The WebSocket server does not remember previous subscriptions.
  
  For Market WS:
    - Re-subscribe to current session's token_ids
    - Re-enable custom_feature_enabled
  
  For User WS:
    - Re-send auth credentials
    - Re-subscribe to current session's condition_id
  
  For RTDS:
    - Re-subscribe to crypto_prices_chainlink and crypto_prices topics
  
  Implementation: subscribe_fn() is called on every connect/reconnect
  It must use the CURRENT session's IDs (not stale ones from startup)

RECONNECT_003: Connection Health Monitoring

  Track per connection:
  - last_message_received_at: datetime
  - connection_uptime: timedelta
  - reconnection_count: int
  - total_messages_received: int
  
  Alert if:
  - reconnection_count > 5 in 10 minutes → log WARNING
  - No messages received for 30 seconds → mark data stale
  - reconnection_count > 20 in 1 hour → log ERROR, consider halting
```

---

## 4.8 REST API Fallback for Price Data

```
FALLBACK_001: When to Activate

  If RTDS WebSocket fails and cannot reconnect within 15 seconds:
    - Activate REST polling for price data
    - Log WARNING: "RTDS WebSocket down, using REST fallback"
  
  If Market Channel WebSocket fails:
    - Activate REST polling for order book data
    - Log WARNING: "Market WS down, using REST fallback"

FALLBACK_002: REST Price Polling

  While RTDS is down:
    Every 2 seconds:
      price_response = client.get_price(up_token_id, "BUY")
      midpoint = client.get_midpoint(up_token_id)
      last_trade = client.get_last_trade_price(up_token_id)
      
      Update snapshot with these values
    
    Note: REST gives Polymarket token prices, NOT raw BTC price
    Raw BTC price is ONLY available from RTDS
    Without RTDS: bot loses its primary edge (BTC price leading signal)
    
    Decision: if RTDS is down for more than 60 seconds:
      - Close any open positions
      - Stop trading until RTDS recovers
      - BTC price is critical for the strategy

FALLBACK_003: REST Order Book Polling

  While Market WS is down:
    Every 3 seconds:
      up_book = client.get_order_book(up_token_id)
      down_book = client.get_order_book(down_token_id)
      
      Parse and update snapshot with book data
    
    This is slower but functional — trading can continue
```

---

## 4.9 Implementation Checklist

```
IMPLEMENTATION_CHECKLIST_PART_4:

□ RTDS WebSocket connection manager
  □ Connect to wss://ws-live-data.polymarket.com
  □ Subscribe to crypto_prices_chainlink (btc/usd)
  □ Subscribe to crypto_prices (btcusdt)
  □ Process Chainlink price updates
  □ Process Binance price updates
  □ Maintain price history buffers (deque, maxlen=120)
  □ PING heartbeat every 5 seconds
  □ Auto-reconnect with exponential backoff

□ Market Channel WebSocket connection manager
  □ Connect to wss://ws-subscriptions-clob.polymarket.com/ws/market
  □ Subscribe with token_ids + custom_feature_enabled=true
  □ Process: book (full snapshot)
  □ Process: price_change (incremental update)
  □ Process: best_bid_ask (top-of-book)
  □ Process: last_trade_price (trade execution)
  □ Process: tick_size_change (critical — update cached tick_size)
  □ Process: new_market (session transition signal)
  □ Process: market_resolved (resolution tracking)
  □ Dynamic subscribe/unsubscribe for session transitions
  □ PING heartbeat every 10 seconds
  □ Auto-reconnect with resubscription

□ User Channel WebSocket connection manager (LIVE mode only)
  □ Connect to wss://ws-subscriptions-clob.polymarket.com/ws/user
  □ Subscribe with auth credentials + condition_id
  □ Process: trade events (MATCHED, MINED, CONFIRMED, RETRYING, FAILED)
  □ Process: order events (PLACEMENT, UPDATE, CANCELLATION)
  □ Dynamic subscribe/unsubscribe for session transitions
  □ PING heartbeat every 10 seconds
  □ Auto-reconnect with resubscription + re-auth

□ MarketDataSnapshot unified state object
  □ All fields defined (prices, order books, momentum, staleness)
  □ Computed properties (price_delta, momentum, midpoints, depths)
  □ Thread-safe read pattern (copy on read)
  □ Staleness detection (10s warning, 30s critical)

□ REST API fallback
  □ Activate when WebSocket connections fail
  □ Poll token prices and order book via REST
  □ Deactivate when WebSocket recovers
  □ Close positions if RTDS down > 60 seconds

□ Connection health monitoring
  □ Track per-connection metrics
  □ Log warnings on excessive reconnections
  □ Alert on prolonged data staleness
```