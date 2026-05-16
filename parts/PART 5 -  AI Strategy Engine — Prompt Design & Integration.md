# PART 5: AI Strategy Engine — Prompt Design & Integration

This part covers how the bot communicates with the AI model, the exact prompt structure, the expected response format, response validation, and fallback behavior when the AI is unavailable or returns invalid data. This is the brain of the bot — every trade decision flows through here.

---

## 5.1 AI Integration Overview

```
AI ENGINE FLOW:

  ┌─────────────────┐
  │ MarketDataSnapshot│
  │ + Position State  │
  │ + Session Info    │
  │ + Performance     │
  └────────┬──────────┘
           │
           ▼
  ┌─────────────────┐
  │ Build AI Context │  ← Structured prompt with all data
  │ (System + User)  │
  └────────┬──────────┘
           │
           ▼
  ┌─────────────────┐
  │ Call AI API      │  ← POST /v1/chat/completions
  │ (5s timeout)     │
  └────────┬──────────┘
           │
           ▼
  ┌─────────────────┐
  │ Parse Response   │  ← Extract JSON config from AI output
  └────────┬──────────┘
           │
           ▼
  ┌─────────────────┐
  │ Validate Config  │  ← Check against safety rules
  └────────┬──────────┘
           │
           ▼
  ┌─────────────────┐
  │ Return Decision  │  ← TradeDecision object to Trade Executor
  └─────────────────┘
```

---

## 5.2 AI API Client Configuration

```
AI_CLIENT_001: Connection Setup

  base_url: configured by user (NOT openai.com — custom endpoint)
  api_key: configured by user
  model: "gpt-4.1-nano-2025-04-14"
  endpoint: {base_url}/v1/chat/completions
  
  Fully OpenAI-compatible API — standard request/response format.

AI_CLIENT_002: Request Configuration

  temperature: 0.3        # Low — we want consistent, analytical responses
  max_tokens: 1024        # Response is structured JSON, doesn't need much
  timeout: 5 seconds      # Hard cutoff — if no response, use default action
  top_p: 0.9              # Slightly constrained for consistency
  
  No streaming — wait for complete response.
  Single request-response per strategy loop iteration.

AI_CLIENT_003: HTTP Request Format

  POST {base_url}/v1/chat/completions
  Headers:
    Content-Type: application/json
    Authorization: Bearer {api_key}
  
  Body:
  {
    "model": "gpt-4.1-nano-2025-04-14",
    "messages": [
      {"role": "system", "content": SYSTEM_PROMPT},
      {"role": "user", "content": USER_PROMPT}
    ],
    "temperature": 0.3,
    "max_tokens": 1024,
    "response_format": {"type": "json_object"}
  }
  
  Note: response_format json_object ensures AI returns valid JSON.
  If the custom endpoint doesn't support response_format,
  fall back to parsing JSON from text response (see 5.7).
```

---

## 5.3 System Prompt (Static — Set Once Per Bot Session)

The system prompt defines the AI's role, capabilities, constraints, and output format. It does NOT change between calls within a bot session.

