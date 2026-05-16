"""
Constants, rules, and limits for the Polymarket BTC 5M Trading Bot.

This is the single source of truth for all configuration values, API endpoints,
timing constraints, and safety rules.
"""

# ==============================================================================
# API ENDPOINTS
# ==============================================================================

CLOB_API_HOST = "https://clob.polymarket.com"
GAMMA_API_HOST = "https://gamma-api.polymarket.com"
RTDS_WS_URL = "wss://ws-live-data.polymarket.com"
MARKET_WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
USER_WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/user"
CHAIN_ID = 137  # Polygon Mainnet

# Endpoint constants for data collector
ENDPOINT_RTDS_WS = RTDS_WS_URL
ENDPOINT_MARKET_WS = MARKET_WS_URL
ENDPOINT_USER_WS = USER_WS_URL


# ==============================================================================
# RTDS SUBSCRIPTION TOPICS
# ==============================================================================

RTDS_TOPIC_CHAINLINK_CRYPTO = "crypto_prices_chainlink"
RTDS_TOPIC_BINANCE_CRYPTO = "crypto_prices"
RTDS_FILTER_BTC_CHAINLINK = '{"symbol":"btc/usd"}'
RTDS_FILTER_BTC_BINANCE = "btcusdt"


# ==============================================================================
# TIMING CONSTANTS
# ==============================================================================

# Session timing
SESSION_DURATION_SECONDS = 300  # 5 minutes
FORCE_EXIT_SECONDS_BEFORE_END = 20  # Force exit 20 seconds before session end
EFFECTIVE_TRADING_WINDOW = SESSION_DURATION_SECONDS - FORCE_EXIT_SECONDS_BEFORE_END  # 280 seconds

# Strategy loop intervals
STRATEGY_LOOP_INTERVAL_IDLE = 3.0  # Seconds between AI calls when no position (spec: 2-3s)
STRATEGY_LOOP_INTERVAL_ACTIVE = 1.0  # Seconds between checks when position is open (spec: 1s)
AI_CALL_TIMEOUT_SECONDS = 5.0  # Max time to wait for AI response

# WebSocket heartbeat intervals
HEARTBEAT_INTERVAL_RTDS = 5.0  # RTDS WebSocket: every 5 seconds
HEARTBEAT_INTERVAL_CLOB = 10.0  # Market/User Channel: every 10 seconds
HEARTBEAT_INTERVAL_REST = 5.0  # REST API heartbeat: every 5 seconds
HEARTBEAT_REST_TIMEOUT = 10.0  # If no heartbeat for 10s, orders are cancelled

# Additional heartbeat constants for data collector
WS_RTDS_HEARTBEAT_INTERVAL = int(HEARTBEAT_INTERVAL_RTDS)
WS_CLOB_HEARTBEAT_INTERVAL = int(HEARTBEAT_INTERVAL_CLOB)

# GTD expiration buffer
GTD_SECURITY_THRESHOLD = 60  # Must add 60 seconds to desired expiration

# Data staleness thresholds
DATA_STALE_WARNING_SECONDS = 10  # Mark as stale after 10 seconds
DATA_STALE_CRITICAL_SECONDS = 30  # Close positions after 30 seconds

# Session discovery polling
SESSION_DISCOVERY_POLL_INTERVAL = 10.0  # Poll Gamma API every 10 seconds

# REST API fallback polling (when WebSocket fails)
REST_FALLBACK_POLL_INTERVAL = 2.0  # Poll REST endpoints every 2 seconds


# ==============================================================================
# SAFETY LIMITS
# ==============================================================================

# Position limits (percentages as decimals)
DEFAULT_MAX_POSITION_PCT = 0.10  # Max 10% of balance per trade
DEFAULT_MAX_SESSION_LOSS_PCT = 0.05  # Stop trading if 5% loss in session
DEFAULT_MAX_HOURLY_LOSS_PCT = 0.15  # Pause bot if 15% loss in hour

# Slippage tolerance
DEFAULT_SLIPPAGE_TOLERANCE = 0.02  # 2 cents max slippage


# ==============================================================================
# FEE CALCULATION CONSTANTS (Crypto Markets)
# ==============================================================================

CRYPTO_FEE_RATE = 0.25  # 25% base rate
CRYPTO_FEE_EXPONENT = 2  # Exponent for fee formula
MIN_FEE_AMOUNT = 0.0001  # Minimum fee in USDC
MAKER_REBATE_RATE = 0.20  # 20% of taker fees redistributed to makers

