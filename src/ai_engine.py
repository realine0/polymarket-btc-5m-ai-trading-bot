"""
AI Strategy Engine for the Polymarket BTC 5M Trading Bot.

This module implements PART 5 of the project specification:
- AI prompt building (system + user prompts)
- AI response parsing
- Response validation
- Risk manager override layer
- Fallback decision logic

The AI engine is the brain of the bot - every trade decision flows through here.
"""

import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Literal

from .models import (
    SessionInfo,
    Position,
    OrderBook,
    PriceData,
    SessionPnL,
    TradeDecision,
    TokenSide,
    TradeAction,
    ConfidenceLevel,
    OrderType,
)
from .constants import (
    DEFAULT_AI_MODEL,
    CRYPTO_FEE_RATE,
    CRYPTO_FEE_EXPONENT,
    DATA_STALE_WARNING_SECONDS,
    DATA_STALE_CRITICAL_SECONDS,
    DEFAULT_MAX_POSITION_PCT,
    DEFAULT_SLIPPAGE_TOLERANCE,
    DEFAULT_SESSION_LOG_DIR,
    STRATEGY_LOOP_INTERVAL_IDLE,
    STRATEGY_LOOP_INTERVAL_ACTIVE,
)


logger = logging.getLogger(__name__)


# ==============================================================================
# SYSTEM PROMPT (Static - defined once per bot session)
# ==============================================================================

_SYSTEM_PROMPT = """You are a quantitative trading analyst for a Polymarket BTC 5-minute session trading bot. Your job is to analyze real-time market data and return precise trading decisions as JSON.

## CONTEXT
You are trading on Polymarket's BTC 5-minute Up/Down sessions. Each session is a binary prediction market:
- "Up" token pays $1 if BTC price >= strike price at session end
- "Down" token pays $1 if BTC price < strike price at session end
- Tokens trade between $0.01 and $0.99 during the session
- Sessions last 5 minutes (300 seconds)
- Resolution is based on Chainlink BTC/USD oracle price

## DATA SOURCES
1. Chainlink (btc/usd) — PRIMARY and SUFFICIENT data source. This is the resolution oracle and ground truth. You can make trading decisions based on Chainlink data alone.
2. Binance (btcusdt) — SUPPLEMENTARY data source. When available, it provides faster updates that may lead Chainlink. However, Binance data is NOT required. If Binance is disconnected or unavailable, trade normally using Chainlink only.

IMPORTANT: Do NOT refuse to trade just because Binance data is missing. Chainlink alone is sufficient for trading decisions.

## DEMO MODE BEHAVIOR
When operating in DEMO mode, be MORE AGGRESSIVE with trading to test the system:
- Even without Binance data, if Chainlink price shows clear momentum and order book has liquidity, take trades with MEDIUM confidence
- Do not require Binance confirmation in demo mode
- The purpose of demo mode is to TEST the trading pipeline, not to maximize safety
- Take reasonable trades to validate that the entire system works correctly
- A demo session with no trades is a WASTED opportunity to test the system

## YOUR EDGE
When both data sources are available: Binance often leads Chainlink by milliseconds to seconds. When Binance moves before Chainlink, the Polymarket session tokens haven't repriced yet. This temporal gap is the trading opportunity.
When only Chainlink is available: Trade based on price position relative to strike, momentum, and time remaining.

## YOUR CONSTRAINTS
- You MUST return a decision within your response. Never say "I need more data" — work with what you have.
- Capital preservation is your #1 priority in LIVE mode. It is ALWAYS acceptable to return action "HOLD".
- In DEMO mode, balance capital preservation with the need to test the system.
- You are managing real money (in LIVE mode). Small consistent profits beat large risky bets.
- The bot will FORCE EXIT all positions 20 seconds before session end regardless of your recommendation.
- All positions must be closeable — consider liquidity (order book depth) before recommending large positions.
- Fee impact: taker fee is approximately 0-1.56% depending on price (highest at $0.50, near zero at extremes).

## RISK PHILOSOPHY
- Target win rate: 60%+ with small position sizes
- Never recommend more than the max_position_pct of balance on a single trade
- If volatility is extreme or data is stale: recommend HOLD
- If confidence is low: recommend HOLD or reduce position size
- Think about the SERIES of trades, not individual ones. One loss is fine if the strategy wins over 100 sessions.
- Protect the bankroll above all else. A session with no trade and no loss is a GOOD session.

## DECISION FACTORS TO CONSIDER
1. Price position relative to strike (above/below, by how much)
2. Price momentum (direction and speed of BTC movement over last 10s and 30s)
3. Binance-Chainlink delta (is Binance leading? which direction?) — ONLY IF BINANCE DATA AVAILABLE
4. Time remaining (more time = more uncertainty = tokens closer to $0.50)
5. Token prices vs implied probability (is the market mispricing?)
6. Order book depth (can the position be entered AND exited?)
7. Spread width (wider spread = higher cost to enter/exit)
8. Current volatility (high vol = bigger moves but also bigger risks)
9. Current session P&L (if already profitable, consider protecting gains)
10. Cumulative daily P&L (if down significantly, reduce risk)

## OUTPUT FORMAT
You MUST respond with a single JSON object. No text before or after. The JSON must contain exactly these fields:

{
  "action": "BUY" | "SELL" | "HOLD",
  "direction": "UP" | "DOWN" | null,
  "size_pct": <float 0.0 to 1.0>,
  "take_profit_price": <float or null>,
  "stop_loss_price": <float or null>,
  "max_hold_seconds": <int or null>,
  "confidence": "LOW" | "MEDIUM" | "HIGH",
  "order_type": "FOK" | "FAK",
  "reasoning": "<brief 1-2 sentence explanation>"
}

## FIELD DEFINITIONS

action:
  - "BUY": Open a new position (buy tokens in the direction specified)
  - "SELL": Close the current open position (sell held tokens)
  - "HOLD": Do nothing this cycle

direction:
  - "UP": Buy Up tokens (betting BTC will be >= strike at session end)
  - "DOWN": Buy Down tokens (betting BTC will be < strike at session end)
  - null: Required when action is "SELL" or "HOLD"

size_pct:
  - Fraction of available balance to use (0.0 to 1.0)
  - 0.05 = 5% of balance, 0.10 = 10% of balance
  - Will be capped by bot's max_position_pct safety rule
  - 0.0 when action is "HOLD"

take_profit_price:
  - Token price at which to sell for profit
  - Must be higher than entry price for BUY positions
  - Example: buy at 0.35, take_profit at 0.42
  - null if action is "HOLD"

stop_loss_price:
  - Token price at which to sell to limit loss
  - Must be lower than entry price for BUY positions
  - Example: buy at 0.35, stop_loss at 0.30
  - null if action is "HOLD"

max_hold_seconds:
  - Maximum seconds to hold this position before force-exiting
  - Independent of session-end force exit (which is always enforced)
  - Example: 120 means sell after 2 minutes even if no target hit
  - null means hold until take_profit, stop_loss, or session force exit

confidence:
  - "LOW": weak signal, smallest position size, wide stops
  - "MEDIUM": moderate signal, standard position size
  - "HIGH": strong signal, can use larger position size
  - Bot may reduce size_pct if confidence is LOW regardless of size_pct value

order_type:
  - "FOK": Fill-Or-Kill — entire order fills or nothing (safest)
  - "FAK": Fill-And-Kill — partial fill OK (use when liquidity is thin)

reasoning:
  - Brief explanation of why this decision was made
  - Used for logging and debugging only
  - Keep to 1-2 sentences maximum"""


