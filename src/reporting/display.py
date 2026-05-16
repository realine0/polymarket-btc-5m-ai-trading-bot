"""
Console Display Functions for Polymarket BTC 5M Trading Bot.

This module provides formatted console output for:
- Live dashboard (updated every 5 seconds during session)
- Session end summary
- Hourly summary
- Helper functions for formatting

Implementation based on PART 9, Section 9.4 specification.
"""

import logging
from datetime import datetime
from typing import List, Optional, Dict, Any

logger = logging.getLogger(__name__)


# ==============================================================================
# Helper Functions
# ==============================================================================

def _pnl_str(pnl: float) -> str:
    """Format P&L with color indicator."""
    if pnl > 0:
        return f"+${pnl:.2f}"
    elif pnl < 0:
        return f"-${abs(pnl):.2f}"
    else:
        return "$0.00"


def _delta_str(delta: Optional[float]) -> str:
    """Format price delta from strike."""
    if delta is None:
        return "N/A"
    return f"{delta:+.2f}"


def _mom_str(momentum: Optional[float]) -> str:
    """Format momentum value."""
    if momentum is None:
        return "N/A"
    return f"${momentum:+.2f}"


def _position_line(position) -> str:
    """Format position line for display."""
    if position is None:
        return "None (no open position)"
    return (
        f"LONG {position.direction} — "
        f"{position.entry_size:.0f} shares @ ${position.entry_price:.3f} — "
        f"P&L {_pnl_str(position.unrealized_pnl)} — "
        f"held {position.hold_duration_seconds:.0f}s"
    )


# ==============================================================================
# Live Dashboard
# ==============================================================================