```
SYSTEM_PROMPT:

You are a quantitative trading analyst for a Polymarket BTC 5-minute session trading bot. Your job is to analyze real-time market data and return precise trading decisions as JSON.

## CONTEXT
You are trading on Polymarket's BTC 5-minute Up/Down sessions. Each session is a binary prediction market:
- "Up" token pays $1 if BTC price >= strike price at session end
- "Down" token pays $1 if BTC price < strike price at session end
- Tokens trade between $0.01 and $0.99 during the session
- Sessions last 5 minutes (300 seconds)
- Resolution is based on Chainlink BTC/USD oracle price

## YOUR EDGE
You receive two BTC price feeds:
1. Chainlink (btc/usd) — the resolution oracle. This is ground truth.
2. Binance (btcusdt) — faster updates, often leads Chainlink by milliseconds to seconds.
When Binance moves before Chainlink, the Polymarket session tokens haven't repriced yet. This temporal gap is the trading opportunity.

## YOUR CONSTRAINTS
- You MUST return a decision within your response. Never say "I need more data" — work with what you have.
- Capital preservation is your #1 priority. It is ALWAYS acceptable to return action "HOLD" (no trade).
- You are managing real money. Small consistent profits beat large risky bets.
- The bot will FORCE EXIT all positions 20 seconds before session end regardless of your recommendation.
- All positions must be closeable — consider liquidity (order book depth) before recommending large positions.
- Fee impact: taker fee is approximately 0-1.56% depending on price (highest at $0.50, near zero at extremes).

## RISK PHILOSOPHY
- Target win rate: 60%+ with small position sizes
- Never recommend more than the max_position_pct of balance on a single trade
- If volatility is extreme or data is stale: recommend HOLD
- If confidence is low: recommend HOLD or reduce position size
- Think about the SERIES of trades, not individual ones. One loss is fine if the strategy wins over 100 sessions.
- Protect the bankroll above all else. A session with no trade and no loss is a GOOD session.

## DECISION FACTORS TO CONSIDER
1. Price position relative to strike (above/below, by how much)
2. Price momentum (direction and speed of BTC movement over last 10s and 30s)
3. Binance-Chainlink delta (is Binance leading? which direction?)
4. Time remaining (more time = more uncertainty = tokens closer to $0.50)
5. Token prices vs implied probability (is the market mispricing?)
6. Order book depth (can the position be entered AND exited?)
7. Spread width (wider spread = higher cost to enter/exit)
8. Current volatility (high vol = bigger moves but also bigger risks)
9. Current session P&L (if already profitable, consider protecting gains)
10. Cumulative daily P&L (if down significantly, reduce risk)

## OUTPUT FORMAT
You MUST respond with a single JSON object. No text before or after. The JSON must contain exactly these fields:

{
  "action": "BUY" | "SELL" | "HOLD",
  "direction": "UP" | "DOWN" | null,
  "size_pct": <float 0.0 to 1.0>,
  "take_profit_price": <float or null>,
  "stop_loss_price": <float or null>,
  "max_hold_seconds": <int or null>,
  "confidence": "LOW" | "MEDIUM" | "HIGH",
  "order_type": "FOK" | "FAK",
  "reasoning": "<brief 1-2 sentence explanation>"
}

## FIELD DEFINITIONS

action:
  - "BUY": Open a new position (buy tokens in the direction specified)
  - "SELL": Close the current open position (sell held tokens)
  - "HOLD": Do nothing this cycle

direction:
  - "UP": Buy Up tokens (betting BTC will be >= strike at session end)
  - "DOWN": Buy Down tokens (betting BTC will be < strike at session end)
  - null: Required when action is "SELL" or "HOLD"

size_pct:
  - Fraction of available balance to use (0.0 to 1.0)
  - 0.05 = 5% of balance, 0.10 = 10% of balance
  - Will be capped by bot's max_position_pct safety rule
  - 0.0 when action is "HOLD"

take_profit_price:
  - Token price at which to sell for profit
  - Must be higher than entry price for BUY positions
  - Example: buy at 0.35, take_profit at 0.42
  - null if action is "HOLD"

stop_loss_price:
  - Token price at which to sell to limit loss
  - Must be lower than entry price for BUY positions
  - Example: buy at 0.35, stop_loss at 0.30
  - null if action is "HOLD"

max_hold_seconds:
  - Maximum seconds to hold this position before force-exiting
  - Independent of session-end force exit (which is always enforced)
  - Example: 120 means sell after 2 minutes even if no target hit
  - null means hold until take_profit, stop_loss, or session force exit

confidence:
  - "LOW": weak signal, smallest position size, wide stops
  - "MEDIUM": moderate signal, standard position size
  - "HIGH": strong signal, can use larger position size
  - Bot may reduce size_pct if confidence is LOW regardless of size_pct value

order_type:
  - "FOK": Fill-Or-Kill — entire order fills or nothing (safest)
  - "FAK": Fill-And-Kill — partial fill OK (use when liquidity is thin)

reasoning:
  - Brief explanation of why this decision was made
  - Used for logging and debugging only
  - Keep to 1-2 sentences maximum
```

---

## 5.4 User Prompt (Dynamic — Changes Every Call)

The user prompt contains the real-time snapshot data. It is rebuilt on every strategy loop iteration.

