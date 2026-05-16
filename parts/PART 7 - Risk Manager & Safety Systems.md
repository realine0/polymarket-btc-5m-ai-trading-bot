# PART 7: Risk Manager & Safety Systems

This part covers the centralized risk management system that oversees all bot operations, enforces safety rules, manages heartbeats, detects anomalies, and acts as the final guardian preventing catastrophic losses. The Risk Manager has authority to override any AI decision and halt trading entirely. The AI agent coding this module should reference PART 2 (Section 2.2) for all safety rules.

---

## 7.1 Risk Manager Overview

```
RISK MANAGER ARCHITECTURE:

The Risk Manager is NOT a single function — it is a collection of
concurrent monitors that run independently alongside the main
trading loop. Each monitor has a specific responsibility and can
trigger actions independently.

┌─────────────────────────────────────────────────────────────┐
│                     RISK MANAGER                            │
│                                                             │
│  ┌─────────────────┐  ┌─────────────────┐                  │
│  │ Session Timer    │  │ Heartbeat       │                  │
│  │ Monitor          │  │ Manager         │                  │
│  │                  │  │                  │                  │
│  │ Force exit at    │  │ REST: 5s         │                  │
│  │ T-20s            │  │ CLOB WS: 10s    │                  │
│  │                  │  │ RTDS WS: 5s     │                  │
│  └────────┬─────────┘  └────────┬─────────┘                │
│           │                     │                           │
│  ┌────────┴─────────┐  ┌───────┴──────────┐                │
│  │ Loss Limit       │  │ Connection       │                │
│  │ Monitor          │  │ Health Monitor   │                │
│  │                  │  │                  │                  │
│  │ Session loss     │  │ Data staleness   │                │
│  │ Hourly loss      │  │ WS reconnection  │                │
│  │ Consecutive loss │  │ API availability │                │
│  └────────┬─────────┘  └────────┬─────────┘                │
│           │                     │                           │
│  ┌────────┴─────────┐  ┌───────┴──────────┐                │
│  │ Position          │  │ Circuit Breaker  │                │
│  │ Validator         │  │                  │                │
│  │                  │  │ Emergency halt   │                │
│  │ Size limits      │  │ Global kill      │                │
│  │ Exposure check   │  │ switch           │                │
│  │ Balance verify   │  │                  │                │
│  └──────────────────┘  └──────────────────┘                │
│                                                             │
│  All monitors can trigger:                                  │
│  → Force close position                                     │
│  → Cancel all orders                                        │
│  → Halt trading                                             │
│  → Log alerts                                               │
└─────────────────────────────────────────────────────────────┘
```

---

## 7.2 Session Timer Monitor

The highest-priority safety system. Guarantees no tokens are held at session end.

