"""
Cumulative Statistics Tracker for Polymarket BTC 5M Trading Bot.

This module tracks running statistics across all sessions:
- Trade counters and P&L
- Drawdown tracking
- Win/loss streaks
- Session and AI performance metrics

Implementation based on PART 9, Section 9.3 specification.
"""

import logging
from datetime import datetime
from typing import List, Optional
from collections import deque

logger = logging.getLogger(__name__)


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
    
    def record_trade(self, closed, new_balance: float):
        """
        Record a completed trade and update all statistics.
        
        Args:
            closed: ClosedPosition object
            new_balance: New balance after trade
        """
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
        """
        Record that a session was active.
        
        Args:
            had_trades: Whether any trades occurred in this session
        """
        self.sessions_active += 1
        if had_trades:
            self.sessions_traded += 1
        else:
            self.sessions_skipped += 1
    
    def record_ai_decision(self, decision, response_time_ms: int):
        """
        Record an AI decision for performance tracking.
        
        Args:
            decision: TradeDecision object
            response_time_ms: AI response time in milliseconds
        """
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
        """Calculate win rate as decimal (0.0 to 1.0)."""
        total = self.winning_trades + self.losing_trades
        if total == 0:
            return 0.0
        return self.winning_trades / total
    
    @property
    def average_win(self) -> float:
        """Calculate average winning trade P&L."""
        if not self.all_wins:
            return 0.0
        return sum(self.all_wins) / len(self.all_wins)
    
    @property
    def average_loss(self) -> float:
        """Calculate average losing trade P&L."""
        if not self.all_losses:
            return 0.0
        return sum(self.all_losses) / len(self.all_losses)
    
    @property
    def profit_factor(self) -> float:
        """Calculate profit factor (gross profit / gross loss)."""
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
        """Average hold duration in seconds."""
        if not self.all_hold_durations:
            return 0.0
        return sum(self.all_hold_durations) / len(self.all_hold_durations)
    
    @property
    def total_return_pct(self) -> float:
        """Total return as decimal percentage."""
        if self.starting_balance == 0:
            return 0.0
        return (self.current_balance - self.starting_balance) / self.starting_balance
    
    @property
    def runtime_hours(self) -> float:
        """Bot runtime in hours."""
        return (datetime.utcnow() - self.bot_start_time).total_seconds() / 3600
    
    @property
    def trades_per_hour(self) -> float:
        """Average trades per hour."""
        hours = self.runtime_hours
        if hours == 0:
            return 0.0
        return self.total_trades / hours
    
    @property
    def avg_ai_response_ms(self) -> float:
        """Average AI response time in milliseconds."""
        if not self.ai_response_times:
            return 0.0
        return sum(self.ai_response_times) / len(self.ai_response_times)
    
    @property
    def pnl_per_hour(self) -> float:
        """P&L per hour."""
        hours = self.runtime_hours
        if hours == 0:
            return 0.0
        return self.total_net_pnl / hours
