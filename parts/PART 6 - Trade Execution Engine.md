# PART 6: Trade Execution Engine

This part covers how the bot executes trade decisions from the AI Strategy Engine — both in DEMO mode (simulated fills) and LIVE mode (real orders via SDK). It covers order construction, fill tracking, position management, and exit execution. The AI agent coding this module should reference PART 2 for all order rules and safety constraints.

---

## 6.1 Trade Executor Overview

```
TRADE EXECUTOR FLOW:

  TradeDecision (from AI Engine)
         │
         ▼
  ┌──────────────────┐
  │ Pre-Trade Checks  │  ← Balance, position state, timing, data quality
  └────────┬──────────┘
           │ Pass
           ▼
  ┌──────────────────┐
  │ Calculate Order   │  ← Size in shares, price, tick alignment
  │ Parameters        │
  └────────┬──────────┘
           │
           ▼
  ┌──────────────────────────────────────┐
  │                                      │
  │  ┌─────────┐      ┌──────────┐      │
  │  │  DEMO   │      │   LIVE   │      │
  │  │  Mode   │      │   Mode   │      │
  │  │         │      │          │      │
  │  │ Simulate│      │ Send real│      │
  │  │ fill    │      │ order via│      │
  │  │ from    │      │ SDK      │      │
  │  │ order   │      │          │      │
  │  │ book    │      │          │      │
  │  └────┬────┘      └────┬─────┘      │
  │       │                │             │
  └───────┼────────────────┼─────────────┘
          │                │
          ▼                ▼
  ┌──────────────────────────┐
  │ Update Position Tracker   │
  │ - Entry price             │
  │ - Size (shares)           │
  │ - Direction (UP/DOWN)     │
  │ - Fees paid               │
  │ - Timestamp               │
  └──────────────────────────┘
```

---

## 6.2 Position Data Model

```python
POSITION_DATA_MODEL:

@dataclass
class Position:
    # Identity
    direction: str              # "UP" or "DOWN"
    token_id: str               # Token ID of held token
    condition_id: str           # Session condition ID
    
    # Entry
    entry_price: float          # Average fill price
    entry_size: float           # Number of shares
    entry_cost: float           # Total USDC spent (entry_price * entry_size)
    entry_fee: float            # Fee paid on entry
    entry_time: datetime        # When position was opened
    entry_order_id: Optional[str]  # Order ID (LIVE mode)
    
    # Current state
    current_price: float        # Current midpoint or best bid
    unrealized_pnl: float       # Current P&L before exit fees
    
    # Exit targets (from AI)
    take_profit_price: Optional[float]
    stop_loss_price: Optional[float]
    max_hold_until: Optional[datetime]  # entry_time + max_hold_seconds
    
    # Status
    is_open: bool = True
    
    @property
    def unrealized_pnl_pct(self) -> float:
        if self.entry_cost == 0:
            return 0.0
        return self.unrealized_pnl / self.entry_cost
    
    @property
    def hold_duration_seconds(self) -> float:
        return (datetime.utcnow() - self.entry_time).total_seconds()
    
    def update_current_price(self, best_bid: float):
        """Update unrealized P&L based on current best bid (exit price)"""
        self.current_price = best_bid
        gross_exit_value = best_bid * self.entry_size
        estimated_exit_fee = self._calculate_fee(best_bid, self.entry_size)
        self.unrealized_pnl = gross_exit_value - self.entry_cost - self.entry_fee - estimated_exit_fee
    
    def _calculate_fee(self, price: float, size: float) -> float:
        """Crypto fee formula: C * p * 0.25 * (p * (1-p))^2"""
        return size * price * 0.25 * (price * (1 - price)) ** 2


@dataclass
class ClosedPosition:
    """Record of a completed trade"""
    direction: str
    entry_price: float
    entry_size: float
    entry_cost: float
    entry_fee: float
    entry_time: datetime
    exit_price: float
    exit_size: float
    exit_revenue: float
    exit_fee: float
    exit_time: datetime
    exit_reason: str         # "take_profit", "stop_loss", "max_hold", "force_exit", "ai_sell"
    net_pnl: float           # Final P&L after all fees
    net_pnl_pct: float       # P&L as percentage of entry cost
    hold_duration_seconds: float
    was_demo: bool           # True if simulated
```