```
SESSION_TIMER_001: Implementation

async def session_timer_monitor(
    session: SessionInfo,
    trade_executor: TradeExecutor,
    snapshot: MarketDataSnapshot
):
    """
    Runs continuously during ACTIVE session state.
    Triggers force exit at T-20 seconds.
    Cannot be overridden by any other component.
    """
    
    FORCE_EXIT_DEADLINE = 20   # seconds before session end
    WARNING_THRESHOLD = 60     # seconds — warn that time is running low
    NO_NEW_TRADES_THRESHOLD = 30  # seconds — block new BUY orders
    
    while True:
        await asyncio.sleep(0.5)  # Check every 500ms for precision
        
        remaining = session.time_remaining
        
        if remaining <= 0:
            # Session has ended
            if trade_executor.current_position is not None:
                LOG CRITICAL: "SESSION ENDED WITH OPEN POSITION"
                LOG CRITICAL: f"Position: {trade_executor.current_position.direction}"
                LOG CRITICAL: f"Shares: {trade_executor.current_position.entry_size}"
                # Nothing we can do now — position outcome depends on resolution
            break
        
        if remaining <= FORCE_EXIT_DEADLINE:
            if trade_executor.current_position is not None:
                LOG: f"=== FORCE EXIT TRIGGERED === {remaining:.1f}s remaining"
                
                # Step 1: Cancel all open orders immediately
                await trade_executor.cancel_all_session_orders(session)
                
                # Step 2: Force exit position
                result = await trade_executor.force_exit_position(session, snapshot)
                
                if result:
                    LOG: f"Force exit completed. P&L: ${result.net_pnl:.2f}"
                else:
                    LOG CRITICAL: "Force exit returned no result"
                
                # Step 3: Verify (LIVE mode)
                if trade_executor.mode == "live":
                    await verify_zero_token_balance(session, trade_executor.client)
            
            break  # Exit monitor — session is ending
        
        if remaining <= NO_NEW_TRADES_THRESHOLD:
            # Signal to strategy loop: no new BUY orders allowed
            session._no_new_trades = True
            
            if not hasattr(session, '_no_trade_logged'):
                LOG: f"No new trades allowed — {remaining:.0f}s remaining"
                session._no_trade_logged = True
        
        if remaining <= WARNING_THRESHOLD:
            if not hasattr(session, '_warning_logged'):
                LOG: f"Session ending soon — {remaining:.0f}s remaining"
                session._warning_logged = True


SESSION_TIMER_002: Zero Balance Verification (LIVE mode)

async def verify_zero_token_balance(session, client):
    """
    After force exit, verify we hold no tokens.
    Called only in LIVE mode.
    """
    await asyncio.sleep(2)  # Wait for settlement
    
    tokens_to_check = [
        (session.up_token_id, "UP"),
        (session.down_token_id, "DOWN")
    ]
    
    for token_id, label in tokens_to_check:
        try:
            balance = client.get_balance_allowance(
                params={
                    "asset_type": "CONDITIONAL",
                    "token_id": token_id
                }
            )
            
            # balance response contains available amount
            amount = float(balance.get("balance", 0))
            
            if amount > 0:
                LOG CRITICAL: f"STILL HOLDING {amount} {label} tokens after force exit!"
                LOG CRITICAL: f"Token ID: {token_id}"
                LOG CRITICAL: "Attempting emergency sell..."
                
                # One final emergency attempt
                # This may fail if session is already closed
                try:
                    emergency_response = client.create_and_post_market_order(
                        order_args={
                            "tokenID": token_id,
                            "price": 0.01,  # Accept any price
                            "size": amount,
                        },
                        options={
                            "tickSize": session.tick_size,
                            "negRisk": session.neg_risk,
                        },
                        orderType="FAK"
                    )
                    LOG: f"Emergency sell response: {emergency_response}"
                except Exception as e:
                    LOG CRITICAL: f"Emergency sell failed: {e}"
            else:
                LOG: f"Verified: zero {label} token balance"
        
        except Exception as e:
            LOG ERROR: f"Balance check failed for {label}: {e}"
```

---

## 7.3 Heartbeat Manager

Manages all three independent heartbeat systems.

```
HEARTBEAT_MGR_001: REST API Heartbeat (LIVE mode only)

class RestApiHeartbeat:
    """
    Maintains CLOB REST API heartbeat to protect open orders.
    If heartbeat lapses: ALL open orders are cancelled by the exchange.
    """
    
    def __init__(self, client: ClobClient):
        self.client = client
        self.current_heartbeat_id = ""  # Start with empty string
        self.is_active = False
        self.last_success_time = None
        self.consecutive_failures = 0
    
    async def start(self):
        """Start heartbeat loop. Call this when bot enters LIVE mode."""
        self.is_active = True
        LOG: "REST API heartbeat started"
        
        while self.is_active:
            try:
                response = self.client.post_heartbeat(self.current_heartbeat_id)
                
                # Extract new heartbeat_id from response
                new_id = response.get("heartbeat_id")
                if new_id:
                    self.current_heartbeat_id = new_id
                
                self.last_success_time = datetime.utcnow()
                self.consecutive_failures = 0
                
            except Exception as e:
                self.consecutive_failures += 1
                LOG WARNING: f"Heartbeat failed ({self.consecutive_failures}): {e}"
                
                if self.consecutive_failures >= 3:
                    LOG ERROR: "Heartbeat failed 3+ times — orders may be cancelled"
                    # Try to recover with empty string (reset)
                    self.current_heartbeat_id = ""
            
            await asyncio.sleep(5)  # Every 5 seconds
    
    async def stop(self):
        """Stop heartbeat loop."""
        self.is_active = False
        LOG: "REST API heartbeat stopped"
    
    @property
    def is_healthy(self) -> bool:
        if self.last_success_time is None:
            return False
        age = (datetime.utcnow() - self.last_success_time).total_seconds()
        return age < 10  # Healthy if last success within 10s


HEARTBEAT_MGR_002: WebSocket Heartbeats

  WebSocket heartbeats are handled within each WS connection manager
  (see PART 4). The Risk Manager monitors their health status:
  
  async def check_ws_heartbeat_health(ws_connections: dict):
      """
      Periodically verify all WebSocket connections are alive.
      Called every 15 seconds.
      """
      for name, ws_info in ws_connections.items():
          last_msg_age = (datetime.utcnow() - ws_info.last_message_time).total_seconds()
          
          if last_msg_age > 30:
              LOG WARNING: f"[{name}] No message for {last_msg_age:.0f}s — may be disconnected"
          
          if last_msg_age > 60:
              LOG ERROR: f"[{name}] No message for {last_msg_age:.0f}s — connection likely dead"
              # Trigger reconnection
              ws_info.trigger_reconnect()


HEARTBEAT_MGR_003: Heartbeat Health Summary

  The Risk Manager maintains a unified health view:
  
  @dataclass
  class HeartbeatHealth:
      rest_api_healthy: bool
      rtds_ws_connected: bool
      market_ws_connected: bool
      user_ws_connected: bool  # LIVE mode only
      
      @property
      def all_healthy(self) -> bool:
          return all([
              self.rest_api_healthy,
              self.rtds_ws_connected,
              self.market_ws_connected
          ])
      
      @property
      def trading_safe(self) -> bool:
          """Minimum connections needed for safe trading"""
          return self.rtds_ws_connected and self.market_ws_connected
```