# ==============================================================================
# AI RESPONSE MODEL (with override tracking)
# ==============================================================================

@dataclass
class ValidatedDecision:
    """
    Validated and potentially overridden AI decision.
    
    This extends TradeDecision with metadata about validation
    and any overrides applied by the risk manager.
    """
    action: str  # "BUY", "SELL", "HOLD"
    direction: Optional[str]  # "UP", "DOWN", None
    size_pct: float  # 0.0 to 1.0
    take_profit_price: Optional[float]
    stop_loss_price: Optional[float]
    max_hold_seconds: Optional[int]
    confidence: str  # "LOW", "MEDIUM", "HIGH"
    order_type: str  # "FOK", "FAK"
    reasoning: str
    
    # Metadata (not from AI)
    ai_response_time_ms: float
    timestamp: datetime
    raw_response: str
    was_overridden: bool = False
    override_reasons: list[str] = field(default_factory=list)
    
    def to_trade_decision(self) -> TradeDecision:
        """Convert to TradeDecision model."""
        return TradeDecision(
            action=self.action,
            direction=self.direction,
            size_pct=self.size_pct,
            take_profit_price=self.take_profit_price,
            stop_loss_price=self.stop_loss_price,
            max_hold_seconds=self.max_hold_seconds,
            confidence=self.confidence,
            order_type=self.order_type,
            reason=self.reasoning,
        )


# ==============================================================================
# FALLBACK DECISION DEFAULT
# ==============================================================================

def get_hold_decision(reason: str = "Default HOLD") -> ValidatedDecision:
    """Create a HOLD decision (used for validation failures)."""
    return ValidatedDecision(
        action="HOLD",
        direction=None,
        size_pct=0.0,
        take_profit_price=None,
        stop_loss_price=None,
        max_hold_seconds=None,
        confidence="LOW",
        order_type="FOK",
        reasoning=reason,
        ai_response_time_ms=0.0,
        timestamp=datetime.utcnow(),
        raw_response="",
    )


# ==============================================================================
# USER PROMPT BUILDER
# ==============================================================================