---

## 6.3 Pre-Trade Checks

Before executing any trade decision, the following checks must pass.

```
PRE_TRADE_001: Position State Check

  If action == "BUY":
    if position is currently open:
      REJECT: "Cannot BUY — position already open"
      return  (AI validation should catch this, but double-check here)
  
  If action == "SELL":
    if no position is open:
      REJECT: "Cannot SELL — no position to close"
      return

PRE_TRADE_002: Timing Check

  time_remaining = session.time_remaining
  
  If action == "BUY":
    if time_remaining < 30:
      REJECT: "Cannot open new position — less than 30s remaining"
      return
    
    if time_remaining < 60:
      LOG WARNING: "Opening position with <60s remaining — risky"
      # Allow but log concern

PRE_TRADE_003: Data Quality Check

  If action == "BUY":
    if snapshot.is_data_stale:
      REJECT: "Cannot BUY — price data is stale"
      return
    
    if snapshot.chainlink_price is None:
      REJECT: "Cannot BUY — no Chainlink price available"
      return
    
    if relevant token has no bid or ask:
      REJECT: "Cannot BUY — no order book for target token"
      return

PRE_TRADE_004: Balance Check (LIVE mode)

  If action == "BUY" and mode == "LIVE":
    balance = client.get_balance_allowance(
      params={"asset_type": "COLLATERAL"}
    )
    available = balance.available  # unreserved USDC.e
    
    required = calculated_order_cost
    if available < required:
      REJECT: "Insufficient balance: need ${required}, have ${available}"
      return
  
  If action == "BUY" and mode == "DEMO":
    if virtual_balance < calculated_order_cost:
      REJECT: "Insufficient virtual balance"
      return

PRE_TRADE_005: Market Accepting Orders Check

  if not session.accepting_orders:
    REJECT: "Market not accepting orders"
    return

PRE_TRADE_006: Spread Sanity Check

  If action == "BUY":
    target_spread = snapshot.up_spread if direction == "UP" else snapshot.down_spread
    if target_spread is None or target_spread > 0.15:
      REJECT: "Spread too wide for safe entry: ${target_spread}"
      return
```

---

## 6.4 Order Parameter Calculation

```
ORDER_CALC_001: Calculate Order Size

  Input:
    decision.size_pct: fraction of balance to use (e.g., 0.08)
    available_balance: current available balance in USDC
    token_ask_price: best ask price for target token (entry price for BUY)
  
  Step 1 — Dollar amount:
    dollar_amount = available_balance * decision.size_pct
    # Example: $100 * 0.08 = $8.00
  
  Step 2 — Shares:
    raw_shares = dollar_amount / token_ask_price
    # Example: $8.00 / $0.35 = 22.857 shares
  
  Step 3 — Round down to integer:
    shares = math.floor(raw_shares)
    # Example: 22 shares
  
  Step 4 — Check minimum order size:
    if shares < session.min_order_size:
      REJECT: "Calculated size ({shares}) below minimum ({session.min_order_size})"
      return None
  
  Step 5 — Final dollar cost:
    estimated_cost = shares * token_ask_price
    # Example: 22 * $0.35 = $7.70

ORDER_CALC_002: Calculate Order Price

  For FOK/FAK market orders:
    # Set a limit price slightly worse than best ask/bid as protection
    
    If BUY:
      limit_price = best_ask + slippage_tolerance
      # Example: $0.35 + $0.02 = $0.37
      # Caps the worst price you'll accept
    
    If SELL:
      limit_price = best_bid - slippage_tolerance
      # Example: $0.42 - $0.02 = $0.40
      # Caps the worst price you'll accept
  
  Align to tick size:
    limit_price = align_to_tick(limit_price, session.tick_size)

ORDER_CALC_003: Tick Size Alignment

  def align_to_tick(price: float, tick_size: str) -> float:
      """
      Aligns price to valid tick increment.
      For BUY: round UP to nearest tick (pay slightly more, ensure fill)
      For SELL: round DOWN to nearest tick (accept slightly less, ensure fill)
      """
      tick = float(tick_size)
      decimals = len(tick_size.split('.')[-1]) if '.' in tick_size else 0
      
      # For BUY orders: round up
      aligned = math.ceil(price / tick) * tick
      
      # For SELL orders: round down
      # aligned = math.floor(price / tick) * tick
      
      return round(aligned, decimals)
  
  Examples with tick_size "0.01":
    0.353 → 0.36 (BUY, rounded up)
    0.353 → 0.35 (SELL, rounded down)
  
  Examples with tick_size "0.001":
    0.3534 → 0.354 (BUY, rounded up)
    0.3534 → 0.353 (SELL, rounded down)

ORDER_CALC_004: Fee Estimation

  def estimate_fee(price: float, shares: float) -> float:
      """Crypto market fee: C * p * 0.25 * (p * (1-p))^2"""
      fee = shares * price * 0.25 * (price * (1 - price)) ** 2
      return round(fee, 4)  # 4 decimal precision
  
  # Calculate for both entry and estimated exit
  entry_fee = estimate_fee(entry_price, shares)
  estimated_exit_fee = estimate_fee(decision.take_profit_price or entry_price * 1.05, shares)
  total_estimated_fees = entry_fee + estimated_exit_fee
```