---

## 7.4 Loss Limit Monitor

Tracks cumulative losses and enforces loss limits at session, hourly, and daily levels.

```
LOSS_LIMIT_001: Session Loss Tracking

class LossLimitMonitor:
    def __init__(self, config: BotConfig):
        self.config = config
        
        # Session tracking
        self.session_start_balance: float = 0
        self.session_pnl: float = 0
        self.session_trade_count: int = 0
        
        # Hourly tracking
        self.hourly_pnl_window: deque = deque()  # (timestamp, pnl) tuples
        
        # Consecutive loss tracking
        self.consecutive_losses: int = 0
        self.last_trade_was_loss: bool = False
        
        # State
        self.session_loss_limit_hit: bool = False
        self.hourly_loss_limit_hit: bool = False
        self.consecutive_loss_cooldown: bool = False
    
    def on_session_start(self, current_balance: float):
        """Called when a new trading session begins."""
        self.session_start_balance = current_balance
        self.session_pnl = 0
        self.session_trade_count = 0
        self.session_loss_limit_hit = False
    
    def on_trade_closed(self, closed_position: ClosedPosition):
        """Called when any trade is closed."""
        self.session_pnl += closed_position.net_pnl
        self.session_trade_count += 1
        
        # Update hourly window
        self.hourly_pnl_window.append((datetime.utcnow(), closed_position.net_pnl))
        self._clean_hourly_window()
        
        # Update consecutive loss counter
        if closed_position.net_pnl < 0:
            self.consecutive_losses += 1
            self.last_trade_was_loss = True
        else:
            self.consecutive_losses = 0
            self.last_trade_was_loss = False
        
        # Check all limits
        self._check_limits()
    
    def _clean_hourly_window(self):
        """Remove entries older than 1 hour."""
        cutoff = datetime.utcnow() - timedelta(hours=1)
        while self.hourly_pnl_window and self.hourly_pnl_window[0][0] < cutoff:
            self.hourly_pnl_window.popleft()
    
    def _check_limits(self):
        """Evaluate all loss limit conditions."""
        
        # Session loss limit
        session_loss_threshold = -(self.config.max_session_loss_pct * self.session_start_balance)
        if self.session_pnl <= session_loss_threshold:
            self.session_loss_limit_hit = True
            LOG WARNING: f"SESSION LOSS LIMIT HIT: ${self.session_pnl:.2f} "
                         f"(threshold: ${session_loss_threshold:.2f})"
        
        # Hourly loss limit
        hourly_pnl = sum(pnl for _, pnl in self.hourly_pnl_window)
        hourly_loss_threshold = -(self.config.max_hourly_loss_pct * self.config.starting_balance)
        if hourly_pnl <= hourly_loss_threshold:
            self.hourly_loss_limit_hit = True
            LOG ERROR: f"HOURLY LOSS LIMIT HIT: ${hourly_pnl:.2f} "
                       f"(threshold: ${hourly_loss_threshold:.2f})"
        
        # Consecutive loss cooldown
        if self.consecutive_losses >= 5:
            self.consecutive_loss_cooldown = True
            LOG WARNING: f"CONSECUTIVE LOSS COOLDOWN: {self.consecutive_losses} losses in a row"
        elif self.consecutive_losses < 3:
            self.consecutive_loss_cooldown = False
    
    @property
    def is_trading_allowed(self) -> bool:
        """Master check — can the bot open new positions?"""
        if self.session_loss_limit_hit:
            return False
        if self.hourly_loss_limit_hit:
            return False
        if self.consecutive_loss_cooldown:
            return False
        return True
    
    @property
    def size_multiplier(self) -> float:
        """
        Returns a multiplier (0.0 to 1.0) to reduce position size
        based on recent performance.
        """
        if self.consecutive_losses >= 5:
            return 0.0  # No trading
        if self.consecutive_losses >= 3:
            return 0.5  # Half size
        if self.consecutive_losses >= 2:
            return 0.75  # 75% size
        return 1.0  # Full size
    
    @property
    def hourly_pnl(self) -> float:
        return sum(pnl for _, pnl in self.hourly_pnl_window)
    
    def get_status_report(self) -> dict:
        return {
            "session_pnl": self.session_pnl,
            "hourly_pnl": self.hourly_pnl,
            "consecutive_losses": self.consecutive_losses,
            "session_trades": self.session_trade_count,
            "session_loss_limit_hit": self.session_loss_limit_hit,
            "hourly_loss_limit_hit": self.hourly_loss_limit_hit,
            "consecutive_loss_cooldown": self.consecutive_loss_cooldown,
            "trading_allowed": self.is_trading_allowed,
            "size_multiplier": self.size_multiplier
        }
```