```
USER_PROMPT_TEMPLATE:

## CURRENT SESSION
- Strike Price: ${strike_price}
- Session Start: {start_time_utc}
- Session End: {end_time_utc}
- Time Remaining: {time_remaining_seconds}s ({time_remaining_human})
- Tick Size: {tick_size}

## BTC PRICE
- Chainlink (oracle): ${chainlink_price} (updated {chainlink_age}s ago)
- Binance (leading): ${binance_price} (updated {binance_age}s ago)
- Delta from Strike: ${price_delta} ({delta_direction})
- Binance-Chainlink Gap: ${binance_chainlink_delta} ({gap_direction})
- Momentum 10s: ${momentum_10s}/s
- Momentum 30s: ${momentum_30s}/s

## TOKEN PRICES
Up Token:
  - Best Bid: ${up_best_bid}  |  Best Ask: ${up_best_ask}  |  Spread: ${up_spread}
  - Midpoint: ${up_midpoint}
  - Bid Depth: {up_bid_depth} shares  |  Ask Depth: {up_ask_depth} shares
  - Last Trade: ${up_last_trade} ({up_last_trade_side})

Down Token:
  - Best Bid: ${down_best_bid}  |  Best Ask: ${down_best_ask}  |  Spread: ${down_spread}
  - Midpoint: ${down_midpoint}
  - Bid Depth: {down_bid_depth} shares  |  Ask Depth: {down_ask_depth} shares
  - Last Trade: ${down_last_trade} ({down_last_trade_side})

## BOT STATE
- Mode: {mode}
- Available Balance: ${available_balance}
- Current Position: {position_description}
- Position Entry Price: ${entry_price} (if applicable)
- Position Unrealized P&L: ${unrealized_pnl} (if applicable)
- Session P&L So Far: ${session_pnl}
- Daily Cumulative P&L: ${daily_pnl}
- Max Position Size: {max_position_pct}% of balance (${max_position_usd})

## DATA QUALITY
- Chainlink Feed: {chainlink_status}
- Binance Feed: {binance_status}
- Order Book: {orderbook_status}

## ADDITIONAL CONTEXT
- Sessions Traded Today: {sessions_traded}
- Win Rate Today: {win_rate}%
- Consecutive Losses: {consecutive_losses}
- Estimated Taker Fee at Up Midpoint: {up_fee_estimate}%
- Estimated Taker Fee at Down Midpoint: {down_fee_estimate}%

What is your trading decision?
```

### 5.4.1 User Prompt Field Generation

```
USER_PROMPT_FIELDS:

strike_price:
  source: session.strike_price
  format: comma-separated with 2 decimals
  example: "67,234.50"

time_remaining_seconds:
  source: session.time_remaining
  format: integer
  example: 210

time_remaining_human:
  source: computed
  format: "Xm Ys"
  example: "3m 30s"

chainlink_price:
  source: snapshot.chainlink_price
  format: comma-separated with 2 decimals
  example: "66,920.30"

binance_price:
  source: snapshot.binance_price
  format: same as above

chainlink_age:
  source: (now - snapshot.chainlink_last_update).total_seconds()
  format: 1 decimal
  example: "0.3" or "2.1"
  if > 10: append " [STALE]"
  if > 30: append " [CRITICAL - STALE]"

price_delta:
  source: snapshot.price_delta_from_strike
  format: with sign, 2 decimals
  example: "-79.70" or "+45.20"

delta_direction:
  computed: "ABOVE strike" if positive, "BELOW strike" if negative

binance_chainlink_delta:
  source: snapshot.binance_chainlink_delta
  format: with sign, 2 decimals
  example: "+1.20" or "-0.80"

gap_direction:
  computed: "Binance leading UP" if positive, "Binance leading DOWN" if negative

momentum_10s:
  source: snapshot.price_momentum_10s
  format: with sign, 2 decimals
  example: "+3.50" (meaning +$3.50/second)
  if None: "N/A (insufficient data)"

momentum_30s:
  source: snapshot.price_momentum_30s
  format: same as above

up_best_bid, up_best_ask, etc.:
  source: snapshot fields
  format: 2-4 decimals depending on tick_size
  if None: "N/A (no liquidity)"

up_spread:
  source: snapshot.up_spread
  format: 2-4 decimals
  if None: "N/A"

up_bid_depth, up_ask_depth:
  source: snapshot.up_book_depth_bid, up_book_depth_ask
  format: integer
  example: "1500"

position_description:
  if no position: "None (no open position)"
  if holding up: "LONG UP — {shares} shares @ ${entry_price}"
  if holding down: "LONG DOWN — {shares} shares @ ${entry_price}"

entry_price:
  source: position.entry_price
  if no position: "N/A"

unrealized_pnl:
  computed: (current_midpoint - entry_price) * shares - estimated_exit_fee
  if no position: "N/A"
  format: with sign, 2 decimals

session_pnl:
  source: reporter.session_pnl
  format: with sign, 2 decimals
  example: "+3.45" or "-1.20"

daily_pnl:
  source: reporter.daily_pnl
  format: same as above

max_position_pct:
  source: config.max_position_pct * 100
  example: "10"

max_position_usd:
  source: available_balance * config.max_position_pct
  example: "10.00"

chainlink_status / binance_status / orderbook_status:
  computed from staleness:
  if age < 5s: "OK"
  if age 5-10s: "DELAYED"
  if age 10-30s: "STALE"
  if age > 30s: "CRITICAL"
  if None: "DISCONNECTED"

sessions_traded:
  source: reporter.sessions_traded_today
  example: 15

win_rate:
  source: reporter.win_rate_today
  format: 1 decimal
  example: "66.7"
  if no trades yet: "N/A"

consecutive_losses:
  source: reporter.consecutive_losses
  example: 0 or 3

up_fee_estimate / down_fee_estimate:
  computed: apply fee formula at midpoint price
  fee_pct = price * 0.25 * (price * (1 - price))^2 * 100
  format: 2 decimals with % sign
  example: "1.44%"
```