---

## 6.5 DEMO Mode Execution

In DEMO mode, no real orders are sent. Fills are simulated using real-time order book data.

```
DEMO_EXEC_001: Simulate BUY Order

  Input:
    direction: "UP" or "DOWN"
    shares: number of shares to buy
    limit_price: maximum price willing to pay
    order_type: "FOK" or "FAK"
  
  Step 1 — Get real order book:
    if direction == "UP":
      asks = snapshot.up_asks  # sorted ascending by price
    else:
      asks = snapshot.down_asks
  
  Step 2 — Simulate fill against real asks:
    filled_shares = 0
    total_cost = 0
    fill_levels = []
    
    for level in asks:
      if level.price > limit_price:
        break  # Price exceeds our limit
      
      available = min(level.size, shares - filled_shares)
      filled_shares += available
      total_cost += available * level.price
      fill_levels.append((level.price, available))
      
      if filled_shares >= shares:
        break
  
  Step 3 — Apply order type rules:
    if order_type == "FOK":
      if filled_shares < shares:
        # Could not fill entire order
        LOG: "DEMO FOK failed: only {filled_shares}/{shares} available"
        return None  # Order rejected
    
    if order_type == "FAK":
      if filled_shares == 0:
        LOG: "DEMO FAK failed: no fills available"
        return None  # Order rejected
      # Partial fill OK — use filled_shares
  
  Step 4 — Calculate average fill price:
    avg_fill_price = total_cost / filled_shares
  
  Step 5 — Calculate fee:
    fee = estimate_fee(avg_fill_price, filled_shares)
  
  Step 6 — Create position:
    position = Position(
      direction=direction,
      token_id=up_token_id if direction == "UP" else down_token_id,
      condition_id=session.condition_id,
      entry_price=avg_fill_price,
      entry_size=filled_shares,
      entry_cost=total_cost,
      entry_fee=fee,
      entry_time=datetime.utcnow(),
      entry_order_id=f"DEMO-{uuid4()}",
      current_price=avg_fill_price,
      unrealized_pnl=0.0,
      take_profit_price=decision.take_profit_price,
      stop_loss_price=decision.stop_loss_price,
      max_hold_until=(datetime.utcnow() + timedelta(seconds=decision.max_hold_seconds)
                      if decision.max_hold_seconds else None),
      is_open=True
    )
  
  Step 7 — Update virtual balance:
    virtual_balance -= (total_cost + fee)
  
  Step 8 — Log:
    LOG: "DEMO BUY {direction}: {filled_shares} shares @ avg ${avg_fill_price}, fee ${fee}"
  
  return position


DEMO_EXEC_002: Simulate SELL Order

  Input:
    position: current open Position
    reason: "take_profit", "stop_loss", "max_hold", "force_exit", "ai_sell"
  
  Step 1 — Get real order book:
    if position.direction == "UP":
      bids = snapshot.up_bids  # sorted descending by price
    else:
      bids = snapshot.down_bids
  
  Step 2 — Simulate fill against real bids:
    filled_shares = 0
    total_revenue = 0
    shares_to_sell = position.entry_size
    
    for level in bids:
      available = min(level.size, shares_to_sell - filled_shares)
      filled_shares += available
      total_revenue += available * level.price
      
      if filled_shares >= shares_to_sell:
        break
  
  Step 3 — Handle insufficient liquidity:
    if filled_shares < shares_to_sell:
      if reason == "force_exit":
        # In force exit, accept whatever we can get
        LOG WARNING: "DEMO force exit partial fill: {filled_shares}/{shares_to_sell}"
        # Remaining shares are "stuck" — count as total loss
        stuck_shares = shares_to_sell - filled_shares
        stuck_loss = stuck_shares * position.entry_price
      else:
        # For normal exits, try with wider price tolerance
        LOG WARNING: "DEMO sell partial fill, adjusting..."
        # Accept partial fill for now
  
  Step 4 — Calculate average fill price:
    avg_exit_price = total_revenue / filled_shares if filled_shares > 0 else 0
  
  Step 5 — Calculate fee:
    exit_fee = estimate_fee(avg_exit_price, filled_shares)
  
  Step 6 — Calculate net P&L:
    gross_revenue = total_revenue
    total_cost = position.entry_cost + position.entry_fee + exit_fee
    net_pnl = gross_revenue - total_cost
    net_pnl_pct = net_pnl / position.entry_cost if position.entry_cost > 0 else 0
  
  Step 7 — Create closed position record:
    closed = ClosedPosition(
      direction=position.direction,
      entry_price=position.entry_price,
      entry_size=position.entry_size,
      entry_cost=position.entry_cost,
      entry_fee=position.entry_fee,
      entry_time=position.entry_time,
      exit_price=avg_exit_price,
      exit_size=filled_shares,
      exit_revenue=gross_revenue,
      exit_fee=exit_fee,
      exit_time=datetime.utcnow(),
      exit_reason=reason,
      net_pnl=net_pnl,
      net_pnl_pct=net_pnl_pct,
      hold_duration_seconds=(datetime.utcnow() - position.entry_time).total_seconds(),
      was_demo=True
    )
  
  Step 8 — Update virtual balance:
    virtual_balance += (gross_revenue - exit_fee)
  
  Step 9 — Clear position:
    position.is_open = False
    current_position = None
  
  Step 10 — Log:
    LOG: "DEMO SELL {position.direction}: {filled_shares} shares @ avg ${avg_exit_price}"
    LOG: "  Entry: ${position.entry_price} → Exit: ${avg_exit_price}"
    LOG: "  Net P&L: ${net_pnl} ({net_pnl_pct:.2%})"
    LOG: "  Reason: {reason}"
  
  return closed
```