---

## 7.5 Connection Health Monitor

```
CONNECTION_HEALTH_001: Unified Connection Monitoring

class ConnectionHealthMonitor:
    def __init__(self):
        self.ws_states = {
            "rtds": WebSocketState("RTDS"),
            "market": WebSocketState("Market Channel"),
            "user": WebSocketState("User Channel"),
        }
        self.api_reachable: bool = True
        self.last_api_check: Optional[datetime] = None
    
    def on_ws_message(self, channel: str):
        """Called by WS handlers whenever any message is received."""
        self.ws_states[channel].last_message_time = datetime.utcnow()
        self.ws_states[channel].message_count += 1
    
    def on_ws_connect(self, channel: str):
        self.ws_states[channel].connected = True
        self.ws_states[channel].reconnection_count += 1
        self.ws_states[channel].connected_since = datetime.utcnow()
        LOG: f"[{channel}] Connected (reconnection #{self.ws_states[channel].reconnection_count})"
    
    def on_ws_disconnect(self, channel: str):
        self.ws_states[channel].connected = False
        LOG WARNING: f"[{channel}] Disconnected"
    
    async def periodic_health_check(self):
        """Run every 15 seconds to assess overall connection health."""
        while True:
            await asyncio.sleep(15)
            
            for name, state in self.ws_states.items():
                if not state.connected:
                    LOG WARNING: f"[{name}] NOT CONNECTED"
                    continue
                
                age = state.seconds_since_last_message
                
                if age > 30:
                    LOG ERROR: f"[{name}] No data for {age:.0f}s — CRITICAL STALE"
                elif age > 10:
                    LOG WARNING: f"[{name}] No data for {age:.0f}s — STALE"
            
            # Check API reachability (LIVE mode)
            # Simple health check
            try:
                response = requests.get(
                    "https://clob.polymarket.com/ok",
                    timeout=5
                )
                self.api_reachable = response.status_code == 200
                self.last_api_check = datetime.utcnow()
            except Exception:
                self.api_reachable = False
                LOG WARNING: "CLOB API health check failed"
    
    @property
    def is_price_data_available(self) -> bool:
        """Can we get BTC price data?"""
        rtds = self.ws_states["rtds"]
        return rtds.connected and rtds.seconds_since_last_message < 10
    
    @property
    def is_orderbook_available(self) -> bool:
        """Can we get order book data?"""
        market = self.ws_states["market"]
        return market.connected and market.seconds_since_last_message < 15
    
    @property
    def is_safe_to_trade(self) -> bool:
        """Minimum requirements met for trading."""
        return self.is_price_data_available and self.is_orderbook_available


@dataclass
class WebSocketState:
    name: str
    connected: bool = False
    connected_since: Optional[datetime] = None
    last_message_time: Optional[datetime] = None
    message_count: int = 0
    reconnection_count: int = 0
    
    @property
    def seconds_since_last_message(self) -> float:
        if self.last_message_time is None:
            return float('inf')
        return (datetime.utcnow() - self.last_message_time).total_seconds()
```