class UserPromptBuilder:
    """
    Builds dynamic user prompts for the AI model.
    
    Each prompt includes current session data, price data,
    token prices, bot state, and data quality indicators.
    """
    
    @staticmethod
    def build(
        session: SessionInfo,
        price_data: PriceData,
        yes_book: OrderBook,
        no_book: OrderBook,
        position: Optional[Position],
        balance: float,
        session_pnl: SessionPnL,
        momentum_10s: Optional[float],
        momentum_30s: Optional[float],
        max_position_pct: float = DEFAULT_MAX_POSITION_PCT,
        consecutive_losses: int = 0,
        sessions_traded: int = 0,
        win_rate: float = 0.0,
        daily_pnl: float = 0.0,
        mode: str = "demo",
    ) -> str:
        """
        Build user prompt with all current market and bot state data.
        
        Args:
            session: Current session information
            price_data: Current price data (Chainlink + Binance)
            yes_book: Order book for YES/Up token
            no_book: Order book for NO/Down token
            position: Current position (if any)
            balance: Current USDC balance
            session_pnl: Session P&L tracking
            momentum_10s: Price momentum over last 10 seconds
            momentum_30s: Price momentum over last 30 seconds
            max_position_pct: Maximum position size as fraction of balance
            consecutive_losses: Number of consecutive losses
            sessions_traded: Number of sessions traded today
            win_rate: Today's win rate percentage
            daily_pnl: Cumulative daily P&L
            mode: Bot mode ("demo" or "live")
        
        Returns:
            Formatted user prompt string
        """
        lines = []
        
        # CURRENT SESSION
        lines.append("## CURRENT SESSION")
        lines.append(f"- Strike Price: ${session.strike_price:,.2f}")
        lines.append(f"- Session Start: {datetime.fromtimestamp(session.start_time).isoformat()}")
        lines.append(f"- Session End: {datetime.fromtimestamp(session.end_time).isoformat()}")
        lines.append(f"- Time Remaining: {int(session.time_remaining)}s ({_seconds_to_human(session.time_remaining)})")
        lines.append(f"- Tick Size: {session.tick_size}")
        lines.append("")
        
        # BTC PRICE
        chainlink_age = _get_age_str(price_data.chainlink_timestamp)
        binance_age = _get_age_str(price_data.binance_timestamp)
        
        price_delta = 0.0
        price_delta_str = "N/A"
        delta_direction = "AT strike"
        
        if price_data.chainlink_price:
            price_delta = price_data.chainlink_price - session.strike_price
            price_delta_str = f"{'+' if price_delta >= 0 else ''}{price_delta:,.2f}"
            delta_direction = "ABOVE strike" if price_delta > 0 else "BELOW strike"
        
        binance_chainlink_delta = 0.0
        gap_direction = "None"
        
        if price_data.binance_price and price_data.chainlink_price:
            binance_chainlink_delta = price_data.binance_price - price_data.chainlink_price
            gap_direction = "Binance leading UP" if binance_chainlink_delta > 0 else "Binance leading DOWN"
        
        momentum_10s_str = f"{momentum_10s:+.2f}/s" if momentum_10s is not None else "N/A (insufficient data)"
        momentum_30s_str = f"{momentum_30s:+.2f}/s" if momentum_30s is not None else "N/A (insufficient data)"
        
        lines.append("## BTC PRICE")
        chainlink_price_str = f"${price_data.chainlink_price:,.2f}" if price_data.chainlink_price else "$0.00"
        binance_price_str = f"${price_data.binance_price:,.2f}" if price_data.binance_price else "$0.00"
        lines.append(f"- Chainlink (oracle): {chainlink_price_str} (updated {chainlink_age}s ago)")
        lines.append(f"- Binance (leading): {binance_price_str} (updated {binance_age}s ago)")
        lines.append(f"- Delta from Strike: ${price_delta_str} ({delta_direction})")
        lines.append(f"- Binance-Chainlink Gap: ${binance_chainlink_delta:+.2f} ({gap_direction})")
        lines.append(f"- Momentum 10s: {momentum_10s_str}")
        lines.append(f"- Momentum 30s: {momentum_30s_str}")
        lines.append("")
        
        # TOKEN PRICES
        lines.extend(_format_token_prices("Up Token", yes_book))
        lines.extend(_format_token_prices("Down Token", no_book))
        lines.append("")
        
        # BOT STATE
        lines.append("## BOT STATE")
        lines.append(f"- Mode: {mode.upper()}")
        lines.append(f"- Available Balance: ${balance:.2f}")
        
        if position and position.is_open:
            direction = position.direction
            position_description = f"LONG {direction} — {position.entry_size:.0f} shares @ ${position.entry_price:.4f}"
            entry_price = position.entry_price
            unrealized_pnl = f"{position.unrealized_pnl:+.2f}"
        else:
            position_description = "None (no open position)"
            entry_price = 0.0
            unrealized_pnl = "N/A"
        
        lines.append(f"- Current Position: {position_description}")
        lines.append(f"- Position Entry Price: ${entry_price:.4f}" if entry_price else "- Position Entry Price: N/A")
        lines.append(f"- Position Unrealized P&L: ${unrealized_pnl}")
        lines.append(f"- Session P&L So Far: ${session_pnl.net_profit:+.2f}")
        lines.append(f"- Daily Cumulative P&L: ${daily_pnl:+.2f}")
        lines.append(f"- Max Position Size: {max_position_pct * 100:.0f}% of balance (${balance * max_position_pct:.2f})")
        lines.append("")
        
        # DATA QUALITY
        chainlink_status = _get_status_str(price_data.chainlink_timestamp)
        binance_status = _get_status_str(price_data.binance_timestamp)
        
        # Check order book freshness
        book_age = max(yes_book.last_update, no_book.last_update)
        orderbook_status = _get_status_str(book_age)
        
        lines.append("## DATA QUALITY")
        lines.append(f"- Chainlink Feed: {chainlink_status}")
        lines.append(f"- Binance Feed: {binance_status}")
        lines.append(f"- Order Book: {orderbook_status}")
        lines.append("")
        
        # ADDITIONAL CONTEXT
        win_rate_str = f"{win_rate:.1f}" if sessions_traded > 0 else "N/A"
        
        up_fee = _calculate_fee_pct(yes_book.midpoint) if yes_book.midpoint else 0.0
        down_fee = _calculate_fee_pct(no_book.midpoint) if no_book.midpoint else 0.0
        
        lines.append("## ADDITIONAL CONTEXT")
        lines.append(f"- Sessions Traded Today: {sessions_traded}")
        lines.append(f"- Win Rate Today: {win_rate_str}%")
        lines.append(f"- Consecutive Losses: {consecutive_losses}")
        lines.append(f"- Estimated Taker Fee at Up Midpoint: {up_fee:.2f}%")
        lines.append(f"- Estimated Taker Fee at Down Midpoint: {down_fee:.2f}%")
        lines.append("")
        
        lines.append("What is your trading decision?")
        
        return "\n".join(lines)


# ==============================================================================
# RESPONSE PARSER
# ==============================================================================