---

## 6.6 LIVE Mode Execution

In LIVE mode, real orders are sent through the Polymarket Python SDK.

```
LIVE_EXEC_001: BUY Order — SDK Call

  Input:
    direction: "UP" or "DOWN"
    shares: number of shares
    limit_price: max price for BUY
    order_type: "FOK" or "FAK"
  
  Step 1 — Select token:
    token_id = session.up_token_id if direction == "UP" else session.down_token_id
  
  Step 2 — Build order parameters:
    order_args = {
      "tokenID": token_id,
      "price": limit_price,
      "size": shares,
      "side": "BUY"
    }
    
    order_options = {
      "tickSize": session.tick_size,
      "negRisk": session.neg_risk
    }
  
  Step 3 — Select SDK method by order type:
    
    if order_type == "FOK":
      # FOK market buy: specify dollar amount to spend
      dollar_amount = shares * limit_price
      response = client.create_and_post_market_order(
        order_args={
          "tokenID": token_id,
          "price": limit_price,
          "amount": dollar_amount,  # FOK BUY uses dollar amount
        },
        options=order_options,
        orderType="FOK"
      )
    
    elif order_type == "FAK":
      response = client.create_and_post_market_order(
        order_args={
          "tokenID": token_id,
          "price": limit_price,
          "amount": dollar_amount,
        },
        options=order_options,
        orderType="FAK"
      )
  
  Step 4 — Process response:
    if response.get("success"):
      order_id = response["orderID"]
      status = response["status"]  # "live", "matched", "delayed"
      
      if status == "matched":
        # Immediately filled
        LOG: "LIVE BUY matched: order {order_id}"
        # Get fill details from response or wait for User WS trade event
        # Create position with estimated fill price (limit_price or better)
        # Actual fill price confirmed via User WS CONFIRMED event
      
      elif status == "live":
        # Resting on book (shouldn't happen with FOK/FAK)
        LOG WARNING: "LIVE BUY order resting on book: {order_id}"
        # Monitor via User WS for fill or timeout
      
      elif status == "delayed":
        # Subject to matching delay
        LOG: "LIVE BUY delayed: {order_id}"
        # Wait for User WS trade event
    
    else:
      error = response.get("errorMsg", "Unknown error")
      LOG ERROR: "LIVE BUY failed: {error}"
      return None
  
  Step 5 — Create preliminary position:
    # Position is created with estimated values
    # Updated when User WS CONFIRMED event arrives
    position = Position(
      direction=direction,
      token_id=token_id,
      condition_id=session.condition_id,
      entry_price=limit_price,  # Updated on confirmed fill
      entry_size=shares,
      entry_cost=shares * limit_price,
      entry_fee=estimate_fee(limit_price, shares),
      entry_time=datetime.utcnow(),
      entry_order_id=order_id,
      current_price=limit_price,
      unrealized_pnl=0.0,
      take_profit_price=decision.take_profit_price,
      stop_loss_price=decision.stop_loss_price,
      max_hold_until=...,
      is_open=True
    )
    position._pending_confirmation = True  # Custom flag
    
    return position


LIVE_EXEC_002: SELL Order — SDK Call

  Input:
    position: current open Position
    reason: exit reason string
  
  Step 1 — Build sell order:
    order_args = {
      "tokenID": position.token_id,
      "price": sell_limit_price,  # best_bid - slippage for guaranteed fill
      "size": position.entry_size,
      "side": "SELL"
    }
    
    order_options = {
      "tickSize": session.tick_size,
      "negRisk": session.neg_risk
    }
  
  Step 2 — Calculate sell limit price:
    if position.direction == "UP":
      best_bid = snapshot.up_best_bid
    else:
      best_bid = snapshot.down_best_bid
    
    if reason == "force_exit":
      # Aggressive pricing — accept any price
      sell_limit_price = align_to_tick(best_bid * 0.90, session.tick_size, "SELL")
      order_type = "FOK"
    elif reason == "stop_loss":
      # Moderately aggressive
      sell_limit_price = align_to_tick(best_bid * 0.95, session.tick_size, "SELL")
      order_type = "FOK"
    else:
      # Normal exit
      sell_limit_price = align_to_tick(best_bid - 0.01, session.tick_size, "SELL")
      order_type = "FOK"
  
  Step 3 — Send order:
    response = client.create_and_post_market_order(
      order_args={
        "tokenID": position.token_id,
        "price": sell_limit_price,
        "size": position.entry_size,
      },
      options=order_options,
      orderType=order_type
    )
  
  Step 4 — Handle response:
    if response.get("success"):
      LOG: "LIVE SELL submitted: {response['orderID']} reason={reason}"
      # Wait for User WS confirmation
      # Update position and balance when confirmed
    else:
      error = response.get("errorMsg", "Unknown error")
      LOG ERROR: "LIVE SELL failed: {error}"
      
      if reason == "force_exit":
        # CRITICAL — must exit before session end
        # Retry with even more aggressive price
        LOG CRITICAL: "Force exit sell failed — retrying with extreme price"
        retry_price = align_to_tick(best_bid * 0.80, session.tick_size, "SELL")
        # Retry immediately with FAK order type
        response = client.create_and_post_market_order(
          order_args={
            "tokenID": position.token_id,
            "price": retry_price,
            "size": position.entry_size,
          },
          options=order_options,
          orderType="FAK"  # Accept partial fill
        )
        
        if not response.get("success"):
          LOG CRITICAL: "FORCE EXIT FAILED — manual intervention needed"
          # Try cancel_market_orders as last resort
          # Then try onchain cancellation


LIVE_EXEC_003: Order Confirmation Handling

  The User Channel WebSocket provides real-time order/trade updates.
  When a trade event with status CONFIRMED arrives:
  
  Step 1 — Match to pending position:
    Match trade.asset_id and trade.taker_order_id to position.entry_order_id
  
  Step 2 — Update position with actual fill data:
    position.entry_price = float(trade.price)  # Actual fill price
    position.entry_size = float(trade.size)
    position.entry_cost = position.entry_price * position.entry_size
    position.entry_fee = estimate_fee(position.entry_price, position.entry_size)
    position._pending_confirmation = False
  
  Step 3 — For sell confirmations:
    actual_exit_price = float(trade.price)
    actual_exit_size = float(trade.size)
    # Create ClosedPosition record with actual values
    # Update balance
    # Clear position

  Step 4 — Handle FAILED trade:
    If trade status == "FAILED":
      LOG CRITICAL: "Trade FAILED: {trade.id}"
      # Reverse position assumption
      # Restore balance reservation
      # If this was an entry: no position was actually opened
      # If this was an exit: position is still open — need to re-exit
```