---

## 7.6 Position Validator

Validates every trade decision against hard limits before execution.

```
POSITION_VALIDATOR_001: Pre-Execution Validation

class PositionValidator:
    def __init__(self, config: BotConfig, loss_monitor: LossLimitMonitor):
        self.config = config
        self.loss_monitor = loss_monitor
    
    def validate_buy(
        self,
        decision: TradeDecision,
        session: SessionInfo,
        snapshot: MarketDataSnapshot,
        current_position: Optional[Position],
        available_balance: float
    ) -> Tuple[bool, str, TradeDecision]:
        """
        Validates a BUY decision. Returns (approved, reason, modified_decision).
        May modify the decision (reduce size, etc.) rather than reject outright.
        """
        modified = copy.copy(decision)
        
        # Check 1: No duplicate positions
        if current_position is not None:
            return False, "Position already open", modified
        
        # Check 2: Loss limits
        if not self.loss_monitor.is_trading_allowed:
            return False, f"Trading halted: {self._loss_reason()}", modified
        
        # Check 3: Time remaining
        if session.time_remaining < 30:
            return False, f"Too little time remaining ({session.time_remaining:.0f}s)", modified
        
        # Check 4: Data quality
        if snapshot.is_data_stale:
            return False, "Price data is stale", modified
        if snapshot.chainlink_price is None:
            return False, "No Chainlink price", modified
        
        # Check 5: Market state
        if not session.accepting_orders:
            return False, "Market not accepting orders", modified
        
        # Check 6: Order book availability
        if decision.direction == "UP":
            best_ask = snapshot.up_best_ask
            ask_depth = snapshot.up_book_depth_ask
            best_bid = snapshot.up_best_bid
            spread = snapshot.up_spread
        else:
            best_ask = snapshot.down_best_ask
            ask_depth = snapshot.down_book_depth_ask
            best_bid = snapshot.down_best_bid
            spread = snapshot.down_spread
        
        if best_ask is None or best_bid is None:
            return False, "No order book liquidity", modified
        
        # Check 7: Spread limit
        if spread is not None and spread > 0.10:
            return False, f"Spread too wide: ${spread:.2f}", modified
        
        # Check 8: Apply position size cap
        max_pct = self.config.max_position_pct
        if modified.size_pct > max_pct:
            modified.size_pct = max_pct
            modified.was_overridden = True
            modified.override_reason += f"Size capped at {max_pct*100:.0f}%. "
        
        # Check 9: Apply loss-based size reduction
        size_mult = self.loss_monitor.size_multiplier
        if size_mult < 1.0:
            modified.size_pct *= size_mult
            modified.was_overridden = True
            modified.override_reason += f"Size reduced by {(1-size_mult)*100:.0f}% (loss recovery). "
        
        # Check 10: Apply confidence-based reduction
        if modified.confidence == "LOW":
            modified.size_pct = min(modified.size_pct, max_pct * 0.3)
            if modified.was_overridden is False:
                modified.was_overridden = True
                modified.override_reason += "Low confidence size limit. "
        elif modified.confidence == "MEDIUM":
            modified.size_pct = min(modified.size_pct, max_pct * 0.7)
        
        # Check 11: Calculate actual order size and validate
        dollar_amount = available_balance * modified.size_pct
        shares = math.floor(dollar_amount / best_ask)
        
        if shares < session.min_order_size:
            return False, f"Calculated size ({shares}) below minimum ({session.min_order_size})", modified
        
        # Check 12: Liquidity check
        if shares > ask_depth * 0.5:
            # Order is >50% of available liquidity
            adjusted_shares = math.floor(ask_depth * 0.3)
            if adjusted_shares < session.min_order_size:
                return False, "Insufficient liquidity for minimum order", modified
            adjusted_pct = (adjusted_shares * best_ask) / available_balance
            modified.size_pct = adjusted_pct
            modified.was_overridden = True
            modified.override_reason += "Size reduced for liquidity. "
        
        # Check 13: Minimum profit potential
        if modified.take_profit_price is not None:
            entry_est = best_ask
            exit_est = modified.take_profit_price
            entry_fee_pct = self._fee_pct(entry_est)
            exit_fee_pct = self._fee_pct(exit_est)
            gross_profit_pct = (exit_est - entry_est) / entry_est
            net_profit_pct = gross_profit_pct - entry_fee_pct - exit_fee_pct
            
            if net_profit_pct < 0.01:
                return False, f"Net profit too low after fees ({net_profit_pct:.2%})", modified
        
        # All checks passed
        return True, "Approved", modified
    
    def _fee_pct(self, price: float) -> float:
        """Calculate effective fee percentage at a given price."""
        return price * 0.25 * (price * (1 - price)) ** 2
    
    def _loss_reason(self) -> str:
        if self.loss_monitor.session_loss_limit_hit:
            return "session loss limit"
        if self.loss_monitor.hourly_loss_limit_hit:
            return "hourly loss limit"
        if self.loss_monitor.consecutive_loss_cooldown:
            return f"consecutive loss cooldown ({self.loss_monitor.consecutive_losses})"
        return "unknown"
```