---

## 5.5 AI Response Parsing

```
AI_PARSE_001: Response Extraction

Step 1 — Get response text:
  response = api_response["choices"][0]["message"]["content"]

Step 2 — Parse JSON:
  Method A (if response_format json_object is supported):
    decision = json.loads(response)
  
  Method B (fallback — extract JSON from text):
    # AI might wrap JSON in markdown code blocks or add text
    # Try direct parse first
    try:
        decision = json.loads(response)
    except json.JSONDecodeError:
        # Try to extract JSON from markdown code block
        match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', response, re.DOTALL)
        if match:
            decision = json.loads(match.group(1))
        else:
            # Try to find raw JSON object
            match = re.search(r'\{[^{}]*\}', response, re.DOTALL)
            if match:
                decision = json.loads(match.group(0))
            else:
                raise AIParseError("Could not extract JSON from AI response")

Step 3 — Map to TradeDecision object (see 5.6)
```

### 5.5.1 TradeDecision Data Model

```python
TRADE_DECISION_MODEL:

@dataclass
class TradeDecision:
    action: str              # "BUY", "SELL", "HOLD"
    direction: Optional[str] # "UP", "DOWN", None
    size_pct: float          # 0.0 to 1.0
    take_profit_price: Optional[float]
    stop_loss_price: Optional[float]
    max_hold_seconds: Optional[int]
    confidence: str          # "LOW", "MEDIUM", "HIGH"
    order_type: str          # "FOK", "FAK"
    reasoning: str
    
    # Metadata (added by bot, not from AI)
    ai_response_time_ms: int       # How long AI took to respond
    timestamp: datetime            # When decision was made
    raw_response: str              # Original AI response text
    was_overridden: bool = False   # True if risk manager modified decision
    override_reason: str = ""      # Why it was overridden
```

---

## 5.6 AI Response Validation

Every AI response must pass validation before being acted upon. Invalid responses default to HOLD.

