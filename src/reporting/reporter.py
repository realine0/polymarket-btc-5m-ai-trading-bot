"""
Reporter Class for Polymarket BTC 5M Trading Bot.

This module implements the main Reporter class that:
- Logs trades, AI decisions, and risk events to JSONL files
- Generates daily summary reports
- Provides cumulative statistics tracking
- Formats and displays console reports

Implementation based on PART 9, Section 9.5 specification.
"""

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, Dict, Any
from collections import deque

from .stats import CumulativeStats
from .display import (
    print_live_dashboard,
    print_session_summary,
    print_hourly_summary,
    print_shutdown_report,
    print_trade_result,
)

logger = logging.getLogger(__name__)


class Reporter:
    """
    Main reporter for the bot.
    
    Handles all logging, statistics tracking, and console display.
    """
    
    def __init__(self, config: Any):
        """
        Initialize the Reporter.
        
        Args:
            config: BotConfig object with bot configuration
        """
        self.config = config
        self.stats = CumulativeStats(config.starting_balance)
        
        # Current session tracking
        self.current_session_trades = []
        self.current_session_id: Optional[str] = None
        self.current_session_start_balance = config.starting_balance
        self.current_session: Optional[Any] = None
        
        # Hourly tracking
        self.hourly_trades: deque = deque()
        
        # Log directory
        self.log_dir = Path(config.session_log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        
        # Daily log directory
        self.daily_dir = self.log_dir / datetime.utcnow().strftime("%Y-%m-%d")
        self.daily_dir.mkdir(parents=True, exist_ok=True)
        
        logger.info("Reporter initialized")
    
    # ==============================================================================
    # Event Handlers
    # ==============================================================================
    
    def on_session_start(self, session, current_balance: float):
        """
        Called when a new trading session begins.
        
        Args:
            session: SessionInfo object
            current_balance: Current account balance
        """
        self.current_session_trades = []
        self.current_session_id = session.condition_id
        self.current_session_start_balance = current_balance
        self.current_session = session
        self.stats.current_balance = current_balance
        
        logger.info(f"Session started: {session.condition_id[:16]}...")
    
    def on_trade_closed(self, closed, new_balance: float, balance_before: float):
        """
        Called when a trade is closed (demo or live).
        
        Args:
            closed: ClosedPosition object
            new_balance: New balance after trade
            balance_before: Balance before this trade
        """
        self.current_session_trades.append(closed)
        self.stats.record_trade(closed, new_balance)
        
        # Update hourly window
        self.hourly_trades.append((datetime.utcnow(), closed))
        self._clean_hourly_window()
        
        # Write to trade log
        self._write_trade_record(closed, self.current_session, balance_before)
        
        # Print trade result
        print_trade_result(closed)
    
    def on_ai_decision(self, decision, snapshot_summary: dict, time_remaining_s: float):
        """
        Called on every AI decision (including HOLD).
        
        Args:
            decision: TradeDecision object
            snapshot_summary: Dict with market snapshot data
            time_remaining_s: Seconds remaining in session
        """
        self.stats.record_ai_decision(decision, decision.ai_response_time_ms)
        self._write_ai_decision(decision, snapshot_summary, time_remaining_s)
    
    def on_risk_event(self, event_type: str, details: dict):
        """
        Called on risk management events.
        
        Args:
            event_type: Type of risk event
            details: Dict with event details
        """
        self._write_risk_event(event_type, details)
        logger.warning(f"Risk event: {event_type} - {details}")
    
    def on_session_end(self, session, resolution: Optional[str] = None):
        """
        Called when a session completes.
        
        Args:
            session: SessionInfo object
            resolution: Session resolution ("UP", "DOWN", or None)
        """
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
    
    def print_dashboard(self, session, snapshot, position, risk_status: Dict[str, Any]):
        """
        Print live dashboard (called every 5 seconds).
        
        Args:
            session: SessionInfo object
            snapshot: MarketDataSnapshot object
            position: Optional Position object
            risk_status: Dict with risk manager status
        """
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
    
    # ==============================================================================
    # File I/O
    # ==============================================================================
    
    def _write_trade_record(self, closed, session, balance_before: float):
        """
        Append trade record to session log file.
        
        Args:
            closed: ClosedPosition object
            session: SessionInfo object
            balance_before: Balance before this trade
        """
        filepath = self.daily_dir / f"{self.current_session_id}_trades.jsonl"
        
        total_fees = closed.entry_fee + closed.exit_fee
        gross_profit = max(0, closed.net_pnl + total_fees) if closed.net_pnl > 0 else 0
        net_pnl_bps = int(closed.net_pnl_pct * 10000)
        
        record = {
            "type": "TRADE_RECORD",
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "session": {
                "condition_id": session.condition_id,
                "strike_price": session.strike_price,
                "start_time": datetime.fromtimestamp(session.start_time).isoformat() + "Z",
                "end_time": datetime.fromtimestamp(session.end_time).isoformat() + "Z"
            },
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
                "gross_profit": round(gross_profit, 4),
                "total_fees": round(total_fees, 4),
                "net_pnl": round(closed.net_pnl, 4),
                "net_pnl_pct": round(closed.net_pnl_pct, 4),
                "net_pnl_bps": net_pnl_bps
            },
            "context": {
                "balance_before": round(balance_before, 2),
                "balance_after": round(self.stats.current_balance, 2),
                "session_pnl_running": round(sum(t.net_pnl for t in self.current_session_trades), 4),
                "daily_pnl_running": round(self.stats.total_net_pnl, 4)
            }
        }
        
        try:
            with open(filepath, "a") as f:
                f.write(json.dumps(record) + "\n")
        except Exception as e:
            logger.error(f"Failed to write trade record: {e}")
    
    def _write_ai_decision(self, decision, snapshot_summary: dict, time_remaining_s: float):
        """
        Append AI decision to session log file.
        
        Args:
            decision: TradeDecision object
            snapshot_summary: Dict with market snapshot data
            time_remaining_s: Seconds remaining in session
        """
        filepath = self.daily_dir / f"{self.current_session_id}_trades.jsonl"
        record = {
            "type": "AI_DECISION",
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "session_condition_id": self.current_session_id,
            "time_remaining_s": time_remaining_s,
            "snapshot": snapshot_summary,
            "decision": {
                "action": decision.action,
                "direction": decision.direction,
                "size_pct": decision.size_pct,
                "take_profit_price": decision.take_profit_price,
                "stop_loss_price": decision.stop_loss_price,
                "max_hold_seconds": decision.max_hold_seconds,
                "confidence": decision.confidence,
                "order_type": decision.order_type,
                "reasoning": decision.reasoning
            },
            "validation": {
                "approved": True,
                "was_overridden": decision.was_overridden,
                "override_reason": decision.override_reason,
                "final_size_pct": decision.size_pct
            },
            "ai_response_time_ms": decision.ai_response_time_ms
        }
        
        try:
            with open(filepath, "a") as f:
                f.write(json.dumps(record) + "\n")
        except Exception as e:
            logger.error(f"Failed to write AI decision: {e}")
    
    def _write_risk_event(self, event_type: str, details: dict):
        """
        Append risk event to session log file.
        
        Args:
            event_type: Type of risk event
            details: Dict with event details
        """
        filepath = self.daily_dir / f"{self.current_session_id}_trades.jsonl"
        record = {
            "type": "RISK_EVENT",
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "session_condition_id": self.current_session_id,
            "event": event_type,
            "details": details
        }
        
        try:
            with open(filepath, "a") as f:
                f.write(json.dumps(record) + "\n")
        except Exception as e:
            logger.error(f"Failed to write risk event: {e}")
    
    def _write_session_summary(self, session, session_pnl: float, resolution: Optional[str]):
        """
        Append session summary to session log file.
        
        Args:
            session: SessionInfo object
            session_pnl: Total P&L for this session
            resolution: Session resolution
        """
        filepath = self.daily_dir / f"{self.current_session_id}_trades.jsonl"
        record = {
            "type": "SESSION_SUMMARY",
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "session": {
                "condition_id": session.condition_id,
                "strike_price": session.strike_price,
                "start_time": datetime.fromtimestamp(session.start_time).isoformat() + "Z",
                "end_time": datetime.fromtimestamp(session.end_time).isoformat() + "Z"
            },
            "result": {
                "trades": len(self.current_session_trades),
                "session_pnl": round(session_pnl, 4),
                "resolution": resolution,
                "balance_after": round(self.stats.current_balance, 2)
            }
        }
        
        try:
            with open(filepath, "a") as f:
                f.write(json.dumps(record) + "\n")
        except Exception as e:
            logger.error(f"Failed to write session summary: {e}")
    
    def _update_daily_summary(self):
        """Write/update the daily summary JSON file."""
        filepath = self.daily_dir / "daily_summary.json"
        summary = self._build_daily_summary()
        
        try:
            with open(filepath, "w") as f:
                json.dump(summary, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to write daily summary: {e}")
    
    def _build_daily_summary(self) -> dict:
        """Build the daily summary data structure."""
        # Calculate avg_trades_per_session
        avg_trades_per_session = (
            self.stats.total_trades / self.stats.sessions_traded 
            if self.stats.sessions_traded > 0 else 0
        )
        
        # Calculate largest win/loss
        largest_win = max(self.stats.all_wins) if self.stats.all_wins else 0.0
        largest_loss = min(self.stats.all_losses) if self.stats.all_losses else 0.0
        
        return {
            "date": datetime.utcnow().strftime("%Y-%m-%d"),
            "mode": self.config.mode,
            "starting_balance": self.stats.starting_balance,
            "ending_balance": self.stats.current_balance,
            "net_pnl": round(self.stats.total_net_pnl, 2),
            "net_pnl_pct": round(self.stats.total_return_pct, 4),
            "total_sessions_active": self.stats.sessions_active,
            "total_sessions_traded": self.stats.sessions_traded,
            "total_sessions_skipped": self.stats.sessions_skipped,
            "total_trades": self.stats.total_trades,
            "winning_trades": self.stats.winning_trades,
            "losing_trades": self.stats.losing_trades,
            "breakeven_trades": self.stats.breakeven_trades,
            "win_rate": round(self.stats.win_rate, 4),
            "average_win": round(self.stats.average_win, 4),
            "average_loss": round(self.stats.average_loss, 4),
            "largest_win": round(largest_win, 2),
            "largest_loss": round(largest_loss, 2),
            "profit_factor": round(self.stats.profit_factor, 2),
            "total_fees_paid": round(self.stats.total_fees_paid, 2),
            "max_drawdown": round(self.stats.max_drawdown, 2),
            "max_drawdown_pct": round(self.stats.max_drawdown_pct, 4),
            "peak_balance": round(self.stats.peak_balance, 2),
            "trough_balance": round(self.stats.trough_balance, 2),
            "avg_hold_duration_s": round(self.stats.avg_hold_duration, 1),
            "avg_trades_per_session": round(avg_trades_per_session, 2),
            "runtime_hours": round(self.stats.runtime_hours, 2),
            "pnl_per_hour": round(self.stats.pnl_per_hour, 2),
            "ai_performance": {
                "total_decisions": self.stats.ai_decisions_count,
                "buy_decisions": self.stats.ai_buy_count,
                "sell_decisions": self.stats.ai_sell_count,
                "hold_decisions": self.stats.ai_hold_count,
                "overridden_decisions": self.stats.ai_override_count,
                "avg_ai_response_ms": round(self.stats.avg_ai_response_ms, 0),
                "ai_timeout_count": self.stats.ai_timeout_count,
                "ai_parse_error_count": self.stats.ai_parse_error_count
            }
        }
    
    def _clean_hourly_window(self):
        """Remove trades older than 1 hour from hourly tracking."""
        cutoff = datetime.utcnow() - timedelta(hours=1)
        while self.hourly_trades and self.hourly_trades[0][0] < cutoff:
            self.hourly_trades.popleft()
    
    # ==============================================================================
    # Data Access for AI Context
    # ==============================================================================
    
    @property
    def session_pnl(self) -> float:
        """Get current session P&L."""
        return sum(t.net_pnl for t in self.current_session_trades)
    
    @property
    def daily_pnl(self) -> float:
        """Get total daily P&L."""
        return self.stats.total_net_pnl
    
    @property
    def win_rate_today(self) -> float:
        """Get today's win rate."""
        return self.stats.win_rate
    
    @property
    def consecutive_losses(self) -> int:
        """Get current consecutive loss streak."""
        return self.stats.consecutive_losses
    
    @property
    def sessions_traded_today(self) -> int:
        """Get number of sessions traded today."""
        return self.stats.sessions_traded
    
    def get_ai_context_stats(self) -> dict:
        """
        Returns stats formatted for inclusion in AI user prompt.
        
        Returns:
            Dict with formatted stats for AI context
        """
        return {
            "session_pnl": round(self.session_pnl, 2),
            "daily_pnl": round(self.daily_pnl, 2),
            "win_rate": round(self.stats.win_rate * 100, 1),
            "consecutive_losses": self.stats.consecutive_losses,
            "sessions_traded": self.stats.sessions_traded,
            "total_trades": self.stats.total_trades
        }
    
    # ==============================================================================
    # Shutdown Handler
    # ==============================================================================
    
    def on_shutdown(self):
        """Called when bot is shutting down. Final save."""
        self._update_daily_summary()
        print_shutdown_report(self.stats, self.config.mode)
        logger.info("Shutdown report complete")