---

## 7.7 Circuit Breaker

Emergency stop mechanism for catastrophic scenarios.

```
CIRCUIT_BREAKER_001: Implementation

class CircuitBreaker:
    """
    Emergency stop mechanism. When tripped, ALL trading stops immediately.
    Requires manual reset or cooldown period to resume.
    """
    
    def __init__(self, config: BotConfig):
        self.config = config
        self.is_tripped: bool = False
        self.trip_reason: str = ""
        self.trip_time: Optional[datetime] = None
        self.cooldown_minutes: int = 30  # Auto-reset after 30 minutes
    
    def trip(self, reason: str):
        """Trip the circuit breaker — stop all trading."""
        self.is_tripped = True
        self.trip_reason = reason
        self.trip_time = datetime.utcnow()
        
        LOG CRITICAL: f"=== CIRCUIT BREAKER TRIPPED ==="
        LOG CRITICAL: f"Reason: {reason}"
        LOG CRITICAL: f"All trading halted. Cooldown: {self.cooldown_minutes} minutes"
        LOG CRITICAL: f"Manual reset available via bot command."
    
    def check_auto_reset(self):
        """Check if cooldown period has elapsed."""
        if not self.is_tripped:
            return
        
        if self.trip_time is None:
            return
        
        elapsed = (datetime.utcnow() - self.trip_time).total_seconds() / 60
        if elapsed >= self.cooldown_minutes:
            LOG: f"Circuit breaker auto-resetting after {self.cooldown_minutes}min cooldown"
            self.reset()
    
    def reset(self):
        """Manually reset the circuit breaker."""
        self.is_tripped = False
        self.trip_reason = ""
        self.trip_time = None
        LOG: "Circuit breaker reset — trading can resume"
    
    @property
    def is_trading_allowed(self) -> bool:
        self.check_auto_reset()
        return not self.is_tripped


CIRCUIT_BREAKER_002: Trip Conditions

  The circuit breaker is tripped automatically by these conditions:
  
  Condition 1: Hourly loss limit exceeded
    if hourly_pnl < -(config.max_hourly_loss_pct * starting_balance):
      circuit_breaker.trip("Hourly loss limit exceeded")
  
  Condition 2: Force exit failure
    if force_exit fails and tokens are stuck:
      circuit_breaker.trip("Force exit failed — tokens stuck at session end")
  
  Condition 3: Critical API error
    if wallet is banned or in closed-only mode:
      circuit_breaker.trip("Account restricted — banned or closed-only")
  
  Condition 4: Authentication failure
    if persistent 401 errors (3+ consecutive):
      circuit_breaker.trip("Authentication failure — credentials may be invalid")
  
  Condition 5: Balance anomaly
    if balance drops by more than 50% unexpectedly:
      circuit_breaker.trip("Unexpected balance drop — possible security issue")
  
  Condition 6: Exchange shutdown
    if 503 "Trading is currently disabled":
      circuit_breaker.trip("Exchange trading disabled")
  
  Condition 7: Multiple consecutive force exit failures
    if 3 consecutive sessions end with failed force exits:
      circuit_breaker.trip("Repeated force exit failures — system issue")
```

---

## 7.8 Matching Engine Restart Handler

