"""
Data models and dataclasses for the Polymarket BTC 5M Trading Bot.

This module defines all data structures used throughout the bot.
Dataclasses are NOT frozen — state mutation is expected.
"""

from dataclasses import dataclass, field
from typing import Optional, Literal
from datetime import datetime
from enum import Enum


class OrderType(Enum):
    """Order types supported by Polymarket."""
    GTC = "GTC"  # Good-Til-Cancelled
    GTD = "GTD"  # Good-Til-Date
    FOK = "FOK"  # Fill-Or-Kill
    FAK = "FAK"  # Fill-And-Kill


class TokenSide(Enum):
    """Token side for binary markets."""
    YES = "YES"  # Up token
    NO = "NO"    # Down token


class TradeAction(Enum):
    """Actions the AI can recommend."""
    BUY = "buy"
    SELL = "sell"
    HOLD = "hold"
    EXIT = "exit"


class ConfidenceLevel(Enum):
    """AI confidence levels."""
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class SignatureType(Enum):
    """Signature types for Polymarket authentication."""
    EOA = 0  # Standalone wallet
    POLY_PROXY = 1  # Magic Link account
    GNOSIS_SAFE = 2  # Browser wallet with proxy


class SessionLifecycleState(Enum):
    """Session lifecycle states."""
    DISCOVERING = "discovering"  # No active session, looking for next
    LOADING = "loading"  # Session found, loading metadata
    ACTIVE = "active"  # Main trading phase
    CLOSING = "closing"  # Force exit time, closing positions
    COMPLETED = "completed"  # Session ended, waiting for next


@dataclass
class TokenID:
    """Token IDs for a binary market."""
    yes_token_id: str
    no_token_id: str


@dataclass
class BTCTick:
    """A single BTC price tick from a data source."""
    source: str  # "chainlink" or "binance"
    price: float
    timestamp: float  # Unix timestamp
    received_at: float = field(default_factory=lambda: datetime.now().timestamp())


@dataclass
class PriceData:
    """Aggregated price data from multiple sources."""
    chainlink_price: Optional[float] = None
    chainlink_timestamp: Optional[float] = None
    binance_price: Optional[float] = None
    binance_timestamp: Optional[float] = None
    last_update: float = field(default_factory=lambda: datetime.now().timestamp())
    is_stale: bool = False


@dataclass
class OrderBookLevel:
    """A single level in the order book."""
    price: float
    size: float


@dataclass
class OrderBook:
    """Order book for a token."""
    token_id: str
    side: TokenSide
    bids: list[OrderBookLevel] = field(default_factory=list)
    asks: list[OrderBookLevel] = field(default_factory=list)
    best_bid: Optional[float] = None
    best_ask: Optional[float] = None
    midpoint: Optional[float] = None
    last_update: float = field(default_factory=lambda: datetime.now().timestamp())

    @property
    def spread(self) -> Optional[float]:
        """Calculate the bid-ask spread."""
        if self.best_bid is not None and self.best_ask is not None:
            return self.best_ask - self.best_bid
        return None


@dataclass
class SessionInfo:
    """Information about a BTC 5-minute session market."""
    condition_id: str
    question_id: str
    question: str
    market_slug: str
    strike_price: float
    start_time: float  # Unix timestamp
    end_time: float    # Unix timestamp
    token_ids: TokenID
    up_token_id: str
    down_token_id: str
    tick_size: str
    min_order_size: float
    neg_risk: bool = False
    fee_rate_bps: int = 0
    seconds_delay: int = 0
    is_active: bool = True
    accepting_orders: bool = True
    automatically_resolved: bool = True
    automatically_active: bool = False
    clear_book_on_start: bool = False
    manual_activation: bool = False

    @property
    def seconds_remaining(self) -> float:
        """Calculate seconds remaining until session end."""
        remaining = self.end_time - datetime.now().timestamp()
        return max(0.0, remaining)

    @property
    def time_remaining(self) -> float:
        """Alias for seconds_remaining - seconds until session end."""
        return self.seconds_remaining

    @property
    def force_exit_time(self) -> float:
        """Calculate the timestamp when positions must be forcibly closed."""
        return self.end_time - 20.0  # 20 seconds before end

    @property
    def is_force_exit_time(self) -> bool:
        """Check if we've reached force exit time."""
        return datetime.now().timestamp() >= self.force_exit_time

    @property
    def is_expired(self) -> bool:
        """Check if session has expired."""
        return datetime.now().timestamp() >= self.end_time

    @property
    def session_duration_seconds(self) -> int:
        """Get session duration in seconds (should be ~300)."""
        return int(self.end_time - self.start_time)

    @property
    def is_tradeable(self) -> bool:
        """Check if session is currently tradeable."""
        return (
            self.accepting_orders
            and not self.is_expired
            and not self.is_force_exit_time
        )