```
AI_VALIDATE_001: Field Presence Check

  Required fields: action, direction, size_pct, confidence, order_type, reasoning
  Optional fields: take_profit_price, stop_loss_price, max_hold_seconds
  
  If any required field is missing: reject response, use HOLD default

AI_VALIDATE_002: Action Validation

  action must be one of: "BUY", "SELL", "HOLD"
  Case-insensitive comparison (normalize to uppercase)
  If invalid value: reject, use HOLD

AI_VALIDATE_003: Direction Validation

  If action == "BUY":
    direction must be "UP" or "DOWN" — reject if null or invalid
  If action == "SELL" or action == "HOLD":
    direction should be null — if provided, ignore it (not an error)

AI_VALIDATE_004: Size Validation

  size_pct must be a number between 0.0 and 1.0 (inclusive)
  If > 1.0: cap at 1.0 and log warning
  If < 0.0: set to 0.0 and log warning
  If action == "HOLD": force size_pct = 0.0
  If action == "SELL": size_pct represents how much of position to sell
    (1.0 = sell all, 0.5 = sell half)

AI_VALIDATE_005: Price Validation

  take_profit_price (if provided):
    Must be between 0.01 and 0.99
    If action == "BUY":
      Must be HIGHER than current token ask price (otherwise already profitable)
    If invalid: set to None (bot will use default take_profit logic)
  
  stop_loss_price (if provided):
    Must be between 0.01 and 0.99
    If action == "BUY":
      Must be LOWER than current token ask price
    If invalid: set to None (bot will use default stop_loss logic)
  
  Take profit must be > stop loss:
    If take_profit_price <= stop_loss_price: reject both, use defaults

AI_VALIDATE_006: Timing Validation

  max_hold_seconds (if provided):
    Must be positive integer
    Must be <= time_remaining - 20 (cannot hold past force exit)
    If > allowed: cap at time_remaining - 25 (5 second buffer)
    If <= 0: set to None

AI_VALIDATE_007: Confidence Validation

  confidence must be one of: "LOW", "MEDIUM", "HIGH"
  Case-insensitive comparison
  If invalid: default to "LOW" (most conservative)

AI_VALIDATE_008: Order Type Validation

  order_type must be one of: "FOK", "FAK"
  Case-insensitive comparison
  If invalid: default to "FOK" (safest)

AI_VALIDATE_009: Contextual Validation

  If action == "SELL" but bot has no position:
    Override to HOLD — cannot sell what you don't have
    Log warning: "AI said SELL but no position held"
  
  If action == "BUY" but bot already has a position:
    Override to HOLD — bot holds ONE position at a time (SAFETY_RULE_006)
    Log warning: "AI said BUY but position already open"
    Exception: if AI direction is different from current position,
    this means "close current and open opposite" — but this is complex,
    so for v1: override to HOLD, log suggestion
  
  If time_remaining < 30 seconds and action == "BUY":
    Override to HOLD — too little time for a new position
    Log: "AI said BUY but <30s remaining, overriding to HOLD"
  
  If data is critically stale and action == "BUY":
    Override to HOLD — don't trade on stale data
    Log: "AI said BUY but data is critically stale"

AI_VALIDATE_010: Comprehensive Validation Function

def validate_ai_decision(
    raw_decision: dict,
    snapshot: MarketDataSnapshot,
    position: Optional[Position],
    config: BotConfig
) -> TradeDecision:
    """
    Validates AI response and returns a safe TradeDecision.
    Returns HOLD decision if validation fails.
    """
    
    HOLD_DEFAULT = TradeDecision(
        action="HOLD", direction=None, size_pct=0.0,
        take_profit_price=None, stop_loss_price=None,
        max_hold_seconds=None, confidence="LOW",
        order_type="FOK", reasoning="Default HOLD (validation fallback)"
    )
    
    try:
        # ... apply all validation rules above ...
        # ... return validated TradeDecision ...
    except Exception as e:
        log.error(f"AI decision validation failed: {e}")
        return HOLD_DEFAULT
```

---

## 5.7 Risk Manager Override Layer

After validation, the Risk Manager applies additional safety overrides.

