# PART 9: Reporting & Performance Tracking

This part covers how the bot tracks, calculates, stores, and displays all performance metrics — from individual trade records to cumulative daily/weekly statistics. The Reporter is the bot's memory and accountability system. The AI agent coding this module should reference PART 6 (ClosedPosition model) and PART 7 (LossLimitMonitor) for data sources.

---

## 9.1 Reporter Overview

```
REPORTER ARCHITECTURE:

  ┌──────────────────────────────────────────────────────────┐
  │                      REPORTER                            │
  │                                                          │
  │  ┌─────────────────┐                                     │
  │  │ Trade Logger     │ ← Every closed position             │
  │  │                  │ ← Every AI decision                 │
  │  │ Writes JSONL     │ ← Every risk event                  │
  │  │ per session      │                                     │
  │  └────────┬─────────┘                                     │
  │           │                                               │
  │  ┌────────▼─────────┐                                     │
  │  │ Session Report    │ ← Generated at end of each session │
  │  │                  │                                     │
  │  │ P&L summary      │                                     │
  │  │ Trade details     │                                     │
  │  │ AI performance    │                                     │
  │  └────────┬─────────┘                                     │
  │           │                                               │
  │  ┌────────▼─────────┐                                     │
  │  │ Cumulative Stats  │ ← Running totals across sessions   │
  │  │                  │                                     │
  │  │ Daily P&L        │                                     │
  │  │ Win rate         │                                     │
  │  │ Drawdown         │                                     │
  │  │ Sharpe estimate  │                                     │
  │  └────────┬─────────┘                                     │
  │           │                                               │
  │  ┌────────▼─────────┐                                     │
  │  │ Console Display   │ ← Real-time terminal output        │
  │  │                  │                                     │
  │  │ Live dashboard   │                                     │
  │  │ Session summary  │                                     │
  │  │ Hourly report    │                                     │
  │  └──────────────────┘                                     │
  │                                                          │
  └──────────────────────────────────────────────────────────┘
```

---

## 9.2 Trade Record Storage

### 9.2.1 Trade Log Format

```
TRADE_LOG_001: Per-Session Trade Log

File: logs/sessions/{YYYY-MM-DD}/{session_condition_id}_trades.jsonl
Format: JSON Lines (one JSON object per line)
Created: when first trade occurs in session
Appended: on every trade close and AI decision

Each line is one of:
  - TRADE_RECORD: a completed (closed) trade
  - AI_DECISION: an AI decision (including HOLDs)
  - RISK_EVENT: a risk manager intervention
  - SESSION_SUMMARY: final session summary (last line)


TRADE_LOG_002: Trade Record Schema

{
  "type": "TRADE_RECORD",
  "timestamp": "2025-07-28T14:07:23.456Z",
  "session": {
    "condition_id": "0xabc...",
    "strike_price": 67234.50,
    "start_time": "2025-07-28T14:05:00Z",
    "end_time": "2025-07-28T14:10:00Z"
  },
  "trade": {
    "direction": "UP",
    "entry_price": 0.35,
    "entry_size": 22,
    "entry_cost": 7.70,
    "entry_fee": 0.08,
    "entry_time": "2025-07-28T14:06:12.100Z",
    "exit_price": 0.42,
    "exit_size": 22,
    "exit_revenue": 9.24,
    "exit_fee": 0.09,
    "exit_time": "2025-07-28T14:07:23.456Z",
    "exit_reason": "take_profit",
    "hold_duration_seconds": 71.4,
    "was_demo": true
  },
  "pnl": {
    "gross_profit": 1.54,
    "total_fees": 0.17,
    "net_pnl": 1.37,
    "net_pnl_pct": 0.1779,
    "net_pnl_bps": 1779
  },
  "context": {
    "btc_price_at_entry": 66920.30,
    "btc_price_at_exit": 66960.10,
    "balance_before": 100.00,
    "balance_after": 101.37,
    "session_pnl_running": 1.37,
    "daily_pnl_running": 8.45
  }
}


TRADE_LOG_003: AI Decision Record Schema

{
  "type": "AI_DECISION",
  "timestamp": "2025-07-28T14:06:09.200Z",
  "session_condition_id": "0xabc...",
  "time_remaining_s": 231,
  "snapshot": {
    "chainlink_price": 66920.30,
    "binance_price": 66921.50,
    "strike_price": 67234.50,
    "price_delta": -314.20,
    "momentum_10s": 3.50,
    "momentum_30s": 1.20,
    "up_midpoint": 0.35,
    "down_midpoint": 0.65,
    "up_spread": 0.04,
    "down_spread": 0.03,
    "up_bid_depth": 1500,
    "up_ask_depth": 1200
  },
  "decision": {
    "action": "BUY",
    "direction": "UP",
    "size_pct": 0.08,
    "take_profit_price": 0.42,
    "stop_loss_price": 0.30,
    "max_hold_seconds": 120,
    "confidence": "MEDIUM",
    "order_type": "FOK",
    "reasoning": "BTC momentum positive +3.50/s, Binance leading up by $1.20"
  },
  "validation": {
    "approved": true,
    "was_overridden": false,
    "override_reason": "",
    "final_size_pct": 0.08
  },
  "ai_response_time_ms": 340
}


TRADE_LOG_004: Risk Event Record Schema

{
  "type": "RISK_EVENT",
  "timestamp": "2025-07-28T14:09:40.000Z",
  "session_condition_id": "0xabc...",
  "event": "FORCE_EXIT_TRIGGERED",
  "details": {
    "time_remaining_s": 20,
    "position_direction": "UP",
    "position_size": 22,
    "position_unrealized_pnl": -0.44,
    "exit_result": "success",
    "exit_price": 0.33
  }
}
```