---

## 6.7 Position Monitoring Loop

While a position is open, the bot continuously monitors exit conditions.

```
POSITION_MONITOR_001: Monitor Loop

async def position_monitor_loop(position, session, snapshot, config):
    """
    Runs every 1 second while position is open.
    Checks exit conditions in priority order.
    """
    while position.is_open:
        await asyncio.sleep(1)
        
        # Update current price from order book
        if position.direction == "UP":
            current_bid = snapshot.up_best_bid
        else:
            current_bid = snapshot.down_best_bid
        
        if current_bid is None:
            LOG WARNING: "No bid available for position monitoring"
            continue
        
        position.update_current_price(current_bid)
        
        # === EXIT CHECK PRIORITY ORDER ===
        
        # Priority 1: Force exit (HIGHEST — non-negotiable)
        if session.is_force_exit_time:
            LOG: "FORCE EXIT triggered — {session.time_remaining}s remaining"
            await execute_sell(position, reason="force_exit")
            break
        
        # Priority 2: Data critically stale
        if snapshot.is_data_critical_stale:
            LOG WARNING: "Data critically stale — exiting position for safety"
            await execute_sell(position, reason="stale_data_exit")
            break
        
        # Priority 3: Stop loss
        if position.stop_loss_price and current_bid <= position.stop_loss_price:
            LOG: "STOP LOSS hit: current ${current_bid} <= stop ${position.stop_loss_price}"
            await execute_sell(position, reason="stop_loss")
            break
        
        # Priority 4: Take profit
        if position.take_profit_price and current_bid >= position.take_profit_price:
            LOG: "TAKE PROFIT hit: current ${current_bid} >= target ${position.take_profit_price}"
            await execute_sell(position, reason="take_profit")
            break
        
        # Priority 5: Max hold time
        if position.max_hold_until and datetime.utcnow() >= position.max_hold_until:
            LOG: "MAX HOLD TIME reached: {position.hold_duration_seconds}s"
            await execute_sell(position, reason="max_hold")
            break
        
        # Priority 6: AI says SELL (checked in strategy loop, not here)
        # The strategy loop may call execute_sell directly
        
        # Log periodic status
        if int(position.hold_duration_seconds) % 10 == 0:
            LOG: f"Position {position.direction}: "
                 f"entry ${position.entry_price} → current ${current_bid}, "
                 f"P&L ${position.unrealized_pnl:.2f} "
                 f"({position.unrealized_pnl_pct:.1%}), "
                 f"held {position.hold_duration_seconds:.0f}s"
```