```
MATCHING_ENGINE_001: Scheduled Restart Handling

class MatchingEngineMonitor:
    """
    Handles the weekly Tuesday 7:00 AM ET matching engine restart.
    Also handles unscheduled restarts detected via HTTP 425.
    """
    
    RESTART_DAY = 1        # Tuesday (0=Monday in Python)
    RESTART_HOUR_UTC = 11  # 7:00 AM ET = 11:00 or 12:00 UTC depending on DST
    RESTART_DURATION = 120 # Expected duration in seconds (with buffer)
    
    def __init__(self):
        self.is_restart_active: bool = False
        self.restart_detected_at: Optional[datetime] = None
        self.consecutive_425_count: int = 0
    
    def is_scheduled_restart_window(self) -> bool:
        """Check if we're in the scheduled restart window."""
        now = datetime.utcnow()
        if now.weekday() != self.RESTART_DAY:
            return False
        
        # Check if within the restart hour (with 30min buffer on each side)
        restart_start = now.replace(hour=self.RESTART_HOUR_UTC, minute=0, second=0) - timedelta(minutes=30)
        restart_end = now.replace(hour=self.RESTART_HOUR_UTC, minute=0, second=0) + timedelta(minutes=30)
        
        return restart_start <= now <= restart_end
    
    def on_http_425(self):
        """Called when any API request returns HTTP 425."""
        self.consecutive_425_count += 1
        
        if not self.is_restart_active:
            self.is_restart_active = True
            self.restart_detected_at = datetime.utcnow()
            LOG WARNING: "Matching engine restart detected (HTTP 425)"
            
            if self.is_scheduled_restart_window():
                LOG: "This appears to be the scheduled Tuesday restart"
            else:
                LOG WARNING: "UNSCHEDULED matching engine restart"
    
    def on_successful_request(self):
        """Called when API request succeeds after 425s."""
        if self.is_restart_active:
            duration = (datetime.utcnow() - self.restart_detected_at).total_seconds()
            LOG: f"Matching engine back online after {duration:.0f}s"
            self.is_restart_active = False
            self.restart_detected_at = None
            self.consecutive_425_count = 0
    
    def should_avoid_trading(self) -> bool:
        """
        Returns True if bot should avoid opening new positions
        because a restart is imminent or active.
        """
        if self.is_restart_active:
            return True
        
        # Avoid trading 5 minutes before scheduled restart
        if self.is_scheduled_restart_window():
            LOG: "In scheduled restart window — avoiding new trades"
            return True
        
        return False
```

---

## 7.9 Unified Risk Manager

Brings all components together into a single interface.

```python
RISK_MANAGER_CLASS:

class RiskManager:
    def __init__(self, config: BotConfig, client: Optional[ClobClient] = None):
        self.config = config
        self.mode = config.mode
        
        self.loss_monitor = LossLimitMonitor(config)
        self.connection_health = ConnectionHealthMonitor()
        self.circuit_breaker = CircuitBreaker(config)
        self.position_validator = PositionValidator(config, self.loss_monitor)
        self.matching_engine = MatchingEngineMonitor()
        
        # Heartbeat manager (LIVE mode only)
        self.heartbeat: Optional[RestApiHeartbeat] = None
        if self.mode == "live" and client:
            self.heartbeat = RestApiHeartbeat(client)
    
    # === Master Trading Permission ===
    
    def can_trade(self) -> Tuple[bool, str]:
        """
        Master check — called before any trade execution.
        Returns (allowed: bool, reason: str)
        """
        if self.circuit_breaker.is_tripped:
            return False, f"Circuit breaker tripped: {self.circuit_breaker.trip_reason}"
        
        if not self.loss_monitor.is_trading_allowed:
            return False, "Loss limit exceeded"
        
        if not self.connection_health.is_safe_to_trade:
            return False, "Insufficient data connections"
        
        if self.matching_engine.should_avoid_trading():
            return False, "Matching engine restart window"
        
        return True, "Trading allowed"
    
    # === Decision Validation ===
    
    def validate_decision(
        self,
        decision: TradeDecision,
        session: SessionInfo,
        snapshot: MarketDataSnapshot,
        current_position: Optional[Position],
        available_balance: float
    ) -> Tuple[bool, str, TradeDecision]:
        """
        Validate and potentially modify a trade decision.
        Called after AI response parsing, before execution.
        """
        # First check master permission
        can, reason = self.can_trade()
        if not can and decision.action == "BUY":
            return False, reason, decision
        
        if decision.action == "BUY":
            return self.position_validator.validate_buy(
                decision, session, snapshot, current_position, available_balance
            )
        
        if decision.action == "SELL":
            if current_position is None:
                return False, "No position to sell", decision
            return True, "Sell approved", decision
        
        if decision.action == "HOLD":
            return True, "Hold acknowledged", decision
        
        return False, f"Unknown action: {decision.action}", decision
    
    # === Event Handlers ===
    
    def on_trade_closed(self, closed_position: ClosedPosition):
        """Called by Trade Executor when any position is closed."""
        self.loss_monitor.on_trade_closed(closed_position)
    
    def on_session_start(self, current_balance: float):
        """Called when a new trading session begins."""
        self.loss_monitor.on_session_start(current_balance)
    
    def on_http_error(self, status_code: int, error_message: str):
        """Called on any HTTP error from the CLOB API."""
        if status_code == 425:
            self.matching_engine.on_http_425()
        elif status_code == 503:
            if "disabled" in error_message.lower():
                self.circuit_breaker.trip("Exchange trading disabled (503)")
        elif status_code == 401:
            LOG ERROR: f"Authentication error: {error_message}"
            # Don't trip immediately — may be transient
    
    def on_force_exit_failure(self):
        """Called when force exit fails."""
        self.circuit_breaker.trip("Force exit failed")
    
    # === Async Tasks ===
    
    async def start_background_tasks(self):
        """Start all background monitoring tasks."""
        tasks = [
            asyncio.create_task(self.connection_health.periodic_health_check()),
        ]
        
        if self.heartbeat:
            tasks.append(asyncio.create_task(self.heartbeat.start()))
        
        return tasks
    
    async def stop_background_tasks(self):
        """Stop all background monitoring tasks."""
        if self.heartbeat:
            await self.heartbeat.stop()
    
    # === Status Report ===
    
    def get_full_status(self) -> dict:
        """Complete risk management status for logging/display."""
        return {
            "can_trade": self.can_trade()[0],
            "can_trade_reason": self.can_trade()[1],
            "circuit_breaker": {
                "tripped": self.circuit_breaker.is_tripped,
                "reason": self.circuit_breaker.trip_reason
            },
            "loss_limits": self.loss_monitor.get_status_report(),
            "connections": {
                "price_data": self.connection_health.is_price_data_available,
                "orderbook": self.connection_health.is_orderbook_available,
                "api": self.connection_health.api_reachable
            },
            "matching_engine": {
                "restart_active": self.matching_engine.is_restart_active,
                "in_restart_window": self.matching_engine.is_scheduled_restart_window()
            },
            "heartbeat": {
                "healthy": self.heartbeat.is_healthy if self.heartbeat else "N/A (demo)"
            }
        }
```