### 9.2.2 Daily Summary File

```
DAILY_SUMMARY_001: Daily Summary File

File: logs/daily/{YYYY-MM-DD}_summary.json
Created: at end of first session each day (or at bot shutdown)
Updated: after every session

{
  "date": "2025-07-28",
  "mode": "demo",
  "starting_balance": 100.00,
  "ending_balance": 108.45,
  "net_pnl": 8.45,
  "net_pnl_pct": 0.0845,
  "total_sessions_active": 45,
  "total_sessions_traded": 28,
  "total_sessions_skipped": 17,
  "total_trades": 32,
  "winning_trades": 22,
  "losing_trades": 8,
  "breakeven_trades": 2,
  "win_rate": 0.7333,
  "average_win": 0.62,
  "average_loss": -0.38,
  "largest_win": 4.20,
  "largest_loss": -2.10,
  "profit_factor": 2.39,
  "total_fees_paid": 3.85,
  "max_drawdown": -3.20,
  "max_drawdown_pct": -0.032,
  "peak_balance": 111.65,
  "trough_balance": 96.80,
  "avg_hold_duration_s": 65.3,
  "avg_trades_per_session": 1.14,
  "risk_events": {
    "force_exits": 2,
    "stop_losses": 5,
    "circuit_breaker_trips": 0,
    "ai_timeouts": 1,
    "data_stale_exits": 0
  },
  "ai_performance": {
    "total_decisions": 450,
    "buy_decisions": 32,
    "sell_decisions": 30,
    "hold_decisions": 388,
    "overridden_decisions": 4,
    "avg_ai_response_ms": 280,
    "ai_timeout_count": 1,
    "ai_parse_error_count": 0
  },
  "hourly_breakdown": [
    {"hour": "14:00", "pnl": 2.30, "trades": 4, "sessions": 6},
    {"hour": "15:00", "pnl": 1.85, "trades": 5, "sessions": 6},
    ...
  ],
  "session_results": [
    {
      "condition_id": "0xabc...",
      "strike_price": 67234.50,
      "start_time": "14:05:00",
      "trades": 1,
      "pnl": 1.37,
      "resolution": "UP",
      "btc_start_price": 67234.50,
      "btc_end_price": 67280.20
    },
    ...
  ]
}
```

---

## 9.3 Cumulative Statistics Tracker