def print_live_dashboard(
    session,
    snapshot,
    position,
    stats,
    risk_status: Dict[str, Any],
    session_pnl: float,
    mode: str
):
    """
    Prints a compact live dashboard to terminal.
    Clears previous output and reprints.
    
    Args:
        session: SessionInfo object
        snapshot: MarketDataSnapshot object
        position: Optional Position object
        stats: CumulativeStats object
        risk_status: Dict with risk manager status
        session_pnl: Current session P&L
        mode: Bot mode ("demo" or "live")
    """
    try:
        price_data = snapshot.price_data if hasattr(snapshot, 'price_data') else snapshot
        yes_token = snapshot.yes_token if hasattr(snapshot, 'yes_token') else None
        no_token = snapshot.no_token if hasattr(snapshot, 'no_token') else None
        
        # Price data values
        chainlink_price = getattr(price_data, 'chainlink_price', 0)
        binance_price = getattr(price_data, 'binance_price', 0)
        
        # Calculate price delta from strike
        price_delta = chainlink_price - session.strike_price if chainlink_price else 0
        
        # Momentum
        momentum_10s = getattr(snapshot, 'momentum_30s', 0)
        
        # Token prices
        up_bid = yes_token.best_bid if yes_token and yes_token.best_bid else 0
        up_ask = yes_token.best_ask if yes_token and yes_token.best_ask else 0
        up_spread = yes_token.spread if yes_token and yes_token.spread else 0
        up_bid_depth = len(yes_token.bids) if yes_token and yes_token.bids else 0
        up_ask_depth = len(yes_token.asks) if yes_token and yes_token.asks else 0
        
        down_bid = no_token.best_bid if no_token and no_token.best_bid else 0
        down_ask = no_token.best_ask if no_token and no_token.best_ask else 0
        down_spread = no_token.spread if no_token and no_token.spread else 0
        down_bid_depth = len(no_token.bids) if no_token and no_token.bids else 0
        down_ask_depth = len(no_token.asks) if no_token and no_token.asks else 0
        
        # Data staleness
        is_stale = getattr(price_data, 'is_stale', False)
        
        output = f"""
╔══════════════════════════════════════════════════════════════╗
║  POLYMARKET BTC 5M BOT — {"DEMO" if mode == "demo" else "LIVE"}                           ║
╠══════════════════════════════════════════════════════════════╣
║  SESSION: Strike ${session.strike_price:,.2f}                         ║
║  Time Remaining: {session.time_remaining:.0f}s                                    ║
║  Status: {"ACTIVE" if session.is_tradeable else "CLOSING"}                                            ║
╠══════════════════════════════════════════════════════════════╣
║  BTC PRICE                                                  ║
║  Chainlink: ${chainlink_price:>10,.2f}   Binance: ${binance_price:>10,.2f} ║
║  vs Strike: {_delta_str(price_delta):>+10.2f}   Momentum: {_mom_str(momentum_10s):>8}/s    ║
╠══════════════════════════════════════════════════════════════╣
║  TOKENS          Bid        Ask      Spread    Depth(B/A)   ║
║  UP:          ${up_bid:>6.3f}    ${up_ask:>6.3f}    ${up_spread:>5.3f}    {up_bid_depth:.0f}/{up_ask_depth:.0f}     ║
║  DOWN:        ${down_bid:>6.3f}    ${down_ask:>6.3f}    ${down_spread:>5.3f}    {down_bid_depth:.0f}/{down_ask_depth:.0f}     ║
╠══════════════════════════════════════════════════════════════╣
║  POSITION: {_position_line(position)[:50]:<50} ║
╠══════════════════════════════════════════════════════════════╣
║  BALANCE: ${stats.current_balance:>10.2f}   Session P&L: {_pnl_str(session_pnl):>12}    ║
║  Daily P&L: {_pnl_str(stats.total_net_pnl):>12}   Win Rate: {stats.win_rate:>5.1%}              ║
║  Trades: {stats.total_trades}   W:{stats.winning_trades} L:{stats.losing_trades}   Streak: {stats.current_streak:>+d}           ║
╠══════════════════════════════════════════════════════════════╣
║  RISK: {"OK" if risk_status.get("can_trade", True) else "BLOCKED: " + risk_status.get("reason", "")}       ║
║  Connections: CL:{"OK" if not is_stale else "STALE"} BN:{"OK" if binance_price else "DOWN"} OB:{"OK" if up_bid else "DOWN"} ║
╚══════════════════════════════════════════════════════════════╝
"""
        # Clear screen and print
        print("\033[2J\033[H" + output)
        
    except Exception as e:
        logger.error(f"Error printing live dashboard: {e}")


# ==============================================================================
# Session Summary
# ==============================================================================

def print_session_summary(
    session,
    trades: List,
    session_pnl: float,
    stats,
    resolution: Optional[str]
):
    """
    Print session end summary.
    
    Args:
        session: SessionInfo object
        trades: List of ClosedPosition objects
        session_pnl: Total P&L for this session
        stats: CumulativeStats object
        resolution: Session resolution ("UP", "DOWN", or None)
    """
    try:
        output = f"""
┌──────────────────────────────────────────────────────────────┐
│  SESSION COMPLETE                                            │
│  Strike: ${session.strike_price:,.2f}                                     │
│  Time: {datetime.fromtimestamp(session.start_time).strftime('%H:%M:%S')} - {datetime.fromtimestamp(session.end_time).strftime('%H:%M:%S')}                                    │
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
        
        total_fees = sum(t.entry_fee + t.exit_fee for t in trades)
        output += f"""├──────────────────────────────────────────────────────────────┤
