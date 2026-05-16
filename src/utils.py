"""
Utility functions for the Polymarket BTC 5M Trading Bot.

Helper functions for time handling, price calculations, logging setup, etc.
"""

import logging
import os
from datetime import datetime
from typing import Optional
import asyncio
import json

from .constants import (
    USDC_DECIMAL_MULTIPLIER,
    CRYPTO_FEE_RATE,
    CRYPTO_FEE_EXPONENT,
    MIN_FEE_AMOUNT,
    DEFAULT_LOG_LEVEL,
    DEFAULT_SESSION_LOG_DIR,
    LOG_FORMAT,
    LOG_DATE_FORMAT,
)


# ==============================================================================
# TIME UTILITIES
# ==============================================================================

def get_current_timestamp() -> float:
    """Get current Unix timestamp."""
    return datetime.now().timestamp()


def timestamp_to_datetime(ts: float) -> datetime:
    """Convert Unix timestamp to datetime object."""
    return datetime.fromtimestamp(ts)


def seconds_to_human(seconds: float) -> str:
    """Convert seconds to human-readable string (MM:SS)."""
    minutes = int(seconds // 60)
    secs = int(seconds % 60)
    return f"{minutes:02d}:{secs:02d}"


def is_within_seconds(timestamp: float, seconds: float) -> bool:
    """Check if a timestamp is within N seconds from now."""
    return (get_current_timestamp() - timestamp) <= seconds


def is_time_before_session_end(session_end: float, seconds_before: int) -> bool:
    """Check if we are approaching session end (within N seconds)."""
    remaining = session_end - get_current_timestamp()
    return remaining <= seconds_before


def calculate_force_exit_time(session_end: float, seconds_before: int) -> float:
    """Calculate the timestamp when forced exit should occur."""
    return session_end - seconds_before


# ==============================================================================
# PRICE CALCULATION UTILITIES
# ==============================================================================

def calculate_taker_fee(shares: float, price: float) -> float:
    """
    Calculate taker fee for crypto markets using Polymarket formula.
    
    Fee = C × p × feeRate × (p × (1 - p))^exponent
    - C = number of shares
    - p = price
    - feeRate = 0.25 (crypto markets)
    - exponent = 2 (crypto markets)
    """
    fee = shares * price * CRYPTO_FEE_RATE * ((price * (1 - price)) ** CRYPTO_FEE_EXPONENT)
    
    # Round to 4 decimal places
    fee = round(fee, 4)
    
    # Enforce minimum fee
    return max(fee, MIN_FEE_AMOUNT)


def calculate_midpoint(best_bid: Optional[float], best_ask: Optional[float]) -> Optional[float]:
    """Calculate the midpoint price from best bid and ask."""
    if best_bid is None or best_ask is None:
        return None
    return (best_bid + best_ask) / 2.0


def calculate_slippage_pct(expected_price: float, actual_price: float, side: str) -> float:
    """
    Calculate slippage percentage.
    
    For buys: slippage is (actual - expected) / expected
    For sells: slippage is (expected - actual) / expected
    """
    if expected_price == 0:
        return 0.0
    
    if side.upper() == "BUY":
        return ((actual_price - expected_price) / expected_price) * 100.0
    else:
        return ((expected_price - actual_price) / expected_price) * 100.0


def calculate_pnl(
    entry_price: float,
    exit_price: float,
    shares: float,
    buy_fee: float,
    sell_fee: float,
) -> float:
    """
    Calculate net profit/loss from a round trip trade.
    
    profit = (exit_price - entry_price) × shares - buy_fee - sell_fee
    """
    gross_profit = (exit_price - entry_price) * shares
    return gross_profit - buy_fee - sell_fee


def calculate_position_size_pct(balance: float, price: float, pct: float) -> float:
    """Calculate number of shares to buy given percentage of balance."""
    usdc_amount = balance * pct
    return usdc_amount / price if price > 0 else 0.0


def usdc_to_internal(usdc_amount: float) -> int:
    """Convert USDC amount to internal format (6 decimals)."""
    return int(usdc_amount * USDC_DECIMAL_MULTIPLIER)


def internal_to_usdc(internal_amount: int) -> float:
    """Convert internal amount to USDC."""
    return internal_amount / USDC_DECIMAL_MULTIPLIER


def round_to_tick_size(price: float, tick_size: str) -> float:
    """Round price to conform to tick size."""
    tick = float(tick_size)
    return round(price / tick) * tick


def calculate_gtd_expiration(desired_lifetime_seconds: float) -> float:
    """
    Calculate GTD expiration timestamp with security threshold.
    
    GTD orders require a 60-second security threshold.
    To expire in N seconds, set expiration = now + 60 + N
    
    Args:
        desired_lifetime_seconds: How long you want the order to live
        
    Returns:
        Unix timestamp for GTD expiration
    """
    from .constants import GTD_SECURITY_THRESHOLD
    return get_current_timestamp() + GTD_SECURITY_THRESHOLD + desired_lifetime_seconds


def calculate_session_aligned_gtd(session_end_time: float) -> float:
    """
    Calculate GTD expiration aligned with session end (minus force exit buffer).
    
    For session-aligned orders: expiration = session_end - 20 + 60
    
    Args:
        session_end_time: Session end Unix timestamp
        
    Returns:
        Unix timestamp for GTD expiration
    """
    from .constants import FORCE_EXIT_SECONDS_BEFORE_END, GTD_SECURITY_THRESHOLD
    return session_end_time - FORCE_EXIT_SECONDS_BEFORE_END + GTD_SECURITY_THRESHOLD


# ==============================================================================
# MOMENTUM AND VOLATILITY CALCULATIONS
# ==============================================================================

def calculate_momentum(current_price: float, past_price: float) -> float:
    """
    Calculate price momentum as percentage change.
    
    Returns positive if price went up, negative if price went down.
    """
    if past_price == 0:
        return 0.0
    return ((current_price - past_price) / past_price) * 100.0


def calculate_volatility(prices: list[float]) -> float:
    """
    Calculate volatility as standard deviation of price changes.
    
    Returns volatility in percentage terms.
    """
    if len(prices) < 2:
        return 0.0
    
    # Calculate price changes
    changes = []
    for i in range(1, len(prices)):
        if prices[i-1] != 0:
            changes.append((prices[i] - prices[i-1]) / prices[i-1])
    
    if not changes:
        return 0.0
    
    # Calculate mean
    mean = sum(changes) / len(changes)
    
    # Calculate variance
    variance = sum((c - mean) ** 2 for c in changes) / len(changes)
    
    # Return standard deviation as percentage
    return (variance ** 0.5) * 100.0


# ==============================================================================
# LOGGING SETUP
# ==============================================================================

def setup_logging(
    level: str = DEFAULT_LOG_LEVEL,
    log_dir: str = DEFAULT_SESSION_LOG_DIR,
) -> logging.Logger:
    """
    Set up logging for the bot.
    
    Creates log directory if it doesn't exist.
    Returns a logger instance.
    """
    # Create log directory if needed
    os.makedirs(log_dir, exist_ok=True)
    
    # Configure root logger
    logging.basicConfig(
        level=getattr(logging, level.upper()),
        format=LOG_FORMAT,
        datefmt=LOG_DATE_FORMAT,
    )
    
    return logging.getLogger("polymarket_btc_bot")


def get_session_logger(session_id: str, log_dir: str = DEFAULT_SESSION_LOG_DIR) -> logging.Logger:
    """
    Get a logger for a specific session.
    
    Creates a separate log file for the session.
    """
    os.makedirs(log_dir, exist_ok=True)
    
    logger = logging.getLogger(f"session_{session_id}")
    logger.setLevel(logging.DEBUG)
    
    # Add file handler if not already present
    if not logger.handlers:
        log_file = os.path.join(log_dir, f"{session_id}.log")
        handler = logging.FileHandler(log_file)
        handler.setLevel(logging.DEBUG)
        handler.setFormatter(logging.Formatter(LOG_FORMAT, LOG_DATE_FORMAT))
        logger.addHandler(handler)
    
    return logger


# ==============================================================================
# ASYNC UTILITIES
# ==============================================================================

async def async_sleep(seconds: float) -> None:
    """Async sleep with cancellation support."""
    try:
        await asyncio.sleep(seconds)
    except asyncio.CancelledError:
        raise


async def wait_with_timeout(coro, timeout: float):
    """
    Wait for a coroutine with timeout.
    
    Returns the result or raises asyncio.TimeoutError.
    """
    return await asyncio.wait_for(coro, timeout=timeout)


# ==============================================================================
# VALIDATION UTILITIES
# ==============================================================================

def validate_price(price: float) -> bool:
    """Validate that price is within acceptable range."""
    return 0.0 < price < 1.0


def validate_tick_size(tick_size: str) -> bool:
    """Validate that tick size is one of the allowed values."""
    return tick_size in ["0.1", "0.01", "0.001", "0.0001"]


def validate_token_id(token_id: str) -> bool:
    """Validate token ID format (basic check)."""
    # Token IDs are hex strings, typically starting with 0x
    if not token_id:
        return False
    if token_id.startswith("0x"):
        try:
            int(token_id, 16)
            return True
        except ValueError:
            return False
    return len(token_id) > 0


def validate_percentage(pct: float) -> bool:
    """Validate that a percentage is between 0 and 1."""
    return 0.0 <= pct <= 1.0


# ==============================================================================
# DATA PARSING UTILITIES
# ==============================================================================

def parse_json_safely(json_str: str, default=None):
    """Parse JSON string safely, returning default on failure."""
    try:
        return json.loads(json_str)
    except (json.JSONDecodeError, TypeError):
        return default


def format_tokens(tokens: list[str]) -> str:
    """Format list of token IDs for API requests."""
    return ",".join(tokens)


# ==============================================================================
# CONFIGURATION HELPERS
# ==============================================================================

def get_env_var(name: str, default: Optional[str] = None) -> str:
    """
    Get environment variable with optional default.
    
    Raises ValueError if variable not found and no default provided.
    """
    value = os.getenv(name, default)
    if value is None:
        raise ValueError(f"Required environment variable '{name}' not found")
    return value


def get_env_bool(name: str, default: bool = False) -> bool:
    """Get boolean environment variable."""
    value = os.getenv(name, str(default)).lower()
    return value in ("true", "1", "yes", "on")


def get_env_float(name: str, default: float = 0.0) -> float:
    """Get float environment variable."""
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def get_env_int(name: str, default: int = 0) -> int:
    """Get integer environment variable."""
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


# ==============================================================================
# WEBSOCKET HELPERS
# ==============================================================================

def create_ping_message() -> str:
    """Create a PING message for WebSocket."""
    return "PING"


def create_market_subscription(token_ids: list[str]) -> str:
    """Create a market subscription message for CLOB WebSocket."""
    return json.dumps({
        "type": "market",
        "assets_ids": token_ids,
        "custom_feature_enabled": True
    })


def create_user_subscription(condition_id: str) -> str:
    """Create a user subscription message for CLOB WebSocket."""
    return json.dumps({
        "type": "user",
        "markets": [condition_id]
    })


def create_rtds_subscription(topic: str, filters: str) -> str:
    """Create an RTDS subscription message."""
    return json.dumps({
        "type": "subscribe",
        "topic": topic,
        "filters": filters
    })


# ==============================================================================
# ERROR CLASSIFICATION
# ==============================================================================

def is_retryable_http_code(status_code: int) -> bool:
    """Check if an HTTP status code indicates a retryable condition."""
    from .constants import RETRYABLE_HTTP_CODES
    return status_code in RETRYABLE_HTTP_CODES


def is_fatal_http_code(status_code: int) -> bool:
    """Check if an HTTP status code indicates a fatal condition (stop bot)."""
    from .constants import FATAL_HTTP_CODES
    return status_code in FATAL_HTTP_CODES


def is_retryable_error(error_code: str) -> bool:
    """
    Check if an error code indicates a retryable HTTP condition.
    
    These are network/infrastructure issues that can be retried:
    - 429 Too Many Requests
    - 425 Too Early (matching engine restart)
    - 500/502/503/504 Server errors
    """
    return error_code in {"429", "425"} or error_code.startswith("5")


def is_adaptable_error(error_code: str) -> bool:
    """
    Check if an error code requires strategy adaptation (not simple retry).
    
    These errors require changing the approach, not just retrying:
    - FOK not filled -> reduce size or switch to FAK
    - Not enough balance -> reduce position size
    - Post-only rejected -> adjust price
    - Market not ready -> wait
    - Invalid tick size -> refetch tick_size
    - Invalid min size -> increase order size
    """
    from .constants import ErrorCode
    adaptable_codes = {
        ErrorCode.FOK_NOT_FILLED,
        ErrorCode.NOT_ENOUGH_BALANCE,
        ErrorCode.POST_ONLY_REJECTED,
        ErrorCode.MARKET_NOT_READY,
        ErrorCode.MIN_TICK_SIZE,
        ErrorCode.MIN_SIZE,
        ErrorCode.ORDER_DELAYED,
    }
    return error_code in adaptable_codes


def is_fatal_error(error_code: str) -> bool:
    """Check if an error code indicates a fatal condition (stop bot)."""
    from .constants import ErrorCode
    fatal_codes = {
        ErrorCode.ADDRESS_BANNED,
        ErrorCode.CLOSED_ONLY,
        ErrorCode.TRADING_DISABLED,
        ErrorCode.UNAUTHORIZED,
    }
    return error_code in fatal_codes


def should_reconnect_on_error(error_code: str) -> bool:
    """Check if we should reconnect WebSocket on this error."""
    # Reconnect on rate limiting (429) or server errors (5xx)
    return "429" in error_code or error_code.startswith("5")


# ==============================================================================
# MAINTENANCE WINDOW DETECTION
# ==============================================================================

def is_matching_engine_maintenance_window() -> bool:
    """
    Check if current time is within the matching engine maintenance window.
    
    Maintenance: Tuesdays, 7:00 AM ET, ~90 seconds duration
    """
    from datetime import datetime
    from .constants import (
        MAINTENANCE_DAY_OF_WEEK,
        MAINTENANCE_HOUR_UTC,
        MATCHING_ENGINE_RESTART_EXPECTED_DURATION
    )
    
    now = datetime.utcnow()
    
    # Check if it's Tuesday
    if now.weekday() != MAINTENANCE_DAY_OF_WEEK:
        return False
    
    # Check if we're within the maintenance hour window (11:00 or 12:00 UTC)
    current_hour = now.hour
    current_minute = now.minute
    current_second = now.second
    
    # Check both possible UTC hours (11 for EDT, 12 for EST)
    for hour in [11, 12]:
        if current_hour == hour:
            # Calculate seconds into the hour
            seconds_into_hour = current_minute * 60 + current_second
            # Maintenance window: from hour:00:00 to hour:01:30 (90 seconds)
            if seconds_into_hour <= MATCHING_ENGINE_RESTART_EXPECTED_DURATION + 30:  # +30s buffer
                return True
    
    return False


# ==============================================================================
# EXPONENTIAL BACKOFF
# ==============================================================================

def calculate_backoff_delay(attempt: int, initial_delay: float = 1.0, max_delay: float = 30.0) -> float:
    """
    Calculate exponential backoff delay.
    
    Delay doubles with each attempt, capped at max_delay.
    
    Args:
        attempt: Current attempt number (0-based)
        initial_delay: Initial delay in seconds
        max_delay: Maximum delay in seconds
        
    Returns:
        Delay in seconds for this attempt
    """
    import math
    return min(initial_delay * (2 ** attempt), max_delay)