```
CUMULATIVE_STATS_001: Implementation

class CumulativeStats:
    """
    Tracks running statistics across all sessions.
    Updated after every closed trade.
    Persists in memory during bot runtime.
    Written to disk periodically and at shutdown.
    """
    
    def __init__(self, starting_balance: float):
        self.starting_balance = starting_balance
        self.current_balance = starting_balance
        
        # Trade counters
        self.total_trades: int = 0
        self.winning_trades: int = 0
        self.losing_trades: int = 0
        self.breakeven_trades: int = 0
        
        # P&L tracking
        self.total_gross_profit: float = 0.0
        self.total_gross_loss: float = 0.0
        self.total_fees_paid: float = 0.0
        self.total_net_pnl: float = 0.0
        
        # Drawdown tracking
        self.peak_balance: float = starting_balance
        self.trough_balance: float = starting_balance
        self.max_drawdown: float = 0.0
        self.max_drawdown_pct: float = 0.0
        self.current_drawdown: float = 0.0
        
        # Win/loss streaks
        self.current_streak: int = 0  # positive = wins, negative = losses
        self.max_win_streak: int = 0
        self.max_loss_streak: int = 0
        self.consecutive_losses: int = 0
        
        # Session tracking
        self.sessions_active: int = 0
        self.sessions_traded: int = 0
        self.sessions_skipped: int = 0
        
        # Individual trade records
        self.all_wins: List[float] = []
        self.all_losses: List[float] = []
        self.all_hold_durations: List[float] = []
        
        # Timing
        self.bot_start_time: datetime = datetime.utcnow()
        self.last_trade_time: Optional[datetime] = None
        
        # AI tracking
        self.ai_decisions_count: int = 0
        self.ai_buy_count: int = 0
        self.ai_sell_count: int = 0
        self.ai_hold_count: int = 0
        self.ai_override_count: int = 0
        self.ai_response_times: deque = deque(maxlen=1000)
        self.ai_timeout_count: int = 0
        self.ai_parse_error_count: int = 0
    
    def record_trade(self, closed: ClosedPosition, new_balance: float):
        """Record a completed trade and update all statistics."""
        self.total_trades += 1
        self.current_balance = new_balance
        self.last_trade_time = datetime.utcnow()
        
        total_fees = closed.entry_fee + closed.exit_fee
        self.total_fees_paid += total_fees
        self.total_net_pnl += closed.net_pnl
        
        self.all_hold_durations.append(closed.hold_duration_seconds)
        
        if closed.net_pnl > 0.001:
            # Winning trade
            self.winning_trades += 1
            self.total_gross_profit += closed.net_pnl
            self.all_wins.append(closed.net_pnl)
            self.consecutive_losses = 0
            
            if self.current_streak >= 0:
                self.current_streak += 1
            else:
                self.current_streak = 1
            self.max_win_streak = max(self.max_win_streak, self.current_streak)
        
        elif closed.net_pnl < -0.001:
            # Losing trade
            self.losing_trades += 1
            self.total_gross_loss += abs(closed.net_pnl)
            self.all_losses.append(closed.net_pnl)
            self.consecutive_losses += 1
            
            if self.current_streak <= 0:
                self.current_streak -= 1
            else:
                self.current_streak = -1
            self.max_loss_streak = max(self.max_loss_streak, abs(self.current_streak))
        
        else:
            # Breakeven trade
            self.breakeven_trades += 1
        
        # Update drawdown
        if new_balance > self.peak_balance:
            self.peak_balance = new_balance
        
        if new_balance < self.trough_balance:
            self.trough_balance = new_balance
        
        self.current_drawdown = self.peak_balance - new_balance
        if self.current_drawdown > self.max_drawdown:
            self.max_drawdown = self.current_drawdown
            if self.peak_balance > 0:
                self.max_drawdown_pct = self.max_drawdown / self.peak_balance
    
    def record_session(self, had_trades: bool):
        """Record that a session was active."""
        self.sessions_active += 1
        if had_trades:
            self.sessions_traded += 1
        else:
            self.sessions_skipped += 1
    
    def record_ai_decision(self, decision: TradeDecision, response_time_ms: int):
        """Record an AI decision for performance tracking."""
        self.ai_decisions_count += 1
        self.ai_response_times.append(response_time_ms)
        
        if decision.action == "BUY":
            self.ai_buy_count += 1
        elif decision.action == "SELL":
            self.ai_sell_count += 1
        elif decision.action == "HOLD":
            self.ai_hold_count += 1
        
        if decision.was_overridden:
            self.ai_override_count += 1
    
    # === Computed Properties ===
    
    @property
    def win_rate(self) -> float:
        total = self.winning_trades + self.losing_trades
        if total == 0:
            return 0.0
        return self.winning_trades / total
    
    @property
    def average_win(self) -> float:
        if not self.all_wins:
            return 0.0
        return sum(self.all_wins) / len(self.all_wins)
    
    @property
    def average_loss(self) -> float:
        if not self.all_losses:
            return 0.0
        return sum(self.all_losses) / len(self.all_losses)
    
    @property
    def profit_factor(self) -> float:
        if self.total_gross_loss == 0:
            return float('inf') if self.total_gross_profit > 0 else 0.0
        return self.total_gross_profit / self.total_gross_loss
    
    @property
    def expectancy(self) -> float:
        """Expected value per trade in dollars."""
        if self.total_trades == 0:
            return 0.0
        return self.total_net_pnl / self.total_trades
    
    @property
    def avg_hold_duration(self) -> float:
        if not self.all_hold_durations:
            return 0.0
        return sum(self.all_hold_durations) / len(self.all_hold_durations)
    
    @property
    def total_return_pct(self) -> float:
        if self.starting_balance == 0:
            return 0.0
        return (self.current_balance - self.starting_balance) / self.starting_balance
    
    @property
    def runtime_hours(self) -> float:
        return (datetime.utcnow() - self.bot_start_time).total_seconds() / 3600
    
    @property
    def trades_per_hour(self) -> float:
        hours = self.runtime_hours
        if hours == 0:
            return 0.0
        return self.total_trades / hours
    
    @property
    def avg_ai_response_ms(self) -> float:
        if not self.ai_response_times:
            return 0.0
        return sum(self.ai_response_times) / len(self.ai_response_times)
    
    @property
    def pnl_per_hour(self) -> float:
        hours = self.runtime_hours
        if hours == 0:
            return 0.0
        return self.total_net_pnl / hours
```