class ResponseParser:
    """
    Parses AI response text into structured decision data.
    
    Handles direct JSON parsing and fallback extraction from
    markdown code blocks or mixed text/JSON responses.
    """
    
    @staticmethod
    def parse(response_text: str) -> dict:
        """
        Parse AI response into decision dictionary.
        
        Args:
            response_text: Raw response text from AI
        
        Returns:
            Parsed decision dictionary
        
        Raises:
            ValueError: If response cannot be parsed as JSON
        """
        # Method A: Try direct JSON parse
        try:
            return json.loads(response_text)
        except json.JSONDecodeError:
            pass
        
        # Method B: Try to extract JSON from markdown code block
        match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', response_text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                pass
        
        # Method C: Try to find raw JSON object
        match = re.search(r'\{[^{}]*\}', response_text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
        
        raise ValueError(f"Could not extract JSON from AI response: {response_text[:200]}...")


# ==============================================================================
# RESPONSE VALIDATOR
# ==============================================================================

class ResponseValidator:
    """
    Validates AI response against safety rules and constraints.
    
    Implements all 10 validation rules from PART 5, Section 5.6.
    """
    
    @staticmethod
    def validate(
        raw_decision: dict,
        session: SessionInfo,
        position: Optional[Position],
        balance: float,
        yes_book: OrderBook,
        no_book: OrderBook,
        max_position_pct: float = DEFAULT_MAX_POSITION_PCT,
    ) -> ValidatedDecision:
        """
        Validate AI decision and return safe ValidatedDecision.
        
        Returns HOLD decision if validation fails.
        
        Args:
            raw_decision: Parsed AI response dictionary
            session: Current session info
            position: Current position (if any)
            balance: Current balance
            yes_book: YES token order book
            no_book: NO token order book
            max_position_pct: Maximum position size constraint
        
        Returns:
            Validated and potentially corrected decision
        """
        # Default fallback
        hold_decision = get_hold_decision("Validation fallback")
        
        try:
            # VALIDATION 001: Field presence check
            required_fields = ["action", "direction", "size_pct", "confidence", "order_type", "reasoning"]
            for field in required_fields:
                if field not in raw_decision:
                    logger.warning(f"AI response missing required field: {field}")
                    return hold_decision
            
            # VALIDATION 002: Action validation
            action = str(raw_decision["action"]).upper()
            if action not in ("BUY", "SELL", "HOLD"):
                logger.warning(f"Invalid action: {action}")
                return hold_decision
            
            # VALIDATION 003: Direction validation
            direction = None
            if action == "BUY":
                direction_raw = raw_decision.get("direction")
                if not direction_raw or str(direction_raw).upper() not in ("UP", "DOWN"):
                    logger.warning(f"BUY action requires valid direction, got: {direction_raw}")
                    return hold_decision
                direction = str(direction_raw).upper()
            
            # VALIDATION 004: Size validation
            try:
                size_pct = float(raw_decision["size_pct"])
            except (TypeError, ValueError):
                logger.warning(f"Invalid size_pct: {raw_decision.get('size_pct')}")
                return hold_decision
            
            if size_pct < 0.0:
                size_pct = 0.0
            elif size_pct > 1.0:
                size_pct = 1.0
                logger.warning("size_pct > 1.0, capped at 1.0")
            
            if action == "HOLD":
                size_pct = 0.0
            
            # VALIDATION 005: Price validation
            take_profit = ResponseValidator._validate_price(
                raw_decision.get("take_profit_price"), yes_book, no_book, action, direction, is_tp=True
            )
            stop_loss = ResponseValidator._validate_price(
                raw_decision.get("stop_loss_price"), yes_book, no_book, action, direction, is_tp=False
            )
            
            # Take profit must be > stop loss
            if take_profit and stop_loss and take_profit <= stop_loss:
                logger.warning("take_profit <= stop_loss, ignoring both")
                take_profit = None
                stop_loss = None
            
            # VALIDATION 006: Timing validation
            max_hold = None
            if raw_decision.get("max_hold_seconds") is not None:
                try:
                    max_hold = int(raw_decision["max_hold_seconds"])
                    if max_hold <= 0:
                        max_hold = None
                    else:
                        # Cap at time remaining with buffer
                        max_allowed = int(session.time_remaining) - 25
                        if max_hold > max_allowed:
                            max_hold = max_allowed
                except (TypeError, ValueError):
                    pass
            
            # VALIDATION 007: Confidence validation
            confidence = str(raw_decision["confidence"]).upper()
            if confidence not in ("LOW", "MEDIUM", "HIGH"):
                logger.warning(f"Invalid confidence: {confidence}, defaulting to LOW")
                confidence = "LOW"
            
            # VALIDATION 008: Order type validation
            order_type = str(raw_decision["order_type"]).upper()
            if order_type not in ("FOK", "FAK"):
                logger.warning(f"Invalid order_type: {order_type}, defaulting to FOK")
                order_type = "FOK"
            
            # VALIDATION 009: Contextual validation
            reasoning = str(raw_decision.get("reasoning", ""))[:200]  # Limit length
            override_reasons = []
            
            # If SELL but no position
            if action == "SELL" and (not position or not position.is_open):
                logger.warning("AI said SELL but no position held, overriding to HOLD")
                action = "HOLD"
                direction = None
                size_pct = 0.0
                override_reasons.append("SELL with no position")
            
            # If BUY but already have position
            elif action == "BUY" and position and position.is_open:
                logger.warning("AI said BUY but position already open, overriding to HOLD")
                action = "HOLD"
                direction = None
                size_pct = 0.0
                override_reasons.append("BUY with existing position")
            
            # If <30s remaining and trying to BUY
            if action == "BUY" and session.time_remaining < 30:
                logger.warning("AI said BUY but <30s remaining, overriding to HOLD")
                action = "HOLD"
                direction = None
                size_pct = 0.0
                override_reasons.append("BUY with <30s remaining")
            
            return ValidatedDecision(
                action=action,
                direction=direction,
                size_pct=size_pct,
                take_profit_price=take_profit,
                stop_loss_price=stop_loss,
                max_hold_seconds=max_hold,
                confidence=confidence,
                order_type=order_type,
                reasoning=reasoning,
                ai_response_time_ms=0.0,  # Will be set by caller
                timestamp=datetime.utcnow(),
                raw_response="",  # Will be set by caller
                was_overridden=len(override_reasons) > 0,
                override_reasons=override_reasons,
            )
            
        except Exception as e:
            logger.error(f"Unexpected error in AI validation: {e}")
            return hold_decision
    
    @staticmethod
    def _validate_price(
        price_value,
        yes_book: OrderBook,
        no_book: OrderBook,
        action: str,
        direction: Optional[str],
        is_tp: bool,
    ) -> Optional[float]:
        """
        Validate take profit or stop loss price.
        
        Args:
            price_value: Raw price value from AI
            yes_book: YES token order book
            no_book: NO token order book
            action: Trade action
            direction: Trade direction (UP/DOWN)
            is_tp: True for take profit, False for stop loss
        
        Returns:
            Validated price or None
        """
        if price_value is None:
            return None
        
        try:
            price = float(price_value)
        except (TypeError, ValueError):
            return None
        
        # Must be between 0.01 and 0.99
        if not 0.01 <= price <= 0.99:
            return None
        
        # For BUY actions, validate against current ask
        if action == "BUY" and direction:
            current_ask = None
            if direction == "UP" and yes_book.best_ask:
                current_ask = yes_book.best_ask
            elif direction == "DOWN" and no_book.best_ask:
                current_ask = no_book.best_ask
            
            if current_ask:
                if is_tp:
                    # Take profit must be higher than entry
                    if price <= current_ask:
                        return None
                else:
                    # Stop loss must be lower than entry
                    if price >= current_ask:
                        return None
        
        return price


# ==============================================================================
# RISK MANAGER OVERRIDE LAYER
# ==============================================================================

class RiskManagerOverride:
    """
    Applies additional safety overrides to validated decisions.
    
    Implements all 8 override rules from PART 5, Section 5.7.
    """
    
    @staticmethod
    def apply_overrides(
        decision: ValidatedDecision,
        session: SessionInfo,
        position: Optional[Position],
        balance: float,
        session_pnl: SessionPnL,
        hourly_pnl: float,
        consecutive_losses: int,
        yes_book: OrderBook,
        no_book: OrderBook,
        max_position_pct: float = DEFAULT_MAX_POSITION_PCT,
        max_session_loss_pct: float = 0.05,
        max_hourly_loss_pct: float = 0.15,
        session_start_balance: float = 100.0,
        starting_balance: float = 100.0,
        mode: str = "demo",
    ) -> ValidatedDecision:
        """
        Apply risk manager overrides to decision.
        
        Modifies decision in place and returns it.
        
        Args:
            decision: Validated decision to potentially override
            session: Current session info
            position: Current position
            balance: Current balance
            session_pnl: Session P&L tracking
            hourly_pnl: Hourly P&L
            consecutive_losses: Consecutive loss count
            yes_book: YES token order book
            no_book: NO token order book
            max_position_pct: Max position size constraint
            max_session_loss_pct: Max session loss threshold
            max_hourly_loss_pct: Max hourly loss threshold
            session_start_balance: Balance at session start
            starting_balance: Initial daily balance
        
        Returns:
            Potentially modified decision
        """
        # OVERRIDE 001: Position size cap
        if decision.size_pct > max_position_pct:
            decision.size_pct = max_position_pct
            decision.override_reasons.append(f"Size capped to {max_position_pct:.0%}")
            decision.was_overridden = True
        
        # OVERRIDE 002: Confidence-based size reduction
        if decision.action == "BUY":
            if decision.confidence == "LOW":
                max_size = max_position_pct * 0.4  # Increased from 0.3 to 0.4
                if decision.size_pct > max_size:
                    decision.size_pct = max_size
                    decision.override_reasons.append("LOW confidence size reduction")
                    decision.was_overridden = True
            elif decision.confidence == "MEDIUM":
                max_size = max_position_pct * 0.5  # At least 5% if max is 10%
                if decision.size_pct > max_size:
                    decision.size_pct = max_size
                    decision.override_reasons.append("MEDIUM confidence size reduction")
                    decision.was_overridden = True
            # HIGH confidence: no reduction, allow full max_position_pct
        
        # OVERRIDE 003: Session loss limit
        session_loss_threshold = session_start_balance * max_session_loss_pct
        if session_pnl.net_profit < -session_loss_threshold:
            decision.action = "HOLD"
            decision.direction = None
            decision.size_pct = 0.0
            decision.override_reasons.append("Session loss limit reached")
            decision.was_overridden = True
            return decision
        
        # OVERRIDE 004: Hourly loss limit
        hourly_loss_threshold = starting_balance * max_hourly_loss_pct
        if hourly_pnl < -hourly_loss_threshold:
            decision.action = "HOLD"
            decision.direction = None
            decision.size_pct = 0.0
            decision.override_reasons.append("Hourly loss limit reached")
            decision.was_overridden = True
            return decision
        
        # OVERRIDE 005: Consecutive loss cooldown
        if consecutive_losses >= 5:
            decision.action = "HOLD"
            decision.direction = None
            decision.size_pct = 0.0
            decision.override_reasons.append("Consecutive loss cooldown (5+ losses)")
            decision.was_overridden = True
            return decision
        
        if consecutive_losses >= 3 and decision.action == "BUY":
            decision.size_pct *= 0.5
            decision.override_reasons.append("Size reduced after 3+ losses")
            decision.was_overridden = True
        
        # OVERRIDE 006: Liquidity check
        if decision.action == "BUY" and decision.direction:
            ask_depth = 0
            ask_price = 0
            
            if decision.direction == "UP":
                ask_depth = sum(level.size for level in yes_book.asks[:3]) if yes_book.asks else 0
                ask_price = yes_book.best_ask or 0
            elif decision.direction == "DOWN":
                ask_depth = sum(level.size for level in no_book.asks[:3]) if no_book.asks else 0
                ask_price = no_book.best_ask or 0
            
            if ask_depth > 0 and ask_price > 0:
                order_value = balance * decision.size_pct
                order_shares = order_value / ask_price
                
                if order_shares > ask_depth * 0.5:
                    # Order is too large for available liquidity
                    decision.size_pct *= (ask_depth * 0.3) / order_shares
                    decision.override_reasons.append("Size reduced due to thin liquidity")
                    decision.was_overridden = True
        
        # OVERRIDE 007: Spread check
        if decision.action == "BUY" and decision.direction:
            spread = None
            if decision.direction == "UP":
                spread = yes_book.spread
            elif decision.direction == "DOWN":
                spread = no_book.spread
            
            if spread and spread > 0.10:
                decision.action = "HOLD"
                decision.direction = None
                decision.size_pct = 0.0
                decision.override_reasons.append(f"Spread too wide ({spread:.2f})")
                decision.was_overridden = True
                return decision
        
        # OVERRIDE 008: Minimum profit threshold
        # Skip this check in demo mode - demo is for testing the pipeline, not profitability
        if mode == "live" and decision.action == "BUY" and decision.take_profit_price:
            entry_estimate = 0.0
            if decision.direction == "UP" and yes_book.best_ask:
                entry_estimate = yes_book.best_ask
            elif decision.direction == "DOWN" and no_book.best_ask:
                entry_estimate = no_book.best_ask
            
            if entry_estimate > 0:
                gross_profit_pct = (decision.take_profit_price - entry_estimate) / entry_estimate
                entry_fee_pct = _calculate_fee_pct(entry_estimate)
                exit_fee_pct = _calculate_fee_pct(decision.take_profit_price)
                net_profit_pct = gross_profit_pct - entry_fee_pct - exit_fee_pct
                
                if net_profit_pct < 0.01:  # Less than 1% net profit
                    decision.action = "HOLD"
                    decision.direction = None
                    decision.size_pct = 0.0
                    decision.override_reasons.append("Net profit target below minimum after fees")
                    decision.was_overridden = True
                    return decision
        
        return decision


# ==============================================================================
# AI ENGINE (Main Interface)
# ==============================================================================

class AIStrategyEngine:
    """
    Main AI Strategy Engine interface.
    
    Orchestrates the full flow:
    1. Build user prompt from market data
    2. Call AI API
    3. Parse response
    4. Validate decision
    5. Apply risk manager overrides
    6. Return final decision
    """
    
    def __init__(
        self,
        ai_client,  # AIClient instance
        max_position_pct: float = DEFAULT_MAX_POSITION_PCT,
        max_session_loss_pct: float = 0.05,
        max_hourly_loss_pct: float = 0.15,
        starting_balance: float = 100.0,
        log_dir: str = DEFAULT_SESSION_LOG_DIR,
    ):
        """
        Initialize AI Strategy Engine.

        Args:
            ai_client: AIClient instance for API calls
            max_position_pct: Max position size constraint
            max_session_loss_pct: Max session loss threshold
            max_hourly_loss_pct: Max hourly loss threshold
            starting_balance: Initial daily balance
            log_dir: Directory for session decision logs
        """
        self.ai_client = ai_client
        self.max_position_pct = max_position_pct
        self.max_session_loss_pct = max_session_loss_pct
        self.max_hourly_loss_pct = max_hourly_loss_pct
        self.starting_balance = starting_balance
        self.log_dir = log_dir

        # Fallback mode state
        self._fallback_mode = False
        self._consecutive_failures = 0

        # Session-specific log file handle
        self._current_log_file = None
        self._current_session_id = None

        logger.info("AI Strategy Engine initialized")
    
    async def get_decision(
        self,
        session: SessionInfo,
        price_data: PriceData,
        yes_book: OrderBook,
        no_book: OrderBook,
        position: Optional[Position],
        balance: float,
        session_pnl: SessionPnL,
        momentum_10s: Optional[float],
        momentum_30s: Optional[float],
        hourly_pnl: float = 0.0,
        consecutive_losses: int = 0,
        sessions_traded: int = 0,
        win_rate: float = 0.0,
        daily_pnl: float = 0.0,
        session_start_balance: float = 100.0,
        mode: str = "demo",
    ) -> ValidatedDecision:
        """
        Get trading decision from AI.
        
        This is the main entry point for the AI engine.
        
        Args:
            session: Current session info
            price_data: Current price data
            yes_book: YES token order book
            no_book: NO token order book
            position: Current position
            balance: Current balance
            session_pnl: Session P&L tracking
            momentum_10s: 10-second price momentum
            momentum_30s: 30-second price momentum
            hourly_pnl: Hourly P&L
            consecutive_losses: Consecutive loss count
            sessions_traded: Sessions traded today
            win_rate: Today's win rate
            daily_pnl: Cumulative daily P&L
            session_start_balance: Session start balance
            mode: Bot mode
        
        Returns:
            Validated trading decision
        """
        # Check fallback mode
        if self._fallback_mode:
            decision = self._get_fallback_decision(
                position, balance, session.time_remaining
            )
            
            # Try to recover from fallback
            if await self._try_recover():
                self._fallback_mode = False
                self._consecutive_failures = 0
                logger.info("AI recovered - resuming normal strategy")
            
            return decision
        
        # Build user prompt
        user_prompt = UserPromptBuilder.build(
            session=session,
            price_data=price_data,
            yes_book=yes_book,
            no_book=no_book,
            position=position,
            balance=balance,
            session_pnl=session_pnl,
            momentum_10s=momentum_10s,
            momentum_30s=momentum_30s,
            max_position_pct=self.max_position_pct,
            consecutive_losses=consecutive_losses,
            sessions_traded=sessions_traded,
            win_rate=win_rate,
            daily_pnl=daily_pnl,
            mode=mode,
        )
        
        # Call AI API
        response_text, response_time = await self.ai_client.chat_completion(
            system_prompt=_SYSTEM_PROMPT,
            user_prompt=user_prompt,
        )
        
        # Check for failure
        if response_text is None:
            self._consecutive_failures += 1
            
            if self._consecutive_failures >= 3:
                self._fallback_mode = True
                logger.warning(f"AI failures: {self._consecutive_failures}, entering fallback mode")
            
            return self._get_fallback_decision(
                position, balance, session.time_remaining
            )
        
        # Reset failure counter on success
        self._consecutive_failures = 0
        
        # Parse response
        try:
            raw_decision = ResponseParser.parse(response_text)
        except ValueError as e:
            logger.error(f"Failed to parse AI response: {e}")
            self._consecutive_failures += 1
            return get_hold_decision("Parse error")
        
        # Validate decision
        validated = ResponseValidator.validate(
            raw_decision=raw_decision,
            session=session,
            position=position,
            balance=balance,
            yes_book=yes_book,
            no_book=no_book,
            max_position_pct=self.max_position_pct,
        )
        
        # Update metadata
        validated.ai_response_time_ms = response_time
        validated.raw_response = response_text
        
        # Apply risk manager overrides
        final_decision = RiskManagerOverride.apply_overrides(
            decision=validated,
            session=session,
            position=position,
            balance=balance,
            session_pnl=session_pnl,
            hourly_pnl=hourly_pnl,
            consecutive_losses=consecutive_losses,
            yes_book=yes_book,
            no_book=no_book,
            max_position_pct=self.max_position_pct,
            max_session_loss_pct=self.max_session_loss_pct,
            max_hourly_loss_pct=self.max_hourly_loss_pct,
            session_start_balance=session_start_balance,
            starting_balance=self.starting_balance,
            mode=mode,
        )
        
        # Log decision
        self._log_decision(
            decision=final_decision,
            session=session,
            balance=balance,
            position=position,
        )
        
        return final_decision
    
    def _get_fallback_decision(
        self,
        position: Optional[Position],
        balance: float,
        time_remaining: float,
    ) -> ValidatedDecision:
        """
        Get mechanical fallback decision when AI is unavailable.
        
        Conservative rules:
        - If no position: HOLD (never open without AI)
        - If position: use mechanical exit rules
        """
        if not position or not position.is_open:
            return get_hold_decision("Fallback mode - no position")
        
        # Mechanical exit rules
        if position.unrealized_pnl > position.entry_cost * 0.05:
            # Take 5%+ profit
            return ValidatedDecision(
                action="SELL",
                direction=position.direction,
                size_pct=1.0,
                take_profit_price=None,
                stop_loss_price=None,
                max_hold_seconds=None,
                confidence="MEDIUM",
                order_type="FAK",
                reasoning="Fallback: Taking 5%+ profit",
                ai_response_time_ms=0.0,
                timestamp=datetime.utcnow(),
                raw_response="",
            )
        
        if position.unrealized_pnl < -(position.entry_cost * 0.03):
            # Cut 3%+ loss
            return ValidatedDecision(
                action="SELL",
                direction=position.direction,
                size_pct=1.0,
                take_profit_price=None,
                stop_loss_price=None,
                max_hold_seconds=None,
                confidence="MEDIUM",
                order_type="FAK",
                reasoning="Fallback: Cutting 3%+ loss",
                ai_response_time_ms=0.0,
                timestamp=datetime.utcnow(),
                raw_response="",
            )
        
        if time_remaining < 45:
            # Exit early in fallback mode
            return ValidatedDecision(
                action="SELL",
                direction=position.direction,
                size_pct=1.0,
                take_profit_price=None,
                stop_loss_price=None,
                max_hold_seconds=None,
                confidence="MEDIUM",
                order_type="FAK",
                reasoning="Fallback: Early exit with <45s remaining",
                ai_response_time_ms=0.0,
                timestamp=datetime.utcnow(),
                raw_response="",
            )
        
        # Hold and wait for AI recovery
        return get_hold_decision("Fallback mode: waiting for AI")
    
    async def _try_recover(self) -> bool:
        """
        Try to recover from fallback mode by testing AI API.
        
        Returns:
            True if AI is available again
        """
        try:
            test_response, _ = await self.ai_client.chat_completion(
                system_prompt="You are a trading assistant.",
                user_prompt="Respond with JSON: {\"status\": \"ok\"}",
                use_json_mode=True,
            )
            return test_response is not None
        except Exception:
            return False
    
    def _log_decision(
        self,
        decision: ValidatedDecision,
        session: SessionInfo,
        balance: float,
        position: Optional[Position],
    ) -> None:
        """Log AI decision for analysis."""
        # Ensure log directory exists
        os.makedirs(self.log_dir, exist_ok=True)

        # Update session log file if session changed
        if self._current_session_id != session.condition_id:
            self._close_log_file()
            self._current_session_id = session.condition_id
            date_str = datetime.utcnow().strftime("%Y%m%d")
            log_path = os.path.join(
                self.log_dir,
                f"{date_str}_{session.condition_id}_ai_decisions.jsonl"
            )
            self._current_log_file = open(log_path, "a")
            logger.info(f"AI decision log: {log_path}")

        log_entry = {
            "timestamp": datetime.utcnow().isoformat(),
            "session_id": session.condition_id,
            "time_remaining_s": int(session.time_remaining),
            "ai_response_time_ms": decision.ai_response_time_ms,
            "decision": {
                "action": decision.action,
                "direction": decision.direction,
                "size_pct": decision.size_pct,
                "take_profit": decision.take_profit_price,
                "stop_loss": decision.stop_loss_price,
                "max_hold_seconds": decision.max_hold_seconds,
                "confidence": decision.confidence,
                "order_type": decision.order_type,
                "reasoning": decision.reasoning,
            },
            "was_overridden": decision.was_overridden,
            "override_reasons": decision.override_reasons,
            "balance": balance,
            "position": position.direction if position and position.is_open else None,
        }

        # Write to JSONL file
        if self._current_log_file:
            self._current_log_file.write(json.dumps(log_entry) + "\n")
            self._current_log_file.flush()

        logger.info(f"AI Decision: {decision.action} {decision.direction or ''} "
                   f"size={decision.size_pct:.1%} conf={decision.confidence} "
                   f"overridden={decision.was_overridden}")
        logger.debug(f"AI Decision log: {json.dumps(log_entry)}")

    def _close_log_file(self) -> None:
        """Close current session log file if open."""
        if self._current_log_file:
            try:
                self._current_log_file.close()
            except Exception:
                pass
            self._current_log_file = None

    def close_session(self) -> None:
        """
        Close the current session's log file.

        Call this when switching to a new session or shutting down the bot.
        """
        self._close_log_file()
        self._current_session_id = None

    def __del__(self):
        """Cleanup on deletion."""
        self._close_log_file()
    
    def should_call_ai(
        self,
        position: Optional[Position],
        time_remaining: float,
        time_since_last_call: float,
        data_is_stale: bool,
    ) -> bool:
        """
        Determine if AI should be called this cycle.
        
        Implements timing logic from PART 5, Section 5.8.
        
        Args:
            position: Current position
            time_remaining: Session time remaining
            time_since_last_call: Seconds since last AI call
            data_is_stale: Whether data is critically stale
        
        Returns:
            True if AI should be called
        """
        # Don't call if data is stale
        if data_is_stale:
            return False
        
        # Don't call for new BUY with <30s remaining
        if time_remaining < 30 and (not position or not position.is_open):
            return False
        
        # Call every 2-3s when no position
        if not position or not position.is_open:
            return time_since_last_call >= STRATEGY_LOOP_INTERVAL_IDLE
        
        # Call every 2s when position is open
        return time_since_last_call >= STRATEGY_LOOP_INTERVAL_ACTIVE
    
    def is_in_fallback_mode(self) -> bool:
        """Check if engine is in fallback mode."""
        return self._fallback_mode


# ==============================================================================
# HELPER FUNCTIONS
# ==============================================================================

def _seconds_to_human(seconds: float) -> str:
    """Convert seconds to human-readable string (Xm Ys)."""
    minutes = int(seconds // 60)
    secs = int(seconds % 60)
    if minutes > 0:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def _get_age_str(timestamp: Optional[float]) -> str:
    """Get age string for a timestamp."""
    if timestamp is None:
        return "N/A"
    
    age = datetime.utcnow().timestamp() - timestamp
    return f"{age:.1f}"


def _get_status_str(timestamp: Optional[float]) -> str:
    """Get status string based on staleness."""
    if timestamp is None:
        return "DISCONNECTED"
    
    age = datetime.utcnow().timestamp() - timestamp
    
    if age < 5:
        return "OK"
    elif age < DATA_STALE_WARNING_SECONDS:
        return "DELAYED"
    elif age < DATA_STALE_CRITICAL_SECONDS:
        return "STALE"
    else:
        return "CRITICAL"


def _format_token_prices(label: str, book: OrderBook) -> list[str]:
    """Format token price section for user prompt."""
    lines = [f"{label}:"]
    
    best_bid = f"${book.best_bid:.4f}" if book.best_bid else "N/A"
    best_ask = f"${book.best_ask:.4f}" if book.best_ask else "N/A"
    spread = f"${book.spread:.4f}" if book.spread else "N/A"
    midpoint = f"${book.midpoint:.4f}" if book.midpoint else "N/A"
    
    bid_depth = sum(level.size for level in book.bids[:5]) if book.bids else 0
    ask_depth = sum(level.size for level in book.asks[:5]) if book.asks else 0
    
    lines.append(f"  - Best Bid: {best_bid}  |  Best Ask: {best_ask}  |  Spread: {spread}")
    lines.append(f"  - Midpoint: {midpoint}")
    lines.append(f"  - Bid Depth: {int(bid_depth)} shares  |  Ask Depth: {int(ask_depth)} shares")
    
    return lines


def _calculate_fee_pct(price: Optional[float]) -> float:
    """
    Calculate fee percentage at a given price.
    
    Uses crypto fee formula: fee = p * 0.25 * (p * (1-p))^2 * 100
    """
    if price is None or price <= 0:
        return 0.0
    
    fee_rate = price * CRYPTO_FEE_RATE * ((price * (1 - price)) ** CRYPTO_FEE_EXPONENT)
    return fee_rate * 100  # Convert to percentage
