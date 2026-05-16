"""
Demo Reporter for Polymarket BTC 5M Trading Bot.

This module implements reporting for demo mode:
- Per-session reports
- Hourly cumulative reports
- Performance metrics (win rate, profit factor, drawdown, etc.)
- AI performance tracking

Implementation based on PART 8, Section 8.7 specification.
"""

import logging
from datetime import datetime
from typing import Optional, List, Dict, Any
from collections import defaultdict

from .models import (
    ClosedPosition,
    SessionInfo,
)


logger = logging.getLogger(__name__)


# ==============================================================================
# Demo Reporter
# ==============================================================================

class DemoReporter:
    """
    Generates reports for demo trading sessions.
    
    Tracks:
    - Per-session performance
    - Hourly cumulative statistics
    - AI decision metrics
    - Risk metric tracking
    """
    
    def __init__(self):
        # Session tracking
        self.current_session_id: Optional[str] = None
        self.current_session_start_balance: float = 100.0
        self.current_session_closed_positions: List[ClosedPosition] = []
        
        # Hourly tracking
        self.hourly_start_balance: float = 100.0
        self.hourly_start_time: datetime = datetime.utcnow()
        self.hourly_sessions_observed: int = 0
        self.hourly_sessions_traded: int = 0
        self.hourly_closed_positions: List[ClosedPosition] = []
        
        # AI decision tracking
        self.total_ai_calls: int = 0
        self.buy_signals: int = 0
        self.sell_signals: int = 0
        self.hold_signals: int = 0
        self.overridden_decisions: int = 0
        self.override_reasons: Dict[str, int] = defaultdict(int)
        self.total_ai_response_time_ms: float = 0.0
        self.ai_timeouts: int = 0
        
        # Exit reason tracking
        self.exit_reasons: Dict[str, int] = defaultdict(int)
        
        logger.info("Demo Reporter initialized")
    
    # ==============================================================================
    # Session Management
    # ==============================================================================
    
    def start_session(
        self,
        session: SessionInfo,
        start_balance: float,
    ) -> None:
        """
        Start tracking a new session.
        
        Args:
            session: Session information
            start_balance: Balance at session start
        """
        self.current_session_id = session.condition_id
        self.current_session_start_balance = start_balance
        self.current_session_closed_positions = []
        self.hourly_sessions_observed += 1
        
        logger.info(f"Started tracking session {session.condition_id}")
    
    def on_trade_closed(self, closed_position: ClosedPosition) -> None:
        """
        Record a closed position for reporting.
        
        Args:
            closed_position: Closed position to record
        """
        self.current_session_closed_positions.append(closed_position)
        self.hourly_closed_positions.append(closed_position)
        self.exit_reasons[closed_position.exit_reason] += 1
        
        if closed_position.was_demo:
            self.hourly_sessions_traded += 1
    
    def record_ai_decision(
        self,
        action: str,
        was_overridden: bool,
        override_reason: str = "",
        response_time_ms: float = 0.0,
    ) -> None:
        """
        Record AI decision statistics.
        
        Args:
            action: Action taken ("BUY", "SELL", "HOLD")
            was_overridden: Whether decision was overridden by risk manager
            override_reason: Reason for override
            response_time_ms: AI response time in milliseconds
        """
        self.total_ai_calls += 1
        self.total_ai_response_time_ms += response_time_ms
        
        if action == "BUY":
            self.buy_signals += 1
        elif action == "SELL":
            self.sell_signals += 1
        else:
            self.hold_signals += 1
        
        if was_overridden:
            self.overridden_decisions += 1
            self.override_reasons[override_reason] += 1
    
    def record_ai_timeout(self) -> None:
        """Record an AI timeout."""
        self.ai_timeouts += 1
    
    def end_session(
        self,
        session: SessionInfo,
        end_balance: float,
        resolution: Optional[str] = None,
    ) -> str:
        """
        Generate and return session report.
        
        Args:
            session: Session information
            end_balance: Balance at session end
            resolution: Session resolution ("UP" or "DOWN" if known)
        
        Returns:
            Formatted report string
        """
        report = self._generate_session_report(
            session, end_balance, resolution
        )
        logger.info(f"\n{report}")
        
        return report
    
    # ==============================================================================
    # Hourly Reports
    # ==============================================================================
    
    def generate_hourly_report(self, current_balance: float) -> str:
        """
        Generate hourly cumulative report.
        
        Args:
            current_balance: Current balance
        
        Returns:
            Formatted hourly report string
        """
        report = self._generate_hourly_report(current_balance)
        logger.info(f"\n{report}")
        
        # Reset hourly tracking
        self._reset_hourly_tracking(current_balance)
        
        return report
    
    def _reset_hourly_tracking(self, new_balance: float) -> None:
        """Reset hourly tracking for next hour."""
        self.hourly_start_balance = new_balance
        self.hourly_start_time = datetime.utcnow()
        self.hourly_sessions_observed = 0
        self.hourly_sessions_traded = 0
        self.hourly_closed_positions = []
    
    # ==============================================================================
    # Report Generation
    # ==============================================================================
    
    def _generate_session_report(
        self,
        session: SessionInfo,
        end_balance: float,
        resolution: Optional[str],
    ) -> str:
        """Generate per-session report."""
        lines = []
        lines.append("═" * 60)
        lines.append("  SESSION REPORT — BTC 5m Up/Down")
        lines.append("═" * 60)
        
        # Session info
        lines.append(f"  Session:     BTC-5m-{session.condition_id[:8]}...")
        lines.append(f"  Strike:      ${session.strike_price:,.2f}")
        
        start_dt = datetime.fromtimestamp(session.start_time)
        end_dt = datetime.fromtimestamp(session.end_time)
        lines.append(f"  Period:      {start_dt.strftime('%H:%M:%S')} - {end_dt.strftime('%H:%M:%S')} UTC")
        
        if resolution:
            lines.append(f"  Resolution:  {resolution} won")
        else:
            lines.append("  Resolution:  Pending")
        
        lines.append("")
        
        # Trades
        lines.append("  ─── TRADES ───")
        
        if self.current_session_closed_positions:
            for i, cp in enumerate(self.current_session_closed_positions, 1):
                lines.append(
                    f"  #{i}  BUY {cp.direction:3s}   "
                    f"{cp.entry_size:.0f} shares @ ${cp.entry_price:.4f}   "
                    f"Cost: ${cp.entry_cost:.2f}   Fee: ${cp.entry_fee:.2f}"
                )
                lines.append(
                    f"      SELL {cp.direction:3s}   "
                    f"{cp.exit_size:.0f} shares @ ${cp.exit_price:.4f}   "
                    f"Rev:  ${cp.exit_revenue:.2f}   Fee: ${cp.exit_fee:.2f}"
                )
                lines.append(
                    f"      Reason: {cp.exit_reason}"
                )
                pnl_emoji = "✓" if cp.net_pnl > 0 else "✗"
                lines.append(
                    f"      P&L: {pnl_emoji} ${cp.net_pnl:+.2f} "
                    f"({cp.net_pnl_pct:+.1%})  Hold: {cp.hold_duration_seconds:.0f}s"
                )
                lines.append("")
        else:
            lines.append("  No trades in this session")
            lines.append("")
        
        # Summary
        winning = sum(1 for cp in self.current_session_closed_positions if cp.net_pnl > 0)
        losing = sum(1 for cp in self.current_session_closed_positions if cp.net_pnl < 0)
        breakeven = sum(1 for cp in self.current_session_closed_positions if cp.net_pnl == 0)
        
        gross_pnl = sum(cp.net_pnl for cp in self.current_session_closed_positions)
        total_fees = sum(cp.entry_fee + cp.exit_fee for cp in self.current_session_closed_positions)
        net_pnl = gross_pnl
        
        lines.append("  ─── SUMMARY ───")
        lines.append(f"  Trades:      {len(self.current_session_closed_positions)}")
        lines.append(f"  Wins:        {winning}  |  Losses: {losing}")
        if breakeven > 0:
            lines.append(f"  Break-even:  {breakeven}")
        lines.append(f"  Gross P&L:   ${gross_pnl:+.2f}")
        lines.append(f"  Total Fees:  -${total_fees:.2f}")
        lines.append(f"  Net P&L:     ${net_pnl:+.2f}")
        
        lines.append("")
        
        # Balance
        start_bal = self.current_session_start_balance
        pnl_pct = (end_balance - start_bal) / start_bal * 100 if start_bal > 0 else 0
        
        lines.append("  ─── BALANCE ───")
        lines.append(f"  Start:       ${start_bal:.2f}")
        lines.append(f"  End:         ${end_balance:.2f}")
        lines.append(f"  Change:      ${end_balance - start_bal:+.2f} ({pnl_pct:+.2f})")
        
        lines.append("")
        
        # AI Decisions (if any)
        if self.total_ai_calls > 0:
            avg_response = self.total_ai_response_time_ms / self.total_ai_calls
            lines.append("  ─── AI DECISIONS (This Session) ───")
            lines.append(f"  Total calls:    {self.total_ai_calls}")
            lines.append(f"  BUY signals:    {self.buy_signals}")
            lines.append(f"  SELL signals:   {self.sell_signals}")
            lines.append(f"  HOLD signals:   {self.hold_signals}")
            lines.append(f"  Overridden:     {self.overridden_decisions}")
            if self.overridden_decisions > 0:
                lines.append("  Override reasons:")
                for reason, count in self.override_reasons.items():
                    lines.append(f"    - {reason}: {count}")
            lines.append(f"  Avg response:   {avg_response:.0f}ms")
        
        lines.append("═" * 60)
        
        return "\n".join(lines)
    
    def _generate_hourly_report(self, current_balance: float) -> str:
        """Generate hourly cumulative report."""
        lines = []
        lines.append("═" * 60)
        lines.append("  HOURLY PERFORMANCE REPORT — Demo Mode")
        lines.append("═" * 60)
        
        # Period info
        duration_minutes = int(
            (datetime.utcnow() - self.hourly_start_time).total_seconds() / 60
        )
        lines.append(f"  Period:           {self.hourly_start_time.strftime('%H:%M')} - "
                    f"{datetime.utcnow().strftime('%H:%M')} UTC")
        lines.append(f"  Duration:         {duration_minutes} minutes")
        lines.append("")
        
        # Session stats
        lines.append("  ─── SESSION STATS ───")
        lines.append(f"  Sessions observed:     {self.hourly_sessions_observed}")
        lines.append(f"  Sessions traded:       {self.hourly_sessions_traded}")
        skipped = self.hourly_sessions_observed - self.hourly_sessions_traded
        if skipped > 0:
            lines.append(f"  Sessions skipped:      {skipped} (AI said HOLD)")
        lines.append("")
        
        # Trade stats
        lines.append("  ─── TRADE STATS ───")
        lines.append(f"  Total trades:          {len(self.hourly_closed_positions)}")
        
        winning = sum(1 for cp in self.hourly_closed_positions if cp.net_pnl > 0)
        losing = sum(1 for cp in self.hourly_closed_positions if cp.net_pnl < 0)
        breakeven = sum(1 for cp in self.hourly_closed_positions if cp.net_pnl == 0)
        
        if len(self.hourly_closed_positions) > 0:
            lines.append(
                f"  Winning trades:        {winning} "
                f"({winning/len(self.hourly_closed_positions)*100:.1f}%)"
            )
            lines.append(
                f"  Losing trades:         {losing} "
                f"({losing/len(self.hourly_closed_positions)*100:.1f}%)"
            )
            if breakeven > 0:
                lines.append(f"  Break-even trades:     {breakeven}")
        lines.append("")
        
        # P&L
        gross_profit = sum(cp.net_pnl for cp in self.hourly_closed_positions if cp.net_pnl > 0)
        gross_loss = sum(cp.net_pnl for cp in self.hourly_closed_positions if cp.net_pnl < 0)
        total_fees = sum(cp.entry_fee + cp.exit_fee for cp in self.hourly_closed_positions)
        net_pnl = gross_profit + gross_loss
        
        lines.append("  ─── P&L ───")
        lines.append(f"  Gross profit:          ${gross_profit:+.2f}")
        lines.append(f"  Gross loss:            ${gross_loss:+.2f}")
        lines.append(f"  Total fees:            -${total_fees:.2f}")
        lines.append(f"  Net P&L:               ${net_pnl:+.2f}")
        
        lines.append("")
        
        # Balance
        pnl_pct = (
            (current_balance - self.hourly_start_balance) /
            self.hourly_start_balance * 100
            if self.hourly_start_balance > 0 else 0
        )
        
        lines.append("  ─── BALANCE ───")
        lines.append(f"  Starting:              ${self.hourly_start_balance:.2f}")
        lines.append(f"  Ending:                ${current_balance:.2f}")
        lines.append(f"  Return:                {pnl_pct:+.2f}%")
        
        lines.append("")
        
        # Risk metrics
        if self.hourly_closed_positions:
            lines.append("  ─── RISK METRICS ───")
            
            largest_win = max(self.hourly_closed_positions, key=lambda cp: cp.net_pnl)
            largest_loss = min(self.hourly_closed_positions, key=lambda cp: cp.net_pnl)
            
            lines.append(
                f"  Largest win:           ${largest_win.net_pnl:+.2f} "
                f"(Session {largest_win.exit_time.strftime('%H:%M')})"
            )
            lines.append(
                f"  Largest loss:          ${largest_loss.net_pnl:+.2f} "
                f"(Session {largest_loss.exit_time.strftime('%H:%M')})"
            )
            
            # Max drawdown
            max_drawdown = self._calculate_max_drawdown()
            lines.append(f"  Max drawdown:          ${max_drawdown:.2f}")
            
            # Profit factor
            if gross_loss != 0:
                profit_factor = abs(gross_profit / gross_loss)
                lines.append(f"  Profit factor:         {profit_factor:.2f}")
            else:
                lines.append(f"  Profit factor:         ∞ (no losses)")
            
            # Avg win/loss
            avg_win = gross_profit / winning if winning > 0 else 0
            avg_loss = gross_loss / losing if losing > 0 else 0
            lines.append(f"  Avg win:               ${avg_win:.2f}")
            lines.append(f"  Avg loss:              ${avg_loss:.2f}")
            
            if avg_loss != 0:
                lines.append(f"  Win/loss ratio:        {abs(avg_win / avg_loss):.2f}")
            
            # Expectancy
            expectancy = net_pnl / len(self.hourly_closed_positions)
            lines.append(f"  Expectancy:            ${expectancy:.2f} per trade")
            
            lines.append("")
            
            # Timing
            hold_times = [cp.hold_duration_seconds for cp in self.hourly_closed_positions]
            lines.append("  ─── TIMING ───")
            lines.append(f"  Avg hold time:         {sum(hold_times)/len(hold_times):.0f}s")
            lines.append(f"  Shortest hold:         {min(hold_times):.0f}s")
            lines.append(f"  Longest hold:          {max(hold_times):.0f}s")
            
            force_exits = self.exit_reasons.get("force_exit", 0)
            lines.append(f"  Force exits:           {force_exits}")
            
            lines.append("")
        
        # AI Performance
        if self.total_ai_calls > 0:
            lines.append("  ─── AI PERFORMANCE ───")
            lines.append(f"  Total AI calls:        {self.total_ai_calls}")
            avg_response = self.total_ai_response_time_ms / self.total_ai_calls
            lines.append(f"  Avg response time:     {avg_response:.0f}ms")
            lines.append(f"  Timeouts:              {self.ai_timeouts}")
            lines.append(f"  Overrides by risk mgr: {self.overridden_decisions}")
            
            if self.overridden_decisions > 0:
                lines.append("  Override reasons:")
                for reason, count in self.override_reasons.items():
                    lines.append(f"    - {reason}: {count}")
            
            lines.append("")
            
            # Exit reasons
            lines.append("  ─── EXIT REASONS ───")
            exit_counts = [
                (reason, count) for reason, count in self.exit_reasons.items()
            ]
            exit_counts.sort(key=lambda x: x[1], reverse=True)
            
            for reason, count in exit_counts:
                lines.append(f"  {reason}: {count}")
        
        lines.append("═" * 60)
        
        return "\n".join(lines)
    
    def _calculate_max_drawdown(self) -> float:
        """
        Calculate maximum drawdown for the hourly period.
        
        Returns:
            Maximum drawdown in USDC
        """
        if not self.hourly_closed_positions:
            return 0.0
        
        balance = self.hourly_start_balance
        peak = balance
        max_dd = 0.0
        
        for cp in self.hourly_closed_positions:
            balance += cp.net_pnl
            if balance > peak:
                peak = balance
            
            drawdown = peak - balance
            if drawdown > max_dd:
                max_dd = drawdown
        
        return max_dd
    
    # ==============================================================================
    # Summary Stats
    # ==============================================================================
    
    def get_summary_stats(self, current_balance: float) -> Dict[str, Any]:
        """
        Get summary statistics for external use.
        
        Args:
            current_balance: Current balance
        
        Returns:
            Dictionary with summary stats
        """
        all_closed = self.hourly_closed_positions
        
        winning = sum(1 for cp in all_closed if cp.net_pnl > 0)
        losing = sum(1 for cp in all_closed if cp.net_pnl < 0)
        
        gross_profit = sum(cp.net_pnl for cp in all_closed if cp.net_pnl > 0)
        gross_loss = sum(cp.net_pnl for cp in all_closed if cp.net_pnl < 0)
        net_pnl = gross_profit + gross_loss
        
        return {
            "total_trades": len(all_closed),
            "winning_trades": winning,
            "losing_trades": losing,
            "win_rate": winning / len(all_closed) if all_closed else 0.0,
            "gross_profit": gross_profit,
            "gross_loss": gross_loss,
            "net_pnl": net_pnl,
            "total_fees": sum(cp.entry_fee + cp.exit_fee for cp in all_closed),
            "starting_balance": self.hourly_start_balance,
            "current_balance": current_balance,
            "roi_pct": (
                (current_balance - self.hourly_start_balance) /
                self.hourly_start_balance * 100
                if self.hourly_start_balance > 0 else 0
            ),
            "profit_factor": abs(gross_profit / gross_loss) if gross_loss != 0 else float('inf'),
            "max_drawdown": self._calculate_max_drawdown(),
            "total_ai_calls": self.total_ai_calls,
            "avg_ai_response_ms": (
                self.total_ai_response_time_ms / self.total_ai_calls
                if self.total_ai_calls > 0 else 0
            ),
            "ai_timeouts": self.ai_timeouts,
            "override_count": self.overridden_decisions,
        }