│  Session P&L: {_pnl_str(session_pnl):>10}   Fees: ${total_fees:>6.2f}          │
│  Balance: ${stats.current_balance:>10.2f}                                    │
├──────────────────────────────────────────────────────────────┤
│  CUMULATIVE: {stats.total_trades} trades │ {stats.win_rate:.1%} win rate │ P&L {_pnl_str(stats.total_net_pnl)} │
│  Runtime: {stats.runtime_hours:.1f}h │ ${stats.pnl_per_hour:.2f}/hr │ Max DD: {_pnl_str(-stats.max_drawdown)} │
└──────────────────────────────────────────────────────────────┘
"""
        print(output)
        
    except Exception as e:
        logger.error(f"Error printing session summary: {e}")


# ==============================================================================
# Hourly Summary
# ==============================================================================

def print_hourly_summary(stats, hourly_trades: List):
    """
    Print hourly summary report.
    
    Args:
        stats: CumulativeStats object
        hourly_trades: List of ClosedPosition objects from this hour
    """
    try:
        hourly_pnl = sum(t.net_pnl for t in hourly_trades)
        hourly_wins = sum(1 for t in hourly_trades if t.net_pnl > 0)
        hourly_losses = sum(1 for t in hourly_trades if t.net_pnl < 0)
        hourly_fees = sum(t.entry_fee + t.exit_fee for t in hourly_trades)
        
        output = f"""
╔══════════════════════════════════════════════════════════════╗
║  HOURLY REPORT — {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}                      ║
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
╠════════════════════════���═════════════════════════════════════╣
║  AI Performance:                                             ║
║    Decisions: {stats.ai_decisions_count:>5}   Avg Response: {stats.avg_ai_response_ms:>5.0f}ms            ║
║    BUY: {stats.ai_buy_count:>4}   SELL: {stats.ai_sell_count:>4}   HOLD: {stats.ai_hold_count:>4}   Overrides: {stats.ai_override_count:>3} ║
║    Timeouts: {stats.ai_timeout_count:>3}   Parse Errors: {stats.ai_parse_error_count:>3}                  ║
╚══════════════════════════════════════════════════════════════╝
"""
        print(output)
        
    except Exception as e:
        logger.error(f"Error printing hourly summary: {e}")


# ==============================================================================
# Shutdown Report
# ==============================================================================

def print_shutdown_report(stats, mode: str):
    """
    Print final shutdown report.
    
    Args:
        stats: CumulativeStats object
        mode: Bot mode ("demo" or "live")
    """
    print("\n")
    print("=" * 64)
    print("  BOT SHUTDOWN — FINAL REPORT")
    print("=" * 64)
    print(f"  Mode: {mode.upper()}")
    print(f"  Runtime: {stats.runtime_hours:.2f} hours")
    print(f"  Starting Balance: ${stats.starting_balance:.2f}")
    print(f"  Ending Balance:   ${stats.current_balance:.2f}")
    print(f"  Total P&L:        {_pnl_str(stats.total_net_pnl)} ({stats.total_return_pct:+.2%})")
    print(f"  P&L per Hour:     {_pnl_str(stats.pnl_per_hour)}")
    print(f"  Total Trades:     {stats.total_trades}")
    print(f"  Win Rate:         {stats.win_rate:.1%}")
    print(f"  Profit Factor:    {stats.profit_factor:.2f}")
    print(f"  Max Drawdown:     {_pnl_str(-stats.max_drawdown)} ({stats.max_drawdown_pct:.1%})")
    print(f"  Total Fees:       ${stats.total_fees_paid:.2f}")
    print(f"  Sessions Active:  {stats.sessions_active}")
    print(f"  Sessions Traded:  {stats.sessions_traded}")
    print(f"  AI Decisions:     {stats.ai_decisions_count}")
    print(f"  AI Avg Response:  {stats.avg_ai_response_ms:.0f}ms")
    print("=" * 64)


# ==============================================================================
# Trade Result
# ==============================================================================

def print_trade_result(closed):
    """
    Print single trade result inline.
    
    Args:
        closed: ClosedPosition object
    """
    emoji = "+" if closed.net_pnl > 0 else "-"
    print(
        f"  {emoji} {closed.direction:>4} | "
        f"${closed.entry_price:.3f} → ${closed.exit_price:.3f} | "
        f"{closed.exit_reason:<12} | "
        f"P&L {_pnl_str(closed.net_pnl)} ({closed.net_pnl_pct:+.1%}) | "
        f"held {closed.hold_duration_seconds:.0f}s"
    )