```
AI_OVERRIDE_001: Position Size Cap

  If decision.size_pct > config.max_position_pct:
    decision.size_pct = config.max_position_pct
    decision.was_overridden = True
    decision.override_reason += "Size capped to max_position_pct. "

AI_OVERRIDE_002: Confidence-Based Size Reduction

  If decision.confidence == "LOW":
    decision.size_pct = min(decision.size_pct, config.max_position_pct * 0.3)
    # LOW confidence = max 30% of normal max position
  
  If decision.confidence == "MEDIUM":
    decision.size_pct = min(decision.size_pct, config.max_position_pct * 0.7)
    # MEDIUM confidence = max 70% of normal max position

AI_OVERRIDE_003: Session Loss Limit

  If session_pnl < -(config.max_session_loss_pct * session_start_balance):
    decision.action = "HOLD"
    decision.reasoning = "Session loss limit reached"
    decision.was_overridden = True

AI_OVERRIDE_004: Hourly Loss Limit

  if hourly_pnl < -(config.max_hourly_loss_pct * starting_balance):
    decision.action = "HOLD"
    decision.reasoning = "Hourly loss limit reached"
    decision.was_overridden = True

AI_OVERRIDE_005: Consecutive Loss Cooldown

  If consecutive_losses >= 5:
    decision.action = "HOLD"
    decision.reasoning = "Consecutive loss cooldown (5+ losses in a row)"
    decision.was_overridden = True
  
  If consecutive_losses >= 3:
    decision.size_pct *= 0.5  # Reduce size by 50% after 3 losses
    decision.was_overridden = True

AI_OVERRIDE_006: Liquidity Check

  If action == "BUY" and direction == "UP":
    ask_depth = snapshot.up_book_depth_ask
    order_size_shares = (balance * size_pct) / up_best_ask
    if order_size_shares > ask_depth * 0.5:
      # Order is more than 50% of available ask liquidity
      # Reduce size or reject
      decision.size_pct *= (ask_depth * 0.3) / order_size_shares
      decision.was_overridden = True
      decision.override_reason += "Size reduced due to thin liquidity. "

AI_OVERRIDE_007: Spread Check

  If action == "BUY":
    relevant_spread = snapshot.up_spread if direction == "UP" else snapshot.down_spread
    if relevant_spread and relevant_spread > 0.10:
      # Spread > 10 cents — very costly to enter and exit
      decision.action = "HOLD"
      decision.was_overridden = True
      decision.override_reason += "Spread too wide (>{spread}). "

AI_OVERRIDE_008: Minimum Profit Threshold

  If action == "BUY" and take_profit_price and entry_price (estimated):
    gross_profit_pct = (take_profit_price - entry_price) / entry_price
    estimated_fee_pct = calculate_fee_pct(entry_price) + calculate_fee_pct(take_profit_price)
    net_profit_pct = gross_profit_pct - estimated_fee_pct
    if net_profit_pct < 0.01:  # Less than 1% net profit target
      decision.action = "HOLD"
      decision.was_overridden = True
      decision.override_reason += "Net profit target below minimum after fees. "
```

---

## 5.8 AI Call Frequency and Timing

```
AI_TIMING_001: When to Call AI

  Scenario A — No position open, session is ACTIVE:
    Call AI every 2-3 seconds
    Goal: detect trading opportunity
    If AI says HOLD: wait, call again next cycle
    If AI says BUY: pass to trade executor
  
  Scenario B — Position is open:
    Call AI every 2 seconds
    Goal: get updated take_profit/stop_loss, or SELL signal
    AI receives current position info + unrealized P&L
    If AI says SELL: close position
    If AI says HOLD: continue holding, monitor TP/SL
    If AI says BUY: ignore (already have position)
  
  Scenario C — Time remaining < 30 seconds:
    Do NOT call AI for new BUY decisions
    If position open: call AI once for final SELL/HOLD decision
    At 20 seconds: force exit regardless (not AI decision)
  
  Scenario D — Data is stale:
    Do NOT call AI — stale data leads to bad decisions
    If position open and data stale > 30s: force exit position
    Wait for data to recover before resuming AI calls

AI_TIMING_002: Avoiding Redundant Calls

  If AI returned HOLD in last call and nothing has changed significantly:
    Skip this cycle, wait for next
  
  "Significantly changed" means:
    - BTC price moved more than $10 since last call
    - Token price moved more than $0.02 since last call
    - Time remaining crossed a threshold (e.g., dropped below 60s)
    - Position P&L changed by more than 1%
  
  This reduces unnecessary AI API calls and latency

AI_TIMING_003: AI Call Timeout Handling

  If AI doesn't respond within 5 seconds:
    - Abort the request
    - Use default action: HOLD (if no position) or maintain current TP/SL (if position)
    - Log WARNING: "AI timeout after 5s"
    - Try again next cycle
    - If 3 consecutive timeouts: log ERROR, continue with manual logic only
```

---

## 5.9 Fallback Decision Logic (No AI Available)