---

## 9.4 Console Display

### 9.4.1 Real-Time Dashboard

```
CONSOLE_DISPLAY_001: Live Dashboard (Updated Every 5 Seconds During Session)

def print_live_dashboard(
    session: SessionInfo,
    snapshot: MarketDataSnapshot,
    position: Optional[Position],
    stats: CumulativeStats,
    risk_status: dict
):
    """
    Prints a compact live dashboard to terminal.
    Clears previous output and reprints.
    """
    
    output = f"""
╔══════════════════════════════════════════════════════════════╗
║  POLYMARKET BTC 5M BOT — {"DEMO" if mode == "demo" else "LIVE"}                           ║
╠══════════════════════════════════════════════════════════════╣
║  SESSION: Strike ${session.strike_price:,.2f}                         ║
║  Time Remaining: {session.time_remaining:.0f}s                                    ║
║  Status: {"ACTIVE" if session.is_tradeable else "CLOSING"}                                            ║
╠══════════════════════════════════════════════════════════════╣
║  BTC PRICE                                                  ║
║  Chainlink: ${snapshot.chainlink_price:>10,.2f}   Binance: ${snapshot.binance_price:>10,.2f} ║
║  vs Strike: {_delta_str(snapshot.price_delta_from_strike):>+10.2f}   Momentum: {_mom_str(snapshot.price_momentum_10s):>8}/s    ║
╠══════════════════════════════════════════════════════════════╣
║  TOKENS          Bid        Ask      Spread    Depth(B/A)   ║
║  UP:          ${snapshot.up_best_bid:>6.3f}    ${snapshot.up_best_ask:>6.3f}    ${snapshot.up_spread:>5.3f}    {snapshot.up_book_depth_bid:.0f}/{snapshot.up_book_depth_ask:.0f}     ║
║  DOWN:        ${snapshot.down_best_bid:>6.3f}    ${snapshot.down_best_ask:>6.3f}    ${snapshot.down_spread:>5.3f}    {snapshot.down_book_depth_bid:.0f}/{snapshot.down_book_depth_ask:.0f}     ║
╠══════════════════════════════════════════════════════════════╣
║  POSITION: {_position_line(position)}                       ║
╠══════════════════════════════════════════════════════════════╣
║  BALANCE: ${stats.current_balance:>10.2f}   Session P&L: {_pnl_str(session_pnl)}    ║
║  Daily P&L: {_pnl_str(stats.total_net_pnl)}   Win Rate: {stats.win_rate:>5.1%}              ║
║  Trades: {stats.total_trades}   W:{stats.winning_trades} L:{stats.losing_trades}   Streak: {stats.current_streak:>+d}           ║
╠══════════════════════════════════════════════════════════════╣
║  RISK: {"OK" if risk_status["can_trade"] else "BLOCKED: " + risk_status["reason"]}       ║
║  Connections: CL:{"OK" if not snapshot.is_data_stale else "STALE"} BN:{"OK" if snapshot.binance_price else "DOWN"} OB:{"OK" if snapshot.up_best_bid else "DOWN"} ║
╚══════════════════════════════════════════════════════════════╝
"""
    # Clear screen and print
    print("\033[2J\033[H" + output)
```

### 9.4.2 Session End Summary