---

## 6.8 Force Exit Procedure

The most critical safety mechanism. Executes 20 seconds before session end.

```
FORCE_EXIT_001: Full Procedure

async def force_exit(position, session, snapshot, mode):
    """
    Emergency exit procedure. Called when time_remaining <= 20s.
    Must succeed — failure means potential total loss.
    """
    LOG CRITICAL: "=== FORCE EXIT INITIATED ==="
    LOG: f"Time remaining: {session.time_remaining}s"
    LOG: f"Position: {position.direction} {position.entry_size} shares"
    
    attempt = 0
    max_attempts = 5
    
    while position.is_open and attempt < max_attempts:
        attempt += 1
        
        # Calculate increasingly aggressive exit price
        if position.direction == "UP":
            best_bid = snapshot.up_best_bid or 0.01
        else:
            best_bid = snapshot.down_best_bid or 0.01
        
        # Each attempt uses more aggressive pricing
        price_multipliers = [0.95, 0.90, 0.80, 0.60, 0.01]
        exit_price = align_to_tick(
            best_bid * price_multipliers[attempt - 1],
            session.tick_size,
            "SELL"
        )
        exit_price = max(exit_price, float(session.tick_size))  # At least 1 tick
        
        LOG: f"Force exit attempt {attempt}/{max_attempts} @ ${exit_price}"
        
        # Alternate between FOK and FAK
        order_type = "FOK" if attempt <= 2 else "FAK"
        
        if mode == "DEMO":
            result = simulate_sell(position, reason="force_exit")
            if result:
                position.is_open = False
                LOG: "DEMO force exit successful"
                return result
        else:
            response = send_sell_order(position, exit_price, order_type)
            if response and response.get("success"):
                LOG: f"LIVE force exit order submitted: {response['orderID']}"
                # Wait briefly for confirmation
                await asyncio.sleep(1)
                # Check if position was actually closed
                # (via User WS or balance check)
                position.is_open = False
                return response
        
        if attempt < max_attempts:
            await asyncio.sleep(0.5)  # Brief pause between attempts
    
    if position.is_open:
        LOG CRITICAL: "=== FORCE EXIT FAILED AFTER ALL ATTEMPTS ==="
        LOG CRITICAL: f"Position still open: {position.entry_size} shares"
        LOG CRITICAL: "Manual intervention required!"
        
        if mode == "LIVE":
            # Last resort: cancel all orders and try market sell
            try:
                client.cancel_market_orders(market=session.condition_id)
                LOG: "Cancelled all orders for this market"
            except Exception as e:
                LOG CRITICAL: f"Cancel all failed: {e}"
    
    return None


FORCE_EXIT_002: Post-Exit Verification (LIVE mode)

  After force exit attempt:
  
  Step 1 — Wait 2 seconds for settlement
  
  Step 2 — Check conditional token balance:
    for token_id in [session.up_token_id, session.down_token_id]:
      balance = client.get_balance_allowance(
        params={"asset_type": "CONDITIONAL", "token_id": token_id}
      )
      if balance > 0:
        LOG CRITICAL: f"Still holding {balance} of token {token_id}!"
        # One more emergency sell attempt
      else:
        LOG: f"Verified zero balance for token {token_id}"
  
  Step 3 — If still holding tokens after all attempts:
    LOG CRITICAL: "TOKENS STILL HELD AT SESSION END"
    LOG CRITICAL: "Outcome depends on resolution — possible total loss"
    # Record this as a critical incident for review
```