```
FALLBACK_001: When Fallback Activates

  - AI API is unreachable (connection error)
  - AI response timeout (3 consecutive timeouts)
  - AI returns unparseable response (3 consecutive parse failures)
  - AI API returns error (5xx, 429, etc.)

FALLBACK_002: Fallback Strategy — Conservative

  When fallback is active:
  
  If no position:
    action = HOLD (never open new positions without AI)
  
  If position is open:
    # Apply mechanical exit rules
    if unrealized_pnl > entry_price * 0.05:
      action = SELL (take 5%+ profit mechanically)
    elif unrealized_pnl < -(entry_price * 0.03):
      action = SELL (cut 3%+ loss mechanically)
    elif time_remaining < 45 seconds:
      action = SELL (exit early in fallback mode)
    else:
      action = HOLD (wait for AI to come back)
  
  Log: "Operating in FALLBACK mode — AI unavailable"
  
  Resume AI calls every 30 seconds to check if API is back

FALLBACK_003: Fallback Recovery

  When AI becomes available again:
    - Log: "AI recovered — resuming normal strategy"
    - Resume normal AI call frequency
    - Reset consecutive failure counters
```

---

## 5.10 AI Decision Logging

```
AI_LOG_001: Log Every AI Call

  For every AI call, log:
  {
    "timestamp": "2025-01-15T14:05:23.456Z",
    "session_id": "condition_id",
    "time_remaining_s": 210,
    "ai_response_time_ms": 340,
    "btc_price_chainlink": 66920.30,
    "btc_price_binance": 66921.50,
    "strike_price": 67000.00,
    "up_midpoint": 0.37,
    "down_midpoint": 0.63,
    "decision": {
      "action": "BUY",
      "direction": "UP",
      "size_pct": 0.08,
      "confidence": "MEDIUM",
      "take_profit": 0.42,
      "stop_loss": 0.32,
      "reasoning": "BTC momentum positive, Binance leading up..."
    },
    "was_overridden": false,
    "position_before": "None",
    "balance": 98.50
  }

AI_LOG_002: Log Format

  File: logs/sessions/{date}_{condition_id}_ai_decisions.jsonl
  Format: JSON Lines (one JSON object per line)
  Purpose: post-session analysis, AI quality tuning, debugging
```

---

## 5.11 Implementation Checklist

```
IMPLEMENTATION_CHECKLIST_PART_5:

□ AI API client
  □ HTTP client with configurable base_url and api_key
  □ POST /v1/chat/completions endpoint
  □ 5-second timeout
  □ Error handling (connection, timeout, HTTP errors)
  □ Retry logic for transient failures

□ System prompt
  □ Static prompt text (from 5.3)
  □ Stored as constant, loaded once at startup

□ User prompt builder
  □ Template with all dynamic fields (from 5.4)
  □ Field generation from MarketDataSnapshot
  □ Field generation from Position state
  □ Field generation from Reporter stats
  □ Staleness indicators in data quality section
  □ Fee estimates calculated per token midpoint

□ Response parsing
  □ JSON extraction (direct parse + fallback regex extraction)
  □ Field mapping to TradeDecision dataclass
  □ Graceful handling of malformed responses

□ Response validation (all 10 rules from 5.6)
  □ Field presence check
  □ Action validation
  □ Direction validation
  □ Size validation
  □ Price validation (take_profit, stop_loss)
  □ Timing validation
  □ Confidence validation
  □ Order type validation
  □ Contextual validation (position state, time remaining, data quality)

□ Risk manager override layer (all 8 overrides from 5.7)
  □ Position size cap
  □ Confidence-based size reduction
  □ Session loss limit
  □ Hourly loss limit
  □ Consecutive loss cooldown
  □ Liquidity check
  □ Spread check
  □ Minimum profit threshold

□ AI call timing logic
  □ 2-3s interval when no position
  □ 2s interval when position open
  □ Skip when <30s remaining (no new BUY)
  □ Skip when data stale
  □ Redundancy detection (skip if nothing changed)

□ Fallback decision logic
  □ Detect AI unavailability (timeout, errors, parse failures)
  □ Conservative mechanical rules when AI is down
  □ Automatic recovery when AI becomes available

□ AI decision logging
  □ JSONL format per session
  □ All fields logged (snapshot, decision, overrides, timing)
```