```
CONSOLE_DISPLAY_002: Session End Summary (Printed After Each Session)

def print_session_summary(
    session: SessionInfo,
    trades: List[ClosedPosition],
    session_pnl: float,
    stats: CumulativeStats,
    resolution: Optional[str]
):
    output = f"""
┌──────────────────────────────────────────────────────────────┐
│  SESSION COMPLETE                                            │
│  Strike: ${session.strike_price:,.2f}                                     │
│  Time: {session.start_time.strftime("%H:%M:%S")} - {session.end_time.strftime("%H:%M:%S")}                                    │
│  Resolution: {resolution or "Pending..."}                                       │
├──────────────────────────────────────────────────────────────┤
│  TRADES THIS SESSION: {len(trades)}                                       │
"""
    
    for i, t in enumerate(trades):
        output += f"""│  [{i+1}] {t.direction:>4} │ Entry ${t.entry_price:.3f} → Exit ${t.exit_price:.3f} │ {t.exit_reason:<12} │ P&L {_pnl_str(t.net_pnl)} │
"""
    
    if len(trades) == 0:
        output += f"""│  No trades this session (AI recommended HOLD)               │
"""
    
    output += f"""├──────────────────────────────────────────────────────────────┤
│  Session P&L: {_pnl_str(session_pnl):>10}   Fees: ${sum(t.entry_fee + t.exit_fee for t in trades):>6.2f}          │
│  Balance: ${stats.current_balance:>10.2f}                                    │
├──────────────────────────────────────────────────────────────┤
│  CUMULATIVE: {stats.total_trades} trades │ {stats.win_rate:.1%} win rate │ P&L {_pnl_str(stats.total_net_pnl)} │
│  Runtime: {stats.runtime_hours:.1f}h │ ${stats.pnl_per_hour:.2f}/hr │ Max DD: {_pnl_str(-stats.max_drawdown)} │
└──────────────────────────────────────────────────────────────┘
"""
    print(output)
```

### 9.4.3 Hourly Summary

```
CONSOLE_DISPLAY_003: Hourly Summary (Printed Every Hour)

def print_hourly_summary(stats: CumulativeStats, hourly_trades: List[ClosedPosition]):
    
    hourly_pnl = sum(t.net_pnl for t in hourly_trades)
    hourly_wins = sum(1 for t in hourly_trades if t.net_pnl > 0)
    hourly_losses = sum(1 for t in hourly_trades if t.net_pnl < 0)
    hourly_fees = sum(t.entry_fee + t.exit_fee for t in hourly_trades)
    
    output = f"""
╔══════════════════════════════════════════════════════════════╗
║  HOURLY REPORT — {datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")}                      ║
╠══════════════════════════════════════════════════════════════╣
║  This Hour:                                                  ║
║    Trades: {len(hourly_trades):>3}   Wins: {hourly_wins:>3}   Losses: {hourly_losses:>3}                  ║
║    P&L: {_pnl_str(hourly_pnl):>10}   Fees: ${hourly_fees:>6.2f}                     ║
╠══════════════════════════════════════════════════════════════╣
║  All Time:                                                   ║
║    Balance: ${stats.current_balance:>10.2f}   (started: ${stats.starting_balance:.2f})        ║
║    Total Return: {stats.total_return_pct:>+7.2%}                                  ║
║    Total Trades: {stats.total_trades:>4}   Win Rate: {stats.win_rate:>5.1%}                  ║
║    Profit Factor: {stats.profit_factor:>5.2f}   Expectancy: ${stats.expectancy:>+.3f}/trade    ║
║    Max Drawdown: {_pnl_str(-stats.max_drawdown):>10} ({stats.max_drawdown_pct:>5.1%})               ║
║    Avg Hold: {stats.avg_hold_duration:>5.1f}s   Trades/hr: {stats.trades_per_hour:>5.1f}             ║
╠══════════════════════════════════════════════════════════════╣
║  AI Performance:                                             ║
║    Decisions: {stats.ai_decisions_count:>5}   Avg Response: {stats.avg_ai_response_ms:>5.0f}ms            ║
║    BUY: {stats.ai_buy_count:>4}   SELL: {stats.ai_sell_count:>4}   HOLD: {stats.ai_hold_count:>4}   Overrides: {stats.ai_override_count:>3} ║
║    Timeouts: {stats.ai_timeout_count:>3}   Parse Errors: {stats.ai_parse_error_count:>3}                  ║
╚══════════════════════════════════════════════════════════════╝
"""
    print(output)
```

### 9.4.4 Helper Functions for Display

```
CONSOLE_HELPERS:

def _pnl_str(pnl: float) -> str:
    """Format P&L with color indicator."""
    if pnl > 0:
        return f"+${pnl:.2f}"
    elif pnl < 0:
        return f"-${abs(pnl):.2f}"
    else:
        return "$0.00"

def _delta_str(delta: Optional[float]) -> str:
    if delta is None:
        return "N/A"
    return f"{delta:+.2f}"

def _mom_str(momentum: Optional[float]) -> str:
    if momentum is None:
        return "N/A"
    return f"${momentum:+.2f}"

def _position_line(position: Optional[Position]) -> str:
    if position is None:
        return "None (no open position)"
    return (
        f"LONG {position.direction} — "
        f"{position.entry_size:.0f} shares @ ${position.entry_price:.3f} — "
        f"P&L {_pnl_str(position.unrealized_pnl)} — "
        f"held {position.hold_duration_seconds:.0f}s"
    )
```