---

## 7.10 Implementation Checklist

```
IMPLEMENTATION_CHECKLIST_PART_7:

□ Session Timer Monitor
  □ 500ms precision timer loop
  □ Force exit trigger at T-20s
  □ No-new-trades flag at T-30s
  □ Warning log at T-60s
  □ Cancel all orders before force exit
  □ Post-exit zero balance verification (LIVE mode)
  □ Critical logging if session ends with open position

□ Heartbeat Manager
  □ REST API heartbeat loop (5s interval, LIVE mode only)
  □ Heartbeat ID chaining (use response ID for next request)
  □ Heartbeat failure recovery (reset to empty string)
  □ Health status tracking (last success time)
  □ WebSocket heartbeat health monitoring

□ Loss Limit Monitor
  □ Session P&L tracking
  □ Hourly P&L tracking (1-hour sliding window)
  □ Consecutive loss counter
  □ Session loss limit check (default 5%)
  □ Hourly loss limit check (default 15%)
  □ Consecutive loss cooldown (5+ losses)
  □ Size multiplier based on recent performance
  □ Trade-closed event handler
  □ Session-start reset

□ Connection Health Monitor
  □ Per-channel WebSocket state tracking
  □ Message recency tracking
  □ Staleness detection (10s warning, 30s critical)
  □ Periodic health check (every 15s)
  □ API reachability check
  □ is_safe_to_trade composite check

□ Position Validator
  □ 13-point validation checklist for BUY decisions
  □ Position size capping
  □ Confidence-based size reduction
  □ Loss-recovery size reduction
  □ Liquidity check
  □ Spread check
  □ Minimum profit potential check
  □ Time remaining check

□ Circuit Breaker
  □ Manual trip and reset
  □ Auto-reset after cooldown (30 minutes)
  □ 7 automatic trip conditions
  □ Critical logging on trip
  □ is_trading_allowed property

□ Matching Engine Monitor
  □ Scheduled restart detection (Tuesday 7 AM ET)
  □ HTTP 425 detection and tracking
  □ Recovery detection on successful request
  □ Pre-restart trading avoidance (5 min buffer)

□ Unified RiskManager class
  □ Master can_trade() check
  □ Decision validation pipeline
  □ Event handler registration
  □ Background task management
  □ Full status report generation
```