---

## 6.9 Open Order Cancellation

```
ORDER_CANCEL_001: Cancel All Open Orders for Session

  Called during CLOSING state and before force exit.
  
  async def cancel_session_orders(session, mode):
    if mode == "DEMO":
      # No real orders to cancel in demo mode
      LOG: "DEMO: No real orders to cancel"
      return
    
    try:
      # Cancel all orders for this market
      response = client.cancel_market_orders(
        market=session.condition_id
      )
      LOG: f"Cancelled all orders for market {session.condition_id}"
    except Exception as e:
      LOG ERROR: f"Failed to cancel market orders: {e}"
      
      # Fallback: cancel all orders globally
      try:
        response = client.cancel_all()
        LOG: "Cancelled ALL open orders (global cancel)"
      except Exception as e2:
        LOG CRITICAL: f"Global cancel also failed: {e2}"

ORDER_CANCEL_002: Cancel Specific Order

  async def cancel_order(order_id, mode):
    if mode == "DEMO":
      LOG: f"DEMO: Simulated cancel of order {order_id}"
      return True
    
    try:
      response = client.cancel(order_id)
      LOG: f"Cancelled order {order_id}"
      return True
    except Exception as e:
      LOG ERROR: f"Failed to cancel order {order_id}: {e}"
      return False
```

---

## 6.10 Trade Executor Interface

