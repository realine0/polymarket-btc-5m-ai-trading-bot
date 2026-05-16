"""
Fast Trading Engine - Layer 1 of the two-layer decision system.

This module implements the FastTradingEngine which makes instant trading decisions
based on rules and configuration without waiting for AI responses.

The fast engine runs on every price update (~100ms) and evaluates:
1. Price position relative to strike
2. Momentum indicators (10s, 30s, 60s rolling windows)
3. Order book spread and depth
4. Pre-configured strategy parameters from AI Strategist

Key principle: NO AI calls during active trading. AI is only called at session
start to generate the strategy configuration.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional, Literal
from collections import deque
from enum import Enum

from .models import (
    SessionInfo,
    Position,
    OrderBook,
    PriceData,
    TradeDecision,
    TokenSide,
)


logger = logging.getLogger(__name__)


# ==============================================================================
# Strategy Configuration (set by AI Strategist at session start)
# ==============================================================================

@dataclass
class FastEngineConfig:
    """
    Configuration for the Fast Trading Engine.
    
    This is set by the AI Strategist at session start based on:
    - Recent session performance
    - Current market conditions
    - Time of day volatility patterns
    - Current order book depth
    """
    # Core aggressiveness parameters
    aggressiveness: float = 0.7  # 0-1 scale, higher = more aggressive
    momentum_threshold: float = 0.05  # $/s minimum momentum to act
    entry_delay_seconds: int = 30  # wait N seconds into session before trading
    
    # Position sizing and limits
    max_position_pct: float = 0.25  # 25% of balance
    take_profit_pct: float = 0.12  # exit at 12% gain
    stop_loss_pct: float = 0.08  # exit at 8% loss
    max_trades_per_session: int = 3
    
    # Decision weights (must sum to ~1.0)
    momentum_direction_weight: float = 0.6  # weight for momentum signal
    price_vs_strike_weight: float = 0.4  # weight for price position signal
    min_confidence_score: float = 0.65  # minimum score to enter trade
    
    # Order book and spread rules
    min_spread: float = 0.015  # DEPRECATED: Not currently used (tight spreads are good)
    max_spread: float = 0.15  # maximum spread before holding (wide spreads are expensive)
    min_liquidity_shares: float = 100.0  # minimum shares at best 3 levels
    
    # Risk management
    cooldown_after_loss_seconds: int = 30
    reduce_size_after_losses: int = 2  # reduce size after N consecutive losses
    size_reduction_factor: float = 0.5  # reduce to this percentage
    
    # Timing rules
    min_entry_seconds_remaining: int = 45  # don't enter with less time
    early_exit_seconds: int = 20  # force exit this many seconds before end
    
    # Order type preference
    prefer_fok: bool = True  # use FOK (safer) vs FAK (partial fills)
    
    # Strategy mode
    strategy_mode: str = "hybrid"  # "momentum", "price_position", or "hybrid"
    low_volatility_threshold: float = 0.1  # $/s threshold to switch to price-position mode
    price_position_min_distance_pct: float = 0.05  # 0.05% min distance from strike
    
    # Metadata
    generated_at: datetime = field(default_factory=datetime.utcnow)
    generated_by: str = "ai_strategist"  # or "default"
    
    def to_dict(self) -> dict:
        """Convert to dictionary for logging/serialization."""
        return {
            "aggressiveness": self.aggressiveness,
            "momentum_threshold": self.momentum_threshold,
            "entry_delay_seconds": self.entry_delay_seconds,
            "max_position_pct": self.max_position_pct,
            "take_profit_pct": self.take_profit_pct,
            "stop_loss_pct": self.stop_loss_pct,
            "max_trades_per_session": self.max_trades_per_session,
            "momentum_direction_weight": self.momentum_direction_weight,
            "price_vs_strike_weight": self.price_vs_strike_weight,
            "min_confidence_score": self.min_confidence_score,
            "min_spread": self.min_spread,
            "max_spread": self.max_spread,
            "min_liquidity_shares": self.min_liquidity_shares,
            "cooldown_after_loss_seconds": self.cooldown_after_loss_seconds,
            "reduce_size_after_losses": self.reduce_size_after_losses,
            "size_reduction_factor": self.size_reduction_factor,
            "min_entry_seconds_remaining": self.min_entry_seconds_remaining,
            "early_exit_seconds": self.early_exit_seconds,
            "prefer_fok": self.prefer_fok,
            "strategy_mode": self.strategy_mode,
            "low_volatility_threshold": self.low_volatility_threshold,
            "price_position_min_distance_pct": self.price_position_min_distance_pct,
            "generated_at": self.generated_at.isoformat(),
            "generated_by": self.generated_by,
        }
    
    @classmethod
    def from_dict(cls, data: dict) -> "FastEngineConfig":
        """Create from dictionary."""
        return cls(
            aggressiveness=data.get("aggressiveness", 0.7),
            momentum_threshold=data.get("momentum_threshold", 0.05),
            entry_delay_seconds=data.get("entry_delay_seconds", 30),
            max_position_pct=data.get("max_position_pct", 0.25),
            take_profit_pct=data.get("take_profit_pct", 0.12),
            stop_loss_pct=data.get("stop_loss_pct", 0.08),
            max_trades_per_session=data.get("max_trades_per_session", 3),
            momentum_direction_weight=data.get("momentum_direction_weight", 0.6),
            price_vs_strike_weight=data.get("price_vs_strike_weight", 0.4),
            min_confidence_score=data.get("min_confidence_score", 0.65),
            min_spread=data.get("min_spread", 0.02),
            max_spread=data.get("max_spread", 0.15),
            min_liquidity_shares=data.get("min_liquidity_shares", 100.0),
            cooldown_after_loss_seconds=data.get("cooldown_after_loss_seconds", 30),
            reduce_size_after_losses=data.get("reduce_size_after_losses", 2),
            size_reduction_factor=data.get("size_reduction_factor", 0.5),
            min_entry_seconds_remaining=data.get("min_entry_seconds_remaining", 45),
            early_exit_seconds=data.get("early_exit_seconds", 20),
            prefer_fok=data.get("prefer_fok", True),
            strategy_mode=data.get("strategy_mode", "hybrid"),
            low_volatility_threshold=data.get("low_volatility_threshold", 0.1),
            price_position_min_distance_pct=data.get("price_position_min_distance_pct", 0.05),
        )


@dataclass
class FastEngineDecision:
    """Decision from the Fast Trading Engine."""
    action: Literal["BUY", "SELL", "HOLD"]
    direction: Optional[Literal["UP", "DOWN"]]  # Required for BUY
    size_pct: float
    confidence: float  # 0.0 to 1.0
    reasoning: str
    decision_time_ms: float
    timestamp: datetime
    
    # Exit-specific fields
    exit_reason: Optional[str] = None  # "take_profit", "stop_loss", "force_exit", etc.


class MomentumCalculator:
    """
    Calculates price momentum over multiple time windows.
    
    Uses circular buffers to track price history and calculate
    momentum in real-time with minimal overhead.
    """
    
    def __init__(self):
        self.price_history_10s: deque = deque(maxlen=10)  # 10 samples ~1s each
        self.price_history_30s: deque = deque(maxlen=30)  # 30 samples ~1s each
        self.price_history_60s: deque = deque(maxlen=60)  # 60 samples ~1s each
        self._last_update: Optional[float] = None
    
    def update(self, price: float, timestamp: float) -> None:
        """
        Update price history with new price point.
        
        Args:
            price: Current BTC price
            timestamp: Unix timestamp
        """
        if self._last_update is None or timestamp - self._last_update >= 1.0:
            # Add sample (at most once per second)
            self.price_history_10s.append((price, timestamp))
            self.price_history_30s.append((price, timestamp))
            self.price_history_60s.append((price, timestamp))
            self._last_update = timestamp
    
    def get_momentum_10s(self) -> Optional[float]:
        """Get momentum over last 10 seconds ($/s)."""
        return self._calculate_momentum(self.price_history_10s)
    
    def get_momentum_30s(self) -> Optional[float]:
        """Get momentum over last 30 seconds ($/s)."""
        return self._calculate_momentum(self.price_history_30s)
    
    def get_momentum_60s(self) -> Optional[float]:
        """Get momentum over last 60 seconds ($/s)."""
        return self._calculate_momentum(self.price_history_60s)
    
    def _calculate_momentum(self, history: deque) -> Optional[float]:
        """
        Calculate momentum as price change per second.
        
        Returns None if insufficient data.
        """
        if len(history) < 2:
            return None
        
        oldest_price, oldest_time = history[0]
        newest_price, newest_time = history[-1]
        
        time_delta = newest_time - oldest_time
        if time_delta < 1.0:
            return None
        
        price_delta = newest_price - oldest_price
        return price_delta / time_delta
    
    def get_momentum_signal(self) -> Optional[Literal["UP", "DOWN", "NEUTRAL"]]:
        """
        Get momentum-based directional signal.
        
        Returns "UP" if momentum positive, "DOWN" if negative, "NEUTRAL" if flat.
        Returns None if insufficient data.
        """
        momentum_30s = self.get_momentum_30s()
        if momentum_30s is None:
            return None
        
        threshold = 2.0  # $/s threshold for meaningful momentum
        if momentum_30s > threshold:
            return "UP"
        elif momentum_30s < -threshold:
            return "DOWN"
        else:
            return "NEUTRAL"


# ==============================================================================
# FAST TRADING ENGINE
# ==============================================================================

class FastTradingEngine:
    """
    Fast Trading Engine - Layer 1 of the two-layer decision system.
    
    This engine makes instant trading decisions based on:
    1. Price position vs strike price
    2. Momentum indicators (10s, 30s, 60s)
    3. Order book spread and liquidity
    4. Pre-configured strategy parameters
    
    Key features:
    - Sub-millisecond decision time
    - No AI calls during trading
    - Rule-based decision logic
    - Configurable via AI Strategist
    
    The engine is called on EVERY price update, making decisions
    in real-time without waiting for AI responses.
    """
    
    def __init__(self, config: Optional[FastEngineConfig] = None):
        """
        Initialize the Fast Trading Engine.
        
        Args:
            config: Strategy configuration (from AI Strategist or defaults)
        """
        self.config = config or FastEngineConfig()
        self.momentum_calc = MomentumCalculator()
        
        # Session state
        self._session: Optional[SessionInfo] = None
        self._session_start_time: Optional[float] = None
        self._trades_this_session: int = 0
        self._last_trade_time: Optional[float] = None
        self._consecutive_losses: int = 0
        self._last_loss_time: Optional[float] = None
        
        # Price tracking
        self._current_price: Optional[float] = None
        self._current_price_timestamp: Optional[float] = None
        
        logger.info(
            f"FastTradingEngine initialized with config: "
            f"aggressiveness={self.config.aggressiveness:.2f}, "
            f"max_position_pct={self.config.max_position_pct:.1%}"
        )
    
    def set_config(self, config: FastEngineConfig) -> None:
        """Update the strategy configuration."""
        self.config = config
        logger.info(
            f"FastTradingEngine config updated: "
            f"aggressiveness={config.aggressiveness:.2f}, "
            f"max_position_pct={config.max_position_pct:.1%}"
        )
    
    def reset_for_session(self, session: SessionInfo) -> None:
        """
        Reset engine state for a new session.
        
        Args:
            session: Session information
        """
        self._session = session
        self._session_start_time = datetime.now(timezone.utc).timestamp()
        self._trades_this_session = 0
        self._last_trade_time = None
        self.momentum_calc = MomentumCalculator()  # Reset momentum tracking
        
        logger.debug(f"FastTradingEngine reset for session {session.condition_id[:16]}...")
    
    def update_price(self, price: float, timestamp: float) -> None:
        """
        Update current price and recalculate momentum.
        
        This should be called on every Chainlink price update.
        
        Args:
            price: Current BTC price from Chainlink
            timestamp: Unix timestamp
        """
        self._current_price = price
        self._current_price_timestamp = timestamp
        self.momentum_calc.update(price, timestamp)
    
    def evaluate(
        self,
        session: SessionInfo,
        yes_book: OrderBook,
        no_book: OrderBook,
        position: Optional[Position],
        balance: float,
        current_price: Optional[float] = None,
    ) -> FastEngineDecision:
        """
        Evaluate current market state and return trading decision.
        
        This is the main decision method - runs in <1ms with no external calls.
        
        Args:
            session: Current session info
            yes_book: Up token order book
            no_book: Down token order book
            position: Current position (if any)
            balance: Current available balance
            current_price: Current BTC price (uses stored price if None)
        
        Returns:
            FastEngineDecision with action, direction, size, and reasoning
        """
        start_time = datetime.now(timezone.utc)
        
        price = current_price or self._current_price
        if price is None:
            logger.debug("[FAST] HOLD: No price data available")
            return self._hold_decision("No price data available")
        
        # Get momentum values for logging
        momentum_10s = self.momentum_calc.get_momentum_10s()
        momentum_30s = self.momentum_calc.get_momentum_30s()
        momentum_60s = self.momentum_calc.get_momentum_60s()
        
        # Format momentum values for logging (handle None)
        mom_10s_str = f"{momentum_10s:+.1f}" if momentum_10s is not None else "N/A"
        mom_30s_str = f"{momentum_30s:+.1f}" if momentum_30s is not None else "N/A"
        mom_60s_str = f"{momentum_60s:+.1f}" if momentum_60s is not None else "N/A"
        
        # Calculate price vs strike difference
        price_diff = price - session.strike_price
        price_diff_pct = (price_diff / session.strike_price) * 100
        
        # Check session timing
        if not self._check_entry_timing(session):
            elapsed = datetime.now(timezone.utc).timestamp() - self._session_start_time if self._session_start_time else 0
            logger.debug(
                f"[FAST] HOLD: Entry timing - elapsed:{elapsed:.0f}s "
                f"required:{self.config.entry_delay_seconds}s | "
                f"remaining:{session.time_remaining:.0f}s min:{self.config.min_entry_seconds_remaining}s"
            )
            return self._hold_decision("Entry timing check failed")
        
        # Check if we should exit existing position
        if position and position.is_open:
            exit_decision = self._check_exit_conditions(position, session, yes_book, no_book, price)
            if exit_decision.action != "HOLD":
                logger.info(f"[FAST] {exit_decision.action} {exit_decision.direction}: {exit_decision.reasoning}")
                return exit_decision
        
        # Check cooldown after loss
        if not self._check_loss_cooldown():
            cooldown_remaining = self.config.cooldown_after_loss_seconds - (
                datetime.now(timezone.utc).timestamp() - self._last_loss_time
            ) if self._last_loss_time else 0
            logger.debug(f"[FAST] HOLD: Cooldown after loss | {cooldown_remaining:.0f}s remaining")
            return self._hold_decision("Cooldown after loss")
        
        # Check max trades limit
        if self._trades_this_session >= self.config.max_trades_per_session:
            logger.debug(f"[FAST] HOLD: Max trades reached ({self._trades_this_session}/{self.config.max_trades_per_session})")
            return self._hold_decision(f"Max trades ({self.config.max_trades_per_session}) reached")
        
        # Don't enter if already have position
        if position and position.is_open:
            logger.debug(f"[FAST] HOLD: Position already open ({position.direction})")
            return self._hold_decision("Position already open")
        
        # Check order book quality
        spread_check = self._check_spread(yes_book, no_book)
        if spread_check is not None:
            logger.debug(f"[FAST] HOLD: {spread_check}")
            return self._hold_decision(spread_check)
        
        # Calculate directional score
        direction_score, signals = self._calculate_direction_score(session, price, yes_book, no_book)
        
        # Log evaluation details
        logger.debug(
            f"[FAST] Eval: score={direction_score:+.3f} threshold={self.config.min_confidence_score:.3f} | "
            f"price=${price:,.0f} strike=${session.strike_price:,.0f} diff={price_diff_pct:+.2f}% | "
            f"mom10s={mom_10s_str}/s mom30s={mom_30s_str}/s mom60s={mom_60s_str}/s"
        )
        
        # Make entry decision
        if direction_score >= self.config.min_confidence_score:
            # Strong UP signal
            size_pct = self._calculate_position_size("UP")
            decision = FastEngineDecision(
                action="BUY",
                direction="UP",
                size_pct=size_pct,
                confidence=direction_score,
                reasoning=f"UP signal: {signals} | score={direction_score:.2f}",
                decision_time_ms=(datetime.now(timezone.utc) - start_time).total_seconds() * 1000,
                timestamp=datetime.now(timezone.utc),
            )
            logger.info(f"[FAST] BUY UP | score={direction_score:.3f} size={size_pct:.1%} | {signals}")
            return decision
        
        elif direction_score <= -self.config.min_confidence_score:
            # Strong DOWN signal
            size_pct = self._calculate_position_size("DOWN")
            decision = FastEngineDecision(
                action="BUY",
                direction="DOWN",
                size_pct=size_pct,
                confidence=abs(direction_score),
                reasoning=f"DOWN signal: {signals} | score={direction_score:.2f}",
                decision_time_ms=(datetime.now(timezone.utc) - start_time).total_seconds() * 1000,
                timestamp=datetime.now(timezone.utc),
            )
            logger.info(f"[FAST] BUY DOWN | score={direction_score:.3f} size={size_pct:.1%} | {signals}")
            return decision
        
        else:
            # Signal not strong enough
            logger.debug(
                f"[FAST] HOLD: Score below threshold | "
                f"score={direction_score:+.3f} < {self.config.min_confidence_score:.3f}"
            )
            return self._hold_decision(
                f"Confidence too low: {direction_score:.2f} < {self.config.min_confidence_score:.2f} | {signals}"
            )
    
    # ========================================================================
    # Private decision methods
    # ========================================================================
    
    def _hold_decision(self, reason: str) -> FastEngineDecision:
        """Create a HOLD decision with reasoning."""
        return FastEngineDecision(
            action="HOLD",
            direction=None,
            size_pct=0.0,
            confidence=0.0,
            reasoning=reason,
            decision_time_ms=0.1,
            timestamp=datetime.now(timezone.utc),
        )
    
    def _check_entry_timing(self, session: SessionInfo) -> bool:
        """
        Check if entry timing conditions are met.
        
        Returns:
            True if entry is allowed
        """
        # Check if session is tradeable
        if not session.is_tradeable:
            return False
        
        # Check minimum time remaining
        if session.time_remaining < self.config.min_entry_seconds_remaining:
            return False
        
        # Check entry delay (wait N seconds into session)
        if self._session_start_time:
            elapsed = datetime.now(timezone.utc).timestamp() - self._session_start_time
            if elapsed < self.config.entry_delay_seconds:
                return False
        
        return True
    
    def _check_loss_cooldown(self) -> bool:
        """
        Check if we're in cooldown period after a loss.
        
        Returns:
            True if trading is allowed (not in cooldown)
        """
        if self._last_loss_time is None:
            return True
        
        elapsed = datetime.now(timezone.utc).timestamp() - self._last_loss_time
        return elapsed >= self.config.cooldown_after_loss_seconds
    
    def _check_spread(
        self,
        yes_book: OrderBook,
        no_book: OrderBook,
    ) -> Optional[str]:
        """
        Check order book spread conditions.
        
        Returns:
            Error string if spread check fails, None if OK
        """
        # Check UP spread - only reject if TOO WIDE (expensive)
        if yes_book.spread is not None:
            if yes_book.spread > self.config.max_spread:
                return f"UP spread too wide: {yes_book.spread:.4f} > {self.config.max_spread:.4f}"
        
        # Check DOWN spread - only reject if TOO WIDE (expensive)
        if no_book.spread is not None:
            if no_book.spread > self.config.max_spread:
                return f"DOWN spread too wide: {no_book.spread:.4f} > {self.config.max_spread:.4f}"
        
        return None
    
    def _calculate_direction_score(
        self,
        session: SessionInfo,
        current_price: float,
        yes_book: OrderBook,
        no_book: OrderBook,
    ) -> tuple[float, str]:
        """
        Calculate directional confidence score using hybrid strategy.
        
        HYBRID STRATEGY:
        - High volatility (momentum > threshold): Use momentum-based signals
        - Low volatility (momentum < threshold): Use price-position signals
        
        This allows the bot to trade even in sideways/flat markets.
        
        Returns:
            (score, signals_description)
            - score: -1.0 to 1.0 (negative=DOWN, positive=UP)
            - signals_description: Human-readable signal breakdown
        """
        # Calculate price difference from strike
        price_diff = (current_price - session.strike_price) / session.strike_price
        price_diff_pct = price_diff * 100
        
        # Get momentum signals
        momentum_10s = self.momentum_calc.get_momentum_10s() or 0.0
        momentum_30s = self.momentum_calc.get_momentum_30s() or 0.0
        momentum_60s = self.momentum_calc.get_momentum_60s() or 0.0
        
        # Determine which strategy to use based on volatility
        max_momentum = max(
            abs(momentum_10s),
            abs(momentum_30s),
            abs(momentum_60s)
        )
        
        # HYBRID STRATEGY: Switch based on volatility
        use_price_position = (
            self.config.strategy_mode == "price_position" or
            (self.config.strategy_mode == "hybrid" and max_momentum < self.config.low_volatility_threshold)
        )
        
        if use_price_position:
            # =================================================================
            # PRICE-POSITION STRATEGY for low volatility
            # =================================================================
            # When momentum is flat, use distance from strike as the signal
            # The further price is from strike, the stronger the signal
            
            min_distance = self.config.price_position_min_distance_pct  # e.g., 0.05%
            
            if price_diff_pct > min_distance:
                # Price above threshold - signal for UP
                # Normalize: at min_distance = 0, at 0.5% = 0.5, at 1%+ = 1.0
                strength = min((price_diff_pct - min_distance) / 0.5, 1.0)
                total_score = strength
                
                signals = (
                    f"price_strat, "
                    f"diff={price_diff_pct:+.2f}% (>+{min_distance}%), "
                    f"str={strength:.2f}"
                )
                
            elif price_diff_pct < -min_distance:
                # Price below threshold - signal for DOWN
                strength = min((abs(price_diff_pct) - min_distance) / 0.5, 1.0)
                total_score = -strength  # Negative for DOWN
                
                signals = (
                    f"price_strat, "
                    f"diff={price_diff_pct:+.2f}% (<-{min_distance}%), "
                    f"str={strength:.2f}"
                )
                
            else:
                # Price too close to strike - no signal
                total_score = 0.0
                signals = (
                    f"price_strat, "
                    f"diff={price_diff_pct:+.2f}% (within +/-{min_distance}%), "
                    f"no_signal"
                )
        else:
            # =================================================================
            # MOMENTUM STRATEGY for high volatility
            # =================================================================
            # Normalize momentum (-50 to 50 $/s range to -1 to 1)
            normalize_momentum = lambda m: max(-1.0, min(1.0, m / 50.0))
            
            # Momentum score (positive = upward momentum)
            momentum_score = (
                normalize_momentum(momentum_10s) * 0.2 +
                normalize_momentum(momentum_30s) * 0.5 +
                normalize_momentum(momentum_60s) * 0.3
            )
            
            # Price position score (positive = above strike)
            price_position_score = max(-1.0, min(1.0, price_diff_pct))
            
            # Combined score
            total_score = (
                self.config.momentum_direction_weight * momentum_score +
                self.config.price_vs_strike_weight * price_position_score
            )
            
            signals = (
                f"mom_strat, "
                f"mom30s={momentum_30s:+.1f}/s, "
                f"diff={price_diff_pct:+.2f}%"
            )
        
        return total_score, signals
    
    def _calculate_position_size(self, direction: str) -> float:
        """
        Calculate position size as percentage of balance.
        
        Args:
            direction: "UP" or "DOWN"
        
        Returns:
            Position size as fraction of balance (0.0 to 1.0)
        """
        base_size = self.config.max_position_pct
        
        # Reduce size after consecutive losses
        if self._consecutive_losses >= self.config.reduce_size_after_losses:
            base_size *= self.config.size_reduction_factor
        
        # Adjust by aggressiveness
        size = base_size * self.config.aggressiveness
        
        return max(0.01, min(size, 1.0))
    
    def _check_exit_conditions(
        self,
        position: Position,
        session: SessionInfo,
        yes_book: OrderBook,
        no_book: OrderBook,
        current_price: float,
    ) -> FastEngineDecision:
        """
        Check if we should exit an existing position.
        
        Returns:
            FastEngineDecision with SELL action if exit triggered, HOLD otherwise
        """
        # Get current market price for position
        if position.direction == "UP":
            current_token_price = yes_book.best_bid or position.current_price
        else:
            current_token_price = no_book.best_bid or position.current_price
        
        # Update position P&L
        if current_token_price:
            position.update_current_price(current_token_price)
        
        # Check take profit
        if position.take_profit_price and current_token_price >= position.take_profit_price:
            logger.info(f"Take profit triggered: ${current_token_price:.4f} >= ${position.take_profit_price:.4f}")
            return FastEngineDecision(
                action="SELL",
                direction=position.direction,
                size_pct=1.0,
                confidence=1.0,
                reasoning=f"Take profit: ${current_token_price:.4f} >= ${position.take_profit_price:.4f}",
                decision_time_ms=0.1,
                timestamp=datetime.now(timezone.utc),
                exit_reason="take_profit",
            )
        
        # Check stop loss
        if position.stop_loss_price and current_token_price <= position.stop_loss_price:
            logger.info(f"Stop loss triggered: ${current_token_price:.4f} <= ${position.stop_loss_price:.4f}")
            return FastEngineDecision(
                action="SELL",
                direction=position.direction,
                size_pct=1.0,
                confidence=1.0,
                reasoning=f"Stop loss: ${current_token_price:.4f} <= ${position.stop_loss_price:.4f}",
                decision_time_ms=0.1,
                timestamp=datetime.now(timezone.utc),
                exit_reason="stop_loss",
            )
        
        # Check max hold time
        if position.max_hold_until and datetime.now(timezone.utc) >= position.max_hold_until:
            logger.info("Max hold time reached")
            return FastEngineDecision(
                action="SELL",
                direction=position.direction,
                size_pct=1.0,
                confidence=1.0,
                reasoning="Max hold time reached",
                decision_time_ms=0.1,
                timestamp=datetime.now(timezone.utc),
                exit_reason="max_hold",
            )
        
        # Check force exit time
        if session.time_remaining <= self.config.early_exit_seconds:
            logger.warning(f"Force exit time: {session.time_remaining:.0f}s remaining")
            return FastEngineDecision(
                action="SELL",
                direction=position.direction,
                size_pct=1.0,
                confidence=1.0,
                reasoning=f"Force exit: {session.time_remaining:.0f}s remaining",
                decision_time_ms=0.1,
                timestamp=datetime.now(timezone.utc),
                exit_reason="force_exit",
            )
        
        # No exit condition met
        return self._hold_decision("Position open, no exit condition")
    
    # ========================================================================
    # Trade tracking methods
    # ========================================================================
    
    def on_trade_executed(self, decision: FastEngineDecision) -> None:
        """
        Called when a trade is successfully executed.
        
        Args:
            decision: The decision that was executed
        """
        self._trades_this_session += 1
        self._last_trade_time = datetime.now(timezone.utc).timestamp()
        logger.info(
            f"Trade executed: {decision.action} {decision.direction} | "
            f"trades this session: {self._trades_this_session}"
        )
    
    def on_trade_closed(self, pnl: float) -> None:
        """
        Called when a position is closed.
        
        Args:
            pnl: Net P&L of the closed trade
        """
        if pnl < 0:
            self._consecutive_losses += 1
            self._last_loss_time = datetime.now(timezone.utc).timestamp()
            logger.warning(
                f"Trade closed with loss: ${pnl:.2f} | "
                f"consecutive losses: {self._consecutive_losses}"
            )
        else:
            self._consecutive_losses = 0
            logger.info(f"Trade closed with profit: ${pnl:.2f}")
    
    def get_momentum_stats(self) -> dict:
        """Get current momentum statistics."""
        return {
            "momentum_10s": self.momentum_calc.get_momentum_10s(),
            "momentum_30s": self.momentum_calc.get_momentum_30s(),
            "momentum_60s": self.momentum_calc.get_momentum_60s(),
            "momentum_signal": self.momentum_calc.get_momentum_signal(),
        }
    
    def to_trade_decision(self, fast_decision: FastEngineDecision, session: SessionInfo) -> TradeDecision:
        """
        Convert FastEngineDecision to TradeDecision for executor.
        
        Args:
            fast_decision: Decision from fast engine
            session: Current session info
        
        Returns:
            TradeDecision compatible with trade executor
        """
        # Calculate take profit and stop loss prices
        take_profit = None
        stop_loss = None
        
        if fast_decision.action == "BUY" and fast_decision.direction:
            # Get current token price for TP/SL calculation
            # This will be filled in by the executor based on actual fill price
            
            # For now, set percentage-based TP/SL
            # Executor will convert to actual prices based on entry
            pass
        
        return TradeDecision(
            action=fast_decision.action,
            direction=fast_decision.direction,
            size_pct=fast_decision.size_pct,
            take_profit_price=take_profit,
            stop_loss_price=stop_loss,
            max_hold_seconds=None,  # Can be added based on config
            confidence="HIGH" if fast_decision.confidence > 0.8 else "MEDIUM" if fast_decision.confidence > 0.6 else "LOW",
            order_type="FOK" if self.config.prefer_fok else "FAK",
            reason=fast_decision.reasoning,
            was_overridden=False,
            override_reason="",
            ai_response_time_ms=int(fast_decision.decision_time_ms),
            timestamp=fast_decision.timestamp,
        )


# ==============================================================================
# Default configurations for different market conditions
# ==============================================================================

def get_default_config() -> FastEngineConfig:
    """Get default conservative configuration."""
    return FastEngineConfig(
        aggressiveness=0.5,
        momentum_threshold=0.05,
        entry_delay_seconds=30,
        max_position_pct=0.20,
        take_profit_pct=0.10,
        stop_loss_pct=0.07,
        max_trades_per_session=3,
        momentum_direction_weight=0.6,
        price_vs_strike_weight=0.4,
        min_confidence_score=0.70,
        min_spread=0.015,  # 1.5 cents minimum spread
        max_spread=0.12,
        min_liquidity_shares=100.0,
        cooldown_after_loss_seconds=30,
        reduce_size_after_losses=2,
        size_reduction_factor=0.5,
        min_entry_seconds_remaining=45,
        early_exit_seconds=20,
        prefer_fok=True,
        generated_by="default",
    )


def get_aggressive_config() -> FastEngineConfig:
    """Get aggressive configuration for high-volatility markets."""
    return FastEngineConfig(
        aggressiveness=0.8,
        momentum_threshold=0.03,
        entry_delay_seconds=15,
        max_position_pct=0.30,
        take_profit_pct=0.15,
        stop_loss_pct=0.08,
        max_trades_per_session=4,
        momentum_direction_weight=0.7,
        price_vs_strike_weight=0.3,
        min_confidence_score=0.60,
        min_spread=0.010,  # 1 cent minimum spread (more lenient)
        max_spread=0.15,
        min_liquidity_shares=50.0,
        cooldown_after_loss_seconds=20,
        reduce_size_after_losses=3,
        size_reduction_factor=0.6,
        min_entry_seconds_remaining=40,
        early_exit_seconds=15,
        prefer_fok=False,  # Allow partial fills in aggressive mode
        generated_by="default_aggressive",
    )


def get_conservative_config() -> FastEngineConfig:
    """Get conservative configuration for low-volatility markets."""
    return FastEngineConfig(
        aggressiveness=0.4,
        momentum_threshold=0.08,
        entry_delay_seconds=45,
        max_position_pct=0.15,
        take_profit_pct=0.08,
        stop_loss_pct=0.05,
        max_trades_per_session=2,
        momentum_direction_weight=0.5,
        price_vs_strike_weight=0.5,
        min_confidence_score=0.75,
        min_spread=0.020,  # 2 cents minimum spread (conservative)
        max_spread=0.10,
        min_liquidity_shares=150.0,
        cooldown_after_loss_seconds=45,
        reduce_size_after_losses=1,
        size_reduction_factor=0.4,
        min_entry_seconds_remaining=60,
        early_exit_seconds=25,
        prefer_fok=True,
        generated_by="default_conservative",
    )
