"""
Live Dashboard for Polymarket BTC 5M Trading Bot.

Uses the Rich library to display a real-time updating dashboard
showing market data, positions, and trading decisions.

Replaces log spam with a clean, organized UI.
"""

import logging
from datetime import datetime, timezone
from typing import Optional
from dataclasses import dataclass

try:
    from rich.live import Live
    from rich.table import Table
    from rich.console import Console
    from rich.layout import Layout
    from rich.panel import Panel
    from rich.text import Text
    from rich.align import Align
    RICH_AVAILABLE = True
except ImportError:
    RICH_AVAILABLE = False
    Live = None
    Table = None
    Console = None

from .models import SessionInfo, Position, OrderBook


logger = logging.getLogger(__name__)


@dataclass
class DashboardState:
    """Current state for the dashboard."""
    # Session info
    session_id: str = "No session"
    strike_price: float = 0.0
    time_remaining: float = 0.0
    
    # Price data
    current_btc_price: float = 0.0
    price_delta: float = 0.0
    price_delta_pct: float = 0.0
    
    # Momentum
    momentum_10s: Optional[float] = None
    momentum_30s: Optional[float] = None
    momentum_60s: Optional[float] = None
    
    # Score/Decision
    current_score: Optional[float] = None
    score_threshold: float = 0.65
    last_action: str = "HOLD"
    last_direction: Optional[str] = None
    last_reason: str = ""
    
    # Position
    has_position: bool = False
    position_direction: Optional[str] = None
    position_entry_price: float = 0.0
    position_size: float = 0.0
    position_unrealized_pnl: float = 0.0
    position_unrealized_pnl_pct: float = 0.0
    
    # Balance/P&L
    balance: float = 100.0
    session_start_balance: float = 100.0
    session_pnl: float = 0.0
    session_pnl_pct: float = 0.0
    total_pnl: float = 0.0
    
    # Order book
    up_bid: Optional[float] = None
    up_ask: Optional[float] = None
    up_spread: Optional[float] = None
    down_bid: Optional[float] = None
    down_ask: Optional[float] = None
    down_spread: Optional[float] = None
    
    # Timing
    last_update: float = 0.0
    next_evaluation_in: float = 0.0
    
    # Mode
    mode: str = "demo"