---

## 9.5 Reporter Class

```python
REPORTER_CLASS:

class Reporter:
    def __init__(self, config: BotConfig):
        self.config = config
        self.stats = CumulativeStats(config.starting_balance)
        
        # Current session tracking
        self.current_session_trades: List[ClosedPosition] = []
        self.current_session_id: Optional[str] = None
        self.current_session_start_balance: float = config.starting_balance
        
        # Hourly tracking
        self.hourly_trades: deque = deque()  # (timestamp, ClosedPosition)
        
        # Log directory
        self.log_dir = Path(config.session_log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        
        # Daily log directory
        self.daily_dir = self.log_dir / datetime.utcnow().strftime("%Y-%m-%d")
        self.daily_dir.mkdir(parents=True, exist_ok=True)
    
    # === Event Handlers ===
    
    def on_session_start(self, session: SessionInfo, current_balance: float):
        """Called when a new trading session begins."""
        self.current_session_trades = []
        self.current_session_id = session.condition_id
        self.current_session_start_balance = current_balance
        self.stats.current_balance = current_balance
    
    def on_trade_closed(self, closed: ClosedPosition, new_balance: float):
        """Called when a trade is closed (demo or live)."""
        self.current_session_trades.append(closed)
        self.stats.record_trade(closed, new_balance)
        
        # Update hourly window
        self.hourly_trades.append((datetime.utcnow(), closed))
        self._clean_hourly_window()
        
        # Write to trade log
        self._write_trade_record(closed)
        
        # Print trade result
        self._print_trade_result(closed)
    
    def on_ai_decision(self, decision: TradeDecision, snapshot_summary: dict):
        """Called on every AI decision (including HOLD)."""
        self.stats.record_ai_decision(decision, decision.ai_response_time_ms)
        self._write_ai_decision(decision, snapshot_summary)
    
    def on_risk_event(self, event_type: str, details: dict):
        """Called on risk management events."""
        self._write_risk_event(event_type, details)
    
    def on_session_end(self, session: SessionInfo, resolution: Optional[str] = None):
        """Called when a session completes."""
        had_trades = len(self.current_session_trades) > 0
        self.stats.record_session(had_trades)
        
        session_pnl = sum(t.net_pnl for t in self.current_session_trades)
        
        # Write session summary to log
        self._write_session_summary(session, session_pnl, resolution)
        
        # Print session summary to console
        print_session_summary(
            session,
            self.current_session_trades,
            session_pnl,
            self.stats,
            resolution
        )
        
        # Update daily summary file
        self._update_daily_summary()
    
    def print_dashboard(self, session, snapshot, position, risk_status):
        """Print live dashboard (called every 5 seconds)."""
        session_pnl = sum(t.net_pnl for t in self.current_session_trades)
        print_live_dashboard(
            session, snapshot, position,
            self.stats, risk_status, session_pnl,
            self.config.mode
        )
    
    def check_hourly_report(self):
        """Check if it's time for hourly report."""
        now = datetime.utcnow()
        if now.minute == 0 and now.second < 10:
            hourly_trades_list = [t for ts, t in self.hourly_trades]
            print_hourly_summary(self.stats, hourly_trades_list)
    
    # === File I/O ===
    
    def _write_trade_record(self, closed: ClosedPosition):
        """Append trade record to session log file."""
        filepath = self.daily_dir / f"{self.current_session_id}_trades.jsonl"
        record = {
            "type": "TRADE_RECORD",
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "trade": {
                "direction": closed.direction,
                "entry_price": closed.entry_price,
                "entry_size": closed.entry_size,
                "entry_cost": closed.entry_cost,
                "entry_fee": closed.entry_fee,
                "entry_time": closed.entry_time.isoformat() + "Z",
                "exit_price": closed.exit_price,
                "exit_size": closed.exit_size,
                "exit_revenue": closed.exit_revenue,
                "exit_fee": closed.exit_fee,
                "exit_time": closed.exit_time.isoformat() + "Z",
                "exit_reason": closed.exit_reason,
                "hold_duration_seconds": closed.hold_duration_seconds,
                "was_demo": closed.was_demo
            },
            "pnl": {
                "net_pnl": round(closed.net_pnl, 4),
                "net_pnl_pct": round(closed.net_pnl_pct, 4)
            },
            "balance_after": round(self.stats.current_balance, 2)
        }
        with open(filepath, "a") as f:
            f.write(json.dumps(record) + "\n")
    
    def _write_ai_decision(self, decision: TradeDecision, snapshot_summary: dict):
        """Append AI decision to session log file."""
        filepath = self.daily_dir / f"{self.current_session_id}_ai.jsonl"
        record = {
            "type": "AI_DECISION",
            "timestamp": decision.timestamp.isoformat() + "Z",
            "snapshot": snapshot_summary,
            "decision": {
                "action": decision.action,
                "direction": decision.direction,
                "size_pct": decision.size_pct,
                "confidence": decision.confidence,
                "reasoning": decision.reasoning
            },
            "validation": {
                "was_overridden": decision.was_overridden,
                "override_reason": decision.override_reason
            },
            "response_time_ms": decision.ai_response_time_ms
        }
        with open(filepath, "a") as f:
            f.write(json.dumps(record) + "\n")
    
    def _write_risk_event(self, event_type: str, details: dict):
        """Append risk event to session log file."""
        filepath = self.daily_dir / f"{self.current_session_id}_trades.jsonl"
        record = {
            "type": "RISK_EVENT",
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "event": event_type,
            "details": details
        }
        with open(filepath, "a") as f:
            f.write(json.dumps(record) + "\n")
    
    def _write_session_summary(self, session, session_pnl, resolution):
        """Append session summary to session log file."""
        filepath = self.daily_dir / f"{self.current_session_id}_trades.jsonl"
        record = {
            "type": "SESSION_SUMMARY",
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "session": {
                "condition_id": session.condition_id,
                "strike_price": session.strike_price,
                "start_time": session.start_time.isoformat() + "Z",
                "end_time": session.end_time.isoformat() + "Z"
            },
            "result": {
                "trades": len(self.current_session_trades),
                "session_pnl": round(session_pnl, 4),
                "resolution": resolution,
                "balance_after": round(self.stats.current_balance, 2)
            }
        }
        with open(filepath, "a") as f:
            f.write(json.dumps(record) + "\n")
    
    def _update_daily_summary(self):
        """Write/update the daily summary JSON file."""
        filepath = self.daily_dir / "daily_summary.json"
        summary = self._build_daily_summary()
        with open(filepath, "w") as f:
            json.dump(summary, f, indent=2)
    
    def _build_daily_summary(self) -> dict:
        """Build the daily summary data structure."""
        return {
            "date": datetime.utcnow().strftime("%Y-%m-%d"),
            "mode": self.config.mode,
            "starting_balance": self.stats.starting_balance,
            "ending_balance": self.stats.current_balance,
            "net_pnl": round(self.stats.total_net_pnl, 2),
            "net_pnl_pct": round(self.stats.total_return_pct, 4),
            "total_sessions_active": self.stats.sessions_active,
            "total_sessions_traded": self.stats.sessions_traded,
            "total_trades": self.stats.total_trades,
            "winning_trades": self.stats.winning_trades,
            "losing_trades": self.stats.losing_trades,
            "win_rate": round(self.stats.win_rate, 4),
            "average_win": round(self.stats.average_win, 4),
            "average_loss": round(self.stats.average_loss, 4),
            "profit_factor": round(self.stats.profit_factor, 2),
            "total_fees_paid": round(self.stats.total_fees_paid, 2),
            "max_drawdown": round(self.stats.max_drawdown, 2),
            "max_drawdown_pct": round(self.stats.max_drawdown_pct, 4),
            "runtime_hours": round(self.stats.runtime_hours, 2),
            "pnl_per_hour": round(self.stats.pnl_per_hour, 2),
            "ai_performance": {
                "total_decisions": self.stats.ai_decisions_count,
                "avg_response_ms": round(self.stats.avg_ai_response_ms, 0),
                "timeouts": self.stats.ai_timeout_count,
                "overrides": self.stats.ai_override_count
            }
        }
    
    def _clean_hourly_window(self):
        cutoff = datetime.utcnow() - timedelta(hours=1)
        while self.hourly_trades and self.hourly_trades[0][0] < cutoff:
            self.hourly_trades.popleft()
    
    def _print_trade_result(self, closed: ClosedPosition):
        """Print single trade result inline."""
        emoji = "+" if closed.net_pnl > 0 else "-"
        print(
            f"  {emoji} {closed.direction:>4} | "
            f"${closed.entry_price:.3f} → ${closed.exit_price:.3f} | "
            f"{closed.exit_reason:<12} | "
            f"P&L {_pnl_str(closed.net_pnl)} ({closed.net_pnl_pct:+.1%}) | "
            f"held {closed.hold_duration_seconds:.0f}s"
        )
    
    # === Data Access for AI Context ===
    
    @property
    def session_pnl(self) -> float:
        return sum(t.net_pnl for t in self.current_session_trades)
    
    @property
    def daily_pnl(self) -> float:
        return self.stats.total_net_pnl
    
    @property
    def win_rate_today(self) -> float:
        return self.stats.win_rate
    
    @property
    def consecutive_losses(self) -> int:
        return self.stats.consecutive_losses
    
    @property
    def sessions_traded_today(self) -> int:
        return self.stats.sessions_traded
    
    def get_ai_context_stats(self) -> dict:
        """Returns stats formatted for inclusion in AI user prompt."""
        return {
            "session_pnl": round(self.session_pnl, 2),
            "daily_pnl": round(self.daily_pnl, 2),
            "win_rate": round(self.stats.win_rate * 100, 1),
            "consecutive_losses": self.stats.consecutive_losses,
            "sessions_traded": self.stats.sessions_traded,
            "total_trades": self.stats.total_trades
        }

    # === Shutdown Handler ===
    
    def on_shutdown(self):
        """Called when bot is shutting down. Final save."""
        self._update_daily_summary()
        
        print("\n")
        print("=" * 64)
        print("  BOT SHUTDOWN — FINAL REPORT")
        print("=" * 64)
        print(f"  Mode: {self.config.mode.upper()}")
        print(f"  Runtime: {self.stats.runtime_hours:.2f} hours")
        print(f"  Starting Balance: ${self.stats.starting_balance:.2f}")
        print(f"  Ending Balance:   ${self.stats.current_balance:.2f}")
        print(f"  Total P&L:        {_pnl_str(self.stats.total_net_pnl)} ({self.stats.total_return_pct:+.2%})")
        print(f"  P&L per Hour:     {_pnl_str(self.stats.pnl_per_hour)}")
        print(f"  Total Trades:     {self.stats.total_trades}")
        print(f"  Win Rate:         {self.stats.win_rate:.1%}")
        print(f"  Profit Factor:    {self.stats.profit_factor:.2f}")
        print(f"  Max Drawdown:     {_pnl_str(-self.stats.max_drawdown)} ({self.stats.max_drawdown_pct:.1%})")
        print(f"  Total Fees:       ${self.stats.total_fees_paid:.2f}")
        print(f"  Sessions Active:  {self.stats.sessions_active}")
        print(f"  Sessions Traded:  {self.stats.sessions_traded}")
        print(f"  AI Decisions:     {self.stats.ai_decisions_count}")
        print(f"  AI Avg Response:  {self.stats.avg_ai_response_ms:.0f}ms")
        print("=" * 64)
```