@dataclass
class Position:
    """
    Current position state for a token.
    
    This is the detailed position model from PART 6 spec.
    """
    direction: str  # "UP" or "DOWN"
    token_id: str
    condition_id: str
    entry_price: float
    entry_size: float  # Number of shares
    entry_cost: float  # Total USDC spent (entry_price * entry_size)
    entry_fee: float
    entry_time: datetime
    entry_order_id: Optional[str] = None
    current_price: float = 0.0
    unrealized_pnl: float = 0.0
    take_profit_price: Optional[float] = None
    stop_loss_price: Optional[float] = None
    max_hold_until: Optional[datetime] = None
    is_open: bool = True
    _pending_confirmation: bool = False

    @property
    def unrealized_pnl_pct(self) -> float:
        if self.entry_cost == 0:
            return 0.0
        return self.unrealized_pnl / self.entry_cost

    @property
    def hold_duration_seconds(self) -> float:
        return (datetime.utcnow() - self.entry_time).total_seconds()

    def update_current_price(self, best_bid: float) -> None:
        """Update unrealized P&L based on current best bid (exit price)."""
        self.current_price = best_bid
        gross_exit_value = best_bid * self.entry_size
        estimated_exit_fee = self._calculate_fee(best_bid, self.entry_size)
        self.unrealized_pnl = gross_exit_value - self.entry_cost - self.entry_fee - estimated_exit_fee

    def _calculate_fee(self, price: float, size: float) -> float:
        """Crypto fee formula: C * p * 0.25 * (p * (1-p))^2"""
        return size * price * 0.25 * (price * (1 - price)) ** 2


@dataclass
class ClosedPosition:
    """Record of a completed trade."""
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
    exit_reason: str  # "take_profit", "stop_loss", "max_hold", "force_exit", "ai_sell", "stale_data_exit"
    net_pnl: float
    net_pnl_pct: float
    hold_duration_seconds: float
    was_demo: bool
    condition_id: Optional[str] = None
    token_id: Optional[str] = None


@dataclass
class TradeDecision:
    """Trade decision from AI Engine."""
    action: str  # "BUY", "SELL", "HOLD"
    direction: Optional[str] = None  # "UP" or "DOWN" for BUY
    size_pct: Optional[float] = None  # Fraction of balance to use
    take_profit_price: Optional[float] = None
    stop_loss_price: Optional[float] = None
    max_hold_seconds: Optional[int] = None
    confidence: str = "medium"  # "low", "medium", "high"
    order_type: str = "FOK"  # "FOK" or "FAK"
    reason: Optional[str] = None
    was_overridden: bool = False  # Set by Risk Manager if decision was modified
    override_reason: str = ""  # Explanation of any overrides applied
    ai_response_time_ms: int = 0  # AI response time in milliseconds
    timestamp: datetime = field(default_factory=datetime.utcnow)

    @property
    def reasoning(self) -> Optional[str]:
        """Alias for reason field."""
        return self.reason


@dataclass
class TradeConfig:
    """Trade configuration from AI decision."""
    action: TradeAction
    direction: Optional[TokenSide] = None
    size_pct: Optional[float] = None  # Percentage of balance to use
    take_profit: Optional[float] = None
    stop_loss: Optional[float] = None
    max_hold_time: Optional[float] = None  # Max seconds to hold
    confidence: ConfidenceLevel = ConfidenceLevel.MEDIUM
    order_type: OrderType = OrderType.FOK
    reason: Optional[str] = None


@dataclass
class Trade:
    """A completed trade (buy or sell)."""
    session_condition_id: str
    token_id: str
    side: TokenSide
    action: TradeAction  # BUY or SELL
    shares: float
    price: float
    usdc_value: float
    fee: float
    timestamp: float = field(default_factory=lambda: datetime.now().timestamp())
    order_id: Optional[str] = None  # Live mode only
    is_simulated: bool = True  # True in demo mode, False in live mode