```python
TRADE_EXECUTOR_INTERFACE:

class TradeExecutor:
    def __init__(self, mode: str, client: ClobClient, config: BotConfig):
        self.mode = mode  # "demo" or "live"
        self.client = client
        self.config = config
        self.current_position: Optional[Position] = None
        self.closed_positions: List[ClosedPosition] = []
        self.virtual_balance: float = config.starting_balance  # demo mode
    
    @property
    def available_balance(self) -> float:
        if self.mode == "demo":
            return self.virtual_balance
        else:
            # Fetch real balance from API
            return self._fetch_real_balance()
    
    async def execute_decision(
        self,
        decision: TradeDecision,
        session: SessionInfo,
        snapshot: MarketDataSnapshot
    ) -> Optional[Union[Position, ClosedPosition]]:
        """
        Main entry point. Takes validated AI decision and executes it.
        """
        if decision.action == "HOLD":
            return None
        
        if decision.action == "BUY":
            if not self._pre_trade_checks_buy(decision, session, snapshot):
                return None
            return await self._execute_buy(decision, session, snapshot)
        
        if decision.action == "SELL":
            if self.current_position is None:
                LOG WARNING: "SELL decision but no position open"
                return None
            return await self._execute_sell(
                self.current_position, "ai_sell", session, snapshot
            )
    
    async def force_exit_position(
        self,
        session: SessionInfo,
        snapshot: MarketDataSnapshot
    ) -> Optional[ClosedPosition]:
        """Called by Risk Manager at force exit deadline."""
        if self.current_position is None:
            return None
        return await self._execute_sell(
            self.current_position, "force_exit", session, snapshot
        )
    
    async def cancel_all_session_orders(self, session: SessionInfo):
        """Cancel all open orders for the current session."""
        await cancel_session_orders(session, self.mode)
    
    def get_session_pnl(self) -> float:
        """Sum of all closed position P&Ls in current session."""
        return sum(cp.net_pnl for cp in self.closed_positions)
    
    def reset_for_new_session(self):
        """Called when transitioning to a new session."""
        self.closed_positions = []
        self.current_position = None
```

---

## 6.11 Implementation Checklist

```
IMPLEMENTATION_CHECKLIST_PART_6:

□ Position data model
  □ Position dataclass with all fields
  □ ClosedPosition dataclass for trade records
  □ update_current_price method with P&L calculation
  □ Fee calculation method

□ Pre-trade checks
  □ Position state check (no duplicate positions)
  □ Timing check (>30s remaining for new BUY)
  □ Data quality check (no stale data)
  □ Balance check (sufficient funds)
  □ Market accepting orders check
  □ Spread sanity check

□ Order parameter calculation
  □ Size calculation (balance % → dollars → shares)
  □ Price calculation (best ask/bid ± slippage)
  □ Tick size alignment (round up for BUY, down for SELL)
  □ Fee estimation
  □ Minimum order size validation

□ DEMO mode execution
  □ Simulate BUY against real ask levels
  □ Simulate SELL against real bid levels
  □ FOK simulation (all-or-nothing)
  □ FAK simulation (partial fill OK)
  □ Virtual balance tracking
  □ Position creation on simulated fill
  □ ClosedPosition creation on simulated exit

□ LIVE mode execution
  □ SDK order creation (create_and_post_market_order)
  □ Response handling (success, live, matched, delayed, error)
  □ Preliminary position creation on order submission
  □ User WS confirmation handling (CONFIRMED, FAILED)
  □ Balance update on confirmed fills
  □ Retry logic for failed orders

□ Position monitoring loop
  □ 1-second tick interval
  □ Exit priority chain: force_exit > stale_data > stop_loss > take_profit > max_hold
  □ Periodic P&L logging
  □ Current price tracking from order book

□ Force exit procedure
  □ Multi-attempt with escalating aggression
  □ Price multiplier sequence (0.95, 0.90, 0.80, 0.60, 0.01)
  □ Alternate FOK/FAK attempts
  □ Post-exit token balance verification (LIVE mode)
  □ Critical logging on failure

□ Order cancellation
  □ Cancel by market (condition_id)
  □ Cancel all (global fallback)
  □ Cancel specific order by ID

□ TradeExecutor class
  □ Mode-aware execution (demo vs live)
  □ Position tracking (current + history)
  □ Balance management (virtual for demo, real for live)
  □ Session P&L calculation
  □ Session reset method
```