---

## 9.6 Implementation Checklist

```
IMPLEMENTATION_CHECKLIST_PART_9:

□ Trade Record Storage
  □ JSONL trade log per session
  □ Trade record schema (entry, exit, P&L, context)
  □ AI decision record schema (snapshot, decision, validation)
  □ Risk event record schema
  □ Session summary record (final line per session)
  □ Daily summary JSON file (created/updated after each session)
  □ Directory structure: logs/sessions/{date}/{condition_id}_*.jsonl

□ Cumulative Statistics Tracker
  □ Trade counters (total, wins, losses, breakeven)
  □ P&L tracking (gross profit, gross loss, fees, net)
  □ Drawdown tracking (peak, trough, max drawdown, current drawdown)
  □ Win/loss streak tracking
  □ Session counters (active, traded, skipped)
  □ AI performance metrics (decisions, response times, timeouts, overrides)
  □ Computed properties (win rate, profit factor, expectancy, trades/hr, pnl/hr)
  □ record_trade method
  □ record_session method
  □ record_ai_decision method

□ Console Display
  □ Live dashboard (updated every 5s during session)
    □ Session info (strike, time remaining)
    □ BTC prices (Chainlink, Binance, delta, momentum)
    □ Token prices (bid, ask, spread, depth)
    □ Position info (direction, entry, P&L)
    □ Balance and P&L (session, daily)
    □ Risk status and connection health
  □ Session end summary
    □ All trades listed with P&L
    □ Session P&L total
    □ Cumulative stats
  □ Hourly summary report
    □ Hourly trade stats
    □ All-time stats
    □ AI performance
  □ Shutdown final report

□ Reporter Class
  □ Event handlers (session_start, trade_closed, ai_decision, risk_event, session_end)
  □ File I/O (write trade, AI decision, risk event, session summary, daily summary)
  □ Hourly report trigger
  □ Dashboard printer
  □ AI context stats provider (for inclusion in AI user prompt)
  □ Shutdown handler with final report
  □ Daily directory management
```