# Effective fee rate percentages at various price points (for reference)
FEE_RATE_AT_50_CENTS = 1.56  # Maximum fee rate at $0.50
FEE_RATE_AT_40_60_CENTS = 1.44  # ~1.44% at $0.40 or $0.60
FEE_RATE_AT_30_70_CENTS = 1.10  # ~1.10% at $0.30 or $0.70
FEE_RATE_AT_20_80_CENTS = 0.64  # ~0.64% at $0.20 or $0.80
FEE_RATE_AT_10_90_CENTS = 0.20  # ~0.20% at $0.10 or $0.90
FEE_RATE_AT_5_95_CENTS = 0.06  # ~0.06% at $0.05 or $0.95
FEE_RATE_AT_1_99_CENTS = 0.00  # ~0.00% at $0.01 or $0.99

# Fee precision
FEE_DECIMAL_PLACES = 4  # Rounded to 4 decimal places


# ==============================================================================
# ORDER CONSTRAINTS
# ==============================================================================

# Price constraints
MIN_PRICE = 0.00
MAX_PRICE = 1.00
VALID_TICK_SIZES = ["0.1", "0.01", "0.001", "0.0001"]

# Tick size change thresholds (when tick_size changes mid-session)
TICK_SIZE_CHANGE_HIGH_PRICE = 0.96  # Above this, tick size may change
TICK_SIZE_CHANGE_LOW_PRICE = 0.04  # Below this, tick size may change

# Minimum order size (typical, must check at runtime)
TYPICAL_MIN_ORDER_SIZE = 5.0  # shares

# Batch order limit
MAX_BATCH_ORDER_SIZE = 15

# USDC decimal places
USDC_DECIMALS = 6
USDC_DECIMAL_MULTIPLIER = 10 ** USDC_DECIMALS


# ==============================================================================
# RECONNECTION PARAMETERS
# ==============================================================================

WS_RECONNECT_INITIAL_DELAY = 1.0  # Initial delay in seconds
WS_RECONNECT_MAX_DELAY = 30.0  # Maximum delay in seconds
WS_RECONNECT_MAX_ATTEMPTS = 10  # Maximum reconnection attempts

API_RETRY_INITIAL_DELAY = 1.0
API_RETRY_MAX_DELAY = 30.0
API_RETRY_MAX_ATTEMPTS = 3


# ==============================================================================
# RATE LIMITS (for reference, bot usage is well within limits)
# ==============================================================================

RATE_LIMIT_POST_ORDER_BURST = 3500  # per 10 seconds
RATE_LIMIT_POST_ORDER_SUSTAINED = 36000  # per 10 minutes
RATE_LIMIT_DELETE_ORDER_BURST = 3000  # per 10 seconds
RATE_LIMIT_BOOK_PRICE = 1500  # per 10 seconds
RATE_LIMIT_MIDPOINT = 1500  # per 10 seconds
RATE_LIMIT_BALANCE_GET = 200  # per 10 seconds
RATE_LIMIT_BALANCE_UPDATE = 50  # per 10 seconds

# Expected bot usage per session
EXPECTED_REQUESTS_PER_SESSION = 75  # Well within all limits

# Additional rate limits not yet defined
RATE_LIMIT_DELETE_ORDER_SUSTAINED = 30000  # per 10 minutes
RATE_LIMIT_BATCH_ORDER_BURST = 1000  # per 10 seconds
RATE_LIMIT_BATCH_ORDER_SUSTAINED = 15000  # per 10 minutes
RATE_LIMIT_CANCEL_ALL_BURST = 250  # per 10 seconds
RATE_LIMIT_CANCEL_ALL_SUSTAINED = 6000  # per 10 minutes
RATE_LIMIT_PRICES_HISTORY = 1000  # per 10 seconds
RATE_LIMIT_GAMMA_EVENTS = 500  # per 10 seconds
RATE_LIMIT_GAMMA_MARKETS = 300  # per 10 seconds
RATE_LIMIT_GAMMA_SEARCH = 350  # per 10 seconds


# ==============================================================================
# DEFAULT CONFIGURATION VALUES
# ==============================================================================

DEFAULT_MODE = "demo"
DEFAULT_STARTING_BALANCE = 100.0  # USDC
DEFAULT_LOG_LEVEL = "INFO"
DEFAULT_SESSION_LOG_DIR = "./logs/sessions/"

# AI defaults
DEFAULT_AI_MODEL = "gpt-4.1-nano-2025-04-14"
DEFAULT_AI_TIMEOUT = 5  # seconds
DEFAULT_AI_CALL_INTERVAL = 3  # seconds (when no position) - spec CONFIG_DEFAULT_002
DEFAULT_AI_CALL_INTERVAL_ACTIVE = 2  # seconds (when position open) - spec CONFIG_DEFAULT_002
# Note: STRATEGY_LOOP_INTERVAL_ACTIVE (1s) controls checks, this controls AI calls

