"""
Reporting Module for Polymarket BTC 5M Trading Bot.

This module provides comprehensive reporting and performance tracking:
- Cumulative statistics tracking across all sessions
- Trade log storage (JSONL format)
- Daily summary reports (JSON format)
- Console display (live dashboard, session summary, hourly report)

Implementation based on PART 9 specification.

Classes:
    CumulativeStats: Tracks running statistics across sessions
    Reporter: Main reporter class with event handlers and file I/O

Functions:
    print_live_dashboard: Print live terminal dashboard
    print_session_summary: Print session end summary
    print_hourly_summary: Print hourly performance report
    print_shutdown_report: Print final shutdown report
    print_trade_result: Print single trade result
"""

from .stats import CumulativeStats
from .reporter import Reporter
from .display import (
    print_live_dashboard,
    print_session_summary,
    print_hourly_summary,
    print_shutdown_report,
    print_trade_result,
    _pnl_str,
    _delta_str,
    _mom_str,
    _position_line,
)

__all__ = [
    "CumulativeStats",
    "Reporter",
    "print_live_dashboard",
    "print_session_summary",
    "print_hourly_summary",
    "print_shutdown_report",
    "print_trade_result",
    "_pnl_str",
    "_delta_str",
    "_mom_str",
    "_position_line",
]