class LiveDashboard:
    """
    Live trading dashboard using Rich.
    
    Replaces console log spam with a clean, updating table layout.
    """
    
    def __init__(self, enabled: bool = True):
        """
        Initialize the live dashboard.
        
        Args:
            enabled: Whether to display the dashboard (False for headless mode)
        """
        self.enabled = enabled and RICH_AVAILABLE
        self.console = Console() if self.enabled else None
        self.live: Optional[Live] = None
        self.state = DashboardState()
        
        if self.enabled:
            logger.info("Live dashboard enabled (log output will be hidden)")
            # Redirect logs to file only
            self._setup_file_only_logging()
        else:
            logger.info("Live dashboard disabled (logs will show in console)")
    
    def _setup_file_only_logging(self) -> None:
        """Configure logging to write to files only, not console."""
        # Remove existing console handlers
        root_logger = logging.getLogger()
        for handler in root_logger.handlers[:]:
            if isinstance(handler, logging.StreamHandler) and not hasattr(handler, 'baseFilename'):
                root_logger.removeHandler(handler)
    
    def start(self) -> None:
        """Start the live dashboard display."""
        if not self.enabled:
            return
        
        try:
            self.live = Live(self._generate_display(), refresh_per_second=2)
            self.live.start()
            logger.info("Live dashboard started")
        except Exception as e:
            logger.error(f"Failed to start live dashboard: {e}")
            self.enabled = False
    
    def stop(self) -> None:
        """Stop the live dashboard display."""
        if self.live:
            try:
                self.live.stop()
                logger.info("Live dashboard stopped")
            except Exception as e:
                logger.error(f"Error stopping dashboard: {e}")
    
    def update(self, **kwargs) -> None:
        """
        Update dashboard state.
        
        Args:
            **kwargs: State fields to update
        """
        for key, value in kwargs.items():
            if hasattr(self.state, key):
                setattr(self.state, key, value)
        
        # Update timestamp
        self.state.last_update = datetime.now(timezone.utc).timestamp()
        
        if self.live:
            self.live.update(self._generate_display())
    
    def _generate_display(self) -> Layout:
        """Generate the Rich layout for current state."""
        layout = Layout()
        
        layout.split_column(
            Layout(name="header", size=3),
            Layout(name="body"),
            Layout(name="footer", size=3),
        )
        
        # Header
        layout["header"].update(self._generate_header())
        
        # Body
        layout["body"].split_row(
            Layout(name="left"),
            Layout(name="right"),
        )
        layout["body"]["left"].split_column(
            Layout(name="price"),
            Layout(name="position"),
        )
        layout["body"]["right"].split_column(
            Layout(name="orderbook"),
            Layout(name="decision"),
        )
        
        layout["body"]["left"]["price"].update(self._generate_price_panel())
        layout["body"]["left"]["position"].update(self._generate_position_panel())
        layout["body"]["right"]["orderbook"].update(self._generate_orderbook_panel())
        layout["body"]["right"]["decision"].update(self._generate_decision_panel())
        
        # Footer
        layout["footer"].update(self._generate_footer())
        
        return layout
    
    def _generate_header(self) -> Panel:
        """Generate header panel."""
        mode_color = "bold red" if self.state.mode == "live" else "bold yellow"
        header_text = Text()
        header_text.append("POLYMARKET BTC 5M TRADING BOT", style="bold cyan")
        header_text.append(" | ", style="dim")
        header_text.append(f"{self.state.mode.upper()} MODE", style=mode_color)
        header_text.append(" | ", style="dim")
        header_text.append(f"Session: {self.state.session_id[:16]}...", style="dim")
        
        return Panel(
            Align.center(header_text),
            style="on blue",
        )
    
    def _generate_price_panel(self) -> Panel:
        """Generate price/momentum panel."""
        table = Table(show_header=False, box=None, pad_edge=False)
        table.add_column("Metric", style="dim")
        table.add_column("Value", justify="right")
        
        # BTC Price
        price_color = "green" if self.state.price_delta > 0 else "red"
        table.add_row(
            "BTC Price",
            Text(f"${self.state.current_btc_price:,.2f}", style=price_color)
        )
        
        # Strike
        table.add_row(
            "Strike Price",
            f"${self.state.strike_price:,.2f}"
        )
        
        # Delta
        delta_color = "green" if self.state.price_delta > 0 else "red"
        table.add_row(
            "Price Delta",
            Text(f"{self.state.price_delta:+.2f} ({self.state.price_delta_pct:+.2f}%)", style=delta_color)
        )
        
        # Time remaining
        time_color = "green" if self.state.time_remaining > 60 else "yellow" if self.state.time_remaining > 20 else "red"
        table.add_row(
            "Time Remaining",
            Text(f"{self.state.time_remaining:.0f}s", style=time_color)
        )
        
        # Momentum
        mom10 = self._format_momentum(self.state.momentum_10s)
        mom30 = self._format_momentum(self.state.momentum_30s)
        mom60 = self._format_momentum(self.state.momentum_60s)
        
        table.add_row("Momentum 10s", mom10)
        table.add_row("Momentum 30s", mom30)
        table.add_row("Momentum 60s", mom60)
        
        return Panel(table, title="[BTC Price & Momentum]", border_style="dim")
    
    def _generate_position_panel(self) -> Panel:
        """Generate position panel."""
        if not self.state.has_position:
            content = Align.center(Text("No Position", style="dim cyan"))
            return Panel(content, title="[Position]", border_style="dim")
        
        table = Table(show_header=False, box=None, pad_edge=False)
        table.add_column("Metric", style="dim")
        table.add_column("Value", justify="right")
        
        direction_color = "green" if self.state.position_direction == "UP" else "red"
        table.add_row(
            "Direction",
            Text(self.state.position_direction or "", style=direction_color)
        )
        table.add_row("Entry Price", f"${self.state.position_entry_price:.4f}")
        table.add_row("Shares", f"{self.state.position_size:.0f}")
        
        pnl_color = "green" if self.state.position_unrealized_pnl > 0 else "red"
        table.add_row(
            "Unrealized P&L",
            Text(f"${self.state.position_unrealized_pnl:+.2f}", style=pnl_color)
        )
        table.add_row(
            "P&L %",
            Text(f"{self.state.position_unrealized_pnl_pct:+.1f}%", style=pnl_color)
        )
        
        return Panel(table, title=f"[Position - {self.state.position_direction}]", border_style=direction_color.lower())
    
    def _generate_orderbook_panel(self) -> Panel:
        """Generate order book panel."""
        table = Table(title="Token Prices")
        table.add_column("Token", style="dim")
        table.add_column("Bid", justify="right")
        table.add_column("Ask", justify="right")
        table.add_column("Spread", justify="right")
        
        # UP token
        up_bid = f"${self.state.up_bid:.4f}" if self.state.up_bid else "N/A"
        up_ask = f"${self.state.up_ask:.4f}" if self.state.up_ask else "N/A"
        up_spread = f"{self.state.up_spread:.4f}" if self.state.up_spread else "N/A"
        table.add_row("UP", up_bid, up_ask, up_spread, style="on green")
        
        # DOWN token
        down_bid = f"${self.state.down_bid:.4f}" if self.state.down_bid else "N/A"
        down_ask = f"${self.state.down_ask:.4f}" if self.state.down_ask else "N/A"
        down_spread = f"{self.state.down_spread:.4f}" if self.state.down_spread else "N/A"
        table.add_row("DOWN", down_bid, down_ask, down_spread, style="on red")
        
        return Panel(table, title="[Order Book]", border_style="dim")
    
    def _generate_decision_panel(self) -> Panel:
        """Generate decision/score panel."""
        table = Table(show_header=False, box=None, pad_edge=False)
        table.add_column("Metric", style="dim")
        table.add_column("Value", justify="right")
        
        # Score
        score = self.state.current_score
        score_color = "green" if score and score > 0 else "red" if score and score < 0 else "dim"
        score_text = f"{score:+.3f}" if score is not None else "N/A"
        table.add_row(
            "Current Score",
            Text(score_text, style=score_color)
        )
        
        # Threshold
        table.add_row(
            "Score Threshold",
            f"{self.state.score_threshold:.3f}"
        )
        
        # Last action
        action = self.state.last_action
        direction = self.state.last_direction or ""
        action_color = "green" if action == "BUY" else "red" if action == "SELL" else "dim"
        table.add_row(
            "Last Action",
            Text(f"{action} {direction}", style=action_color)
        )
        
        # Reason
        reason = self.state.last_reason[:40] + "..." if len(self.state.last_reason) > 40 else self.state.last_reason
        table.add_row("Reason", Text(reason, style="dim"))
        
        return Panel(table, title="[Decision]", border_style="dim")
    
    def _generate_footer(self) -> Panel:
        """Generate footer panel with P&L."""
        table = Table(show_header=False, box=None, pad_edge=False)
        table.add_column("Metric", style="dim")
        table.add_column("Value", justify="right")
        
        balance_color = "cyan"
        table.add_row(
            "Balance",
            Text(f"${self.state.balance:.2f}", style=balance_color)
        )
        
        session_pnl_color = "green" if self.state.session_pnl > 0 else "red"
        table.add_row(
            "Session P&L",
            Text(f"${self.state.session_pnl:+.2f} ({self.state.session_pnl_pct:+.1f}%)", style=session_pnl_color)
        )
        
        total_pnl_color = "green" if self.state.total_pnl > 0 else "red"
        table.add_row(
            "Total P&L",
            Text(f"${self.state.total_pnl:+.2f}", style=total_pnl_color)
        )
        
        # Next update
        next_update = self.state.next_evaluation_in
        time_color = "dim"
        table.add_row(
            "Next Update",
            Text(f"{next_update:.1f}s", style=time_color)
        )
        
        return Panel(Align.center(table), style="on dark_blue")
    
    def _format_momentum(self, value: Optional[float]) -> Text:
        """Format momentum value with color."""
        if value is None:
            return Text("N/A", style="dim")
        
        color = "green" if value > 0 else "red" if value < 0 else "dim"
        return Text(f"{value:+.1f}/s", style=color)
    
    def log_decision(
        self,
        action: str,
        direction: Optional[str],
        score: Optional[float],
        reasoning: str,
    ) -> None:
        """
        Log a trading decision to the dashboard.
        
        Also logs to file at INFO level.
        
        Args:
            action: BUY, SELL, or HOLD
            direction: UP or DOWN for BUY actions
            score: The decision score
            reasoning: Human-readable reason
        """
        self.last_action = action
        self.last_direction = direction
        self.current_score = score
        self.last_reason = reasoning
        
        # Also log to file (still appears in logs/)
        action_str = f"{action} {direction}" if direction else action
        logger.info(f"[FAST] {action_str} | score={score:+.3f} | {reasoning}")
    
    def update_from_snapshot(
        self,
        snapshot,
        session: Optional[SessionInfo],
        position: Optional[Position],
        balance: float,
        session_start_balance: float,
        session_pnl: float,
        total_pnl: float,
    ) -> None:
        """
        Update dashboard from market snapshot.
        
        Args:
            snapshot: MarketDataSnapshot from data collector
            session: Current session info
            position: Current position if any
            balance: Current balance
            session_start_balance: Balance at session start
            session_pnl: Session P&L
            total_pnl: Total P&L across all sessions
        """
        if not self.enabled:
            return
        
        # Session info
        if session:
            self.session_id = session.condition_id
            self.strike_price = session.strike_price
            self.time_remaining = session.time_remaining
        
        # Price data
        self.current_btc_price = snapshot.chainlink_price or 0.0
        self.price_delta = self.current_btc_price - self.strike_price
        self.price_delta_pct = (self.price_delta / self.strike_price * 100) if self.strike_price > 0 else 0.0
        
        # Momentum
        self.momentum_10s = snapshot.price_momentum_10s
        self.momentum_30s = snapshot.price_momentum_30s
        self.momentum_60s = snapshot.price_momentum_60s
        
        # Position
        self.has_position = position is not None and position.is_open
        if self.has_position and position:
            self.position_direction = position.direction
            self.position_entry_price = position.entry_price
            self.position_size = position.entry_size
            self.position_unrealized_pnl = position.unrealized_pnl
            self.position_unrealized_pnl_pct = position.unrealized_pnl_pct * 100
        
        # Balance/P&L
        self.balance = balance
        self.session_start_balance = session_start_balance
        self.session_pnl = session_pnl
        self.session_pnl_pct = (session_pnl / session_start_balance * 100) if session_start_balance > 0 else 0.0
        self.total_pnl = total_pnl
        
        # Order book
        self.up_bid = snapshot.up_best_bid
        self.up_ask = snapshot.up_best_ask
        self.up_spread = snapshot.up_spread
        self.down_bid = snapshot.down_best_bid
        self.down_ask = snapshot.down_best_ask
        self.down_spread = snapshot.down_spread
        
        # Timing
        self.last_update = datetime.now(timezone.utc).timestamp()
        self.next_evaluation_in = 0.1  # ~100ms until next evaluation


def create_dashboard(enabled: bool = True) -> Optional[LiveDashboard]:
    """
    Create a live dashboard instance.
    
    Args:
        enabled: Whether to enable the dashboard
    
    Returns:
        LiveDashboard instance or None if disabled/unavailable
    """
    if not RICH_AVAILABLE:
        logger.warning("Rich library not installed, dashboard disabled")
        return None
    
    return LiveDashboard(enabled=enabled)