# Session discovery
DEFAULT_DISCOVERY_METHOD = "gamma_api"
BTC_5M_SEARCH_TAGS = ["crypto", "bitcoin", "btc"]

# Order type default
DEFAULT_ORDER_TYPE = "FOK"  # Fill-Or-Kill

# Logging defaults (extended)
DEFAULT_LOG_TRADES = True
DEFAULT_LOG_AI_DECISIONS = True
DEFAULT_LOG_PRICE_STREAM = False  # Too verbose


# ==============================================================================
# ERROR CODES
# ==============================================================================

class ErrorCode:
    """Error codes returned by Polymarket API."""
    FOK_NOT_FILLED = "FOK_ORDER_NOT_FILLED_ERROR"
    NOT_ENOUGH_BALANCE = "INVALID_ORDER_NOT_ENOUGH_BALANCE"
    POST_ONLY_REJECTED = "INVALID_POST_ONLY_ORDER"
    MARKET_NOT_READY = "MARKET_NOT_READY"
    ORDER_DELAYED = "ORDER_DELAYED"
    MIN_TICK_SIZE = "INVALID_ORDER_MIN_TICK_SIZE"
    MIN_SIZE = "INVALID_ORDER_MIN_SIZE"
    DUPLICATED = "INVALID_ORDER_DUPLICATED"
    ADDRESS_BANNED = "ADDRESS_BANNED"
    CLOSED_ONLY = "ADDRESS_CLOSED_ONLY"
    UNAUTHORIZED = "UNAUTHORIZED"
    TRADING_DISABLED = "TRADING_DISABLED"


# ==============================================================================
# HTTP STATUS CODES FOR RETRY LOGIC
# ==============================================================================

RETRYABLE_HTTP_CODES = {429, 425, 500, 502, 503, 504}
FATAL_HTTP_CODES = {401, 403}

# Retry configuration for 425 (matching engine restart)
MATCHING_ENGINE_RESTART_MAX_RETRIES = 10
MATCHING_ENGINE_RESTART_INITIAL_DELAY = 1.0
MATCHING_ENGINE_RESTART_EXPECTED_DURATION = 90  # seconds


# ==============================================================================
# MATCHING ENGINE MAINTENANCE WINDOW
# ==============================================================================

# Tuesdays, 7:00 AM ET (14:00 Turkey / Istanbul time)
# Duration: ~90 seconds
MAINTENANCE_DAY_OF_WEEK = 1  # Monday=0, Tuesday=1
MAINTENANCE_HOUR_UTC = 12  # 7 AM ET = 12:00 UTC (during EST), 11:00 UTC (during EDT)


# ==============================================================================
# AUTHENTICATION RULES
# ==============================================================================

# L1 Authentication - API credential creation
AUTH_CREATION_METHOD = "EIP-712"  # EIP-712 signature with private key
AUTH_MAX_ACTIVE_KEYS = 1  # Each wallet can only have ONE active API key

# L2 Authentication - Request headers
AUTH_HEADER_ADDRESS = "POLY_ADDRESS"
AUTH_HEADER_SIGNATURE = "POLY_SIGNATURE"
AUTH_HEADER_TIMESTAMP = "POLY_TIMESTAMP"
AUTH_HEADER_API_KEY = "POLY_API_KEY"
AUTH_HEADER_PASSPHRASE = "POLY_PASSPHRASE"
AUTH_SIGNATURE_METHOD = "HMAC-SHA256"

# Signature types for ClobClient initialization
SIGNATURE_TYPE_EOA = 0  # Standalone wallet
SIGNATURE_TYPE_POLY_PROXY = 1  # Magic Link account
SIGNATURE_TYPE_GNOSIS_SAFE = 2  # Browser wallet with proxy

# Private key requirement
AUTH_PRIVATE_KEY_REQUIRED_FOR_ORDERS = True  # Needed for EVERY order placement


# ==============================================================================
# WEBSOCKET MESSAGE TYPES
# ==============================================================================

WS_MESSAGE_PING = "PING"
WS_MESSAGE_PONG = "PONG"
WS_EVENT_PRICE_CHANGE = "price_change"
WS_EVENT_BOOK_UPDATE = "book"
WS_EVENT_TRADE = "last_trade_price"
WS_EVENT_TICK_SIZE_CHANGE = "tick_size_change"
WS_EVENT_NEW_MARKET = "new_market"
WS_EVENT_MARKET_RESOLVED = "market_resolved"
WS_EVENT_BEST_BID_ASK = "best_bid_ask"  # Enabled when custom_feature_enabled = true


# ==============================================================================
# LOGGING FORMATS
# ==============================================================================

LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