@dataclass
class SessionPnL:
    """Profit/Loss tracking for a session."""
    session_condition_id: str
    starting_balance: float
    current_balance: float
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    total_fees_paid: float = 0.0
    net_profit: float = 0.0
    trades_count: int = 0
    winning_trades: int = 0
    losing_trades: int = 0

    @property
    def win_rate(self) -> float:
        """Calculate win rate percentage."""
        if self.trades_count == 0:
            return 0.0
        return (self.winning_trades / self.trades_count) * 100.0

    @property
    def roi_pct(self) -> float:
        """Calculate return on investment percentage."""
        if self.starting_balance == 0:
            return 0.0
        return (self.net_profit / self.starting_balance) * 100.0


@dataclass
class BotState:
    """Overall bot state."""
    mode: Literal["demo", "live"] = "demo"
    is_running: bool = False
    current_session: Optional[SessionInfo] = None
    balance: float = 100.0
    position: Optional[Position] = None
    session_start_balance: float = 100.0
    session_loss: float = 0.0
    hourly_start_balance: float = 100.0
    hourly_loss: float = 0.0
    last_heartbeat_rtds: float = 0.0
    last_heartbeat_clob: float = 0.0
    last_heartbeat_rest: float = 0.0
    last_ai_call: float = 0.0
    data_is_stale: bool = False


@dataclass
class AIResponse:
    """Parsed response from the AI model."""
    trade_config: TradeConfig
    raw_response: str
    processing_time_ms: float
    timestamp: float = field(default_factory=lambda: datetime.now().timestamp())


@dataclass
class WebSocketState:
    """State of a WebSocket connection."""
    url: str
    connected: bool = False
    last_ping: float = 0.0
    last_pong: float = 0.0
    reconnect_attempts: int = 0
    subscriptions: list[str] = field(default_factory=list)
    connection_time: Optional[float] = None


@dataclass
class OrderResult:
    """Result of an order placement attempt."""
    success: bool
    action: TradeAction
    token_id: str
    shares_filled: float
    price: float
    fee: float
    order_id: Optional[str] = None
    error_message: Optional[str] = None
    is_simulated: bool = True
    timestamp: float = field(default_factory=lambda: datetime.now().timestamp())


@dataclass
class BalanceAllowance:
    """Balance and allowance information."""
    usdc_balance: float  # Available USDC balance
    conditional_token_balance: dict[str, float]  # token_id -> balance
    usdc_allowance: float  # Approved USDC spending amount
    conditional_allowance: dict[str, float]  # token_id -> approved amount
    last_update: float = field(default_factory=lambda: datetime.now().timestamp())


@dataclass
class MarketDataSnapshot:
    """Complete market data snapshot for AI decision making."""
    session: SessionInfo
    price_data: PriceData
    yes_token: OrderBook
    no_token: OrderBook
    current_position: Optional[Position]
    bot_balance: float
    time_remaining: float
    momentum_30s: float  # Price change over last 30 seconds
    momentum_60s: float  # Price change over last 60 seconds
    volatility_estimate: float
    session_pnl: SessionPnL
    is_stale: bool = False


@dataclass
class HeartbeatInfo:
    """Heartbeat tracking information."""
    heartbeat_id: str = ""
    last_successful: float = 0.0
    failure_count: int = 0
    is_active: bool = False


# ==============================================================================
# Demo Mode Models (PART 8)
# ==============================================================================

@dataclass
class FillLevel:
    """A single price level fill in simulated order execution."""
    price: float
    size: float
    cumulative_shares: float


@dataclass
class SimulatedFill:
    """Result of a simulated order fill in demo mode."""
    direction: str  # "UP" or "DOWN"
    side: str  # "BUY" or "SELL"
    requested_shares: float
    filled_shares: float
    avg_fill_price: float
    total_cost: float  # Total USDC spent (BUY) or received (SELL)
    fee: float
    slippage: float  # Difference from best available price
    fill_levels: list[FillLevel]  # Breakdown by price level
    best_price_at_time: float  # Best ask (BUY) or best bid (SELL) at fill time
    limit_price: float
    order_type: str  # "FOK" or "FAK"
    timestamp: datetime
    was_partial: bool  # True if fill was partial


@dataclass
class BalanceHistoryEntry:
    """Single entry in balance history."""
    timestamp: datetime
    balance: float
    reason: str
