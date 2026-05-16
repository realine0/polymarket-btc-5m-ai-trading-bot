"""
Polymarket BTC 5-Minute Session Trading Bot

A Python trading bot for Polymarket's BTC 5-minute Up/Down session markets.
"""

__version__ = "1.0.0"
__author__ = "PolyMarket BTC Bot"

from .models import (
    SessionInfo,
    SessionLifecycleState,
    TokenID,
    BotState,
    Position,
    Trade,
    TradeAction,
    TradeConfig,
    OrderType,
    TokenSide,
    SimulatedFill,
    FillLevel,
    BalanceHistoryEntry,
)

from .constants import (
    GAMMA_API_HOST,
    CLOB_API_HOST,
    SESSION_DURATION_SECONDS,
    FORCE_EXIT_SECONDS_BEFORE_END,
)

from .config_loader import (
    BotConfig,
    TradingConfig,
    AIConfig,
    DiscoveryConfig,
    WebSocketConfig,
    HeartbeatConfig,
    LoggingConfig,
    CircuitBreakerConfig,
    MatchingEngineConfig,
    EndpointsConfig,
    SecretsConfig,
    load_config,
    validate_config,
)

from .gamma_api import GammaAPIClient, GammaMarket
from .strike_parser import parse_strike_price, format_strike_price
from .session_discovery import (
    SessionManager,
    SessionDiscoveryError,
    NoActiveSessionError,
    SessionMetadataError,
    discover_and_subscribe,
)

from .ai_client import AIClient
from .ai_engine import (
    AIStrategyEngine,
    ValidatedDecision,
    UserPromptBuilder,
    ResponseParser,
    ResponseValidator,
    RiskManagerOverride,
    get_hold_decision,
)
from .fast_engine import (
    FastTradingEngine,
    FastEngineConfig,
    FastEngineDecision,
    MomentumCalculator,
    get_default_config,
    get_aggressive_config,
    get_conservative_config,
)
from .ai_strategist import (
    AIStrategist,
    SessionPerformance,
    MarketContext,
    create_market_context,
)
from .dashboard import (
    LiveDashboard,
    DashboardState,
    create_dashboard,
)

from .demo_execution import (
    VirtualBalanceManager,
    FillSimulator,
    DemoExecutionEngine,
)

from .demo_reporter import DemoReporter

from .data_collector import (
    DataCollector,
    MarketDataSnapshot,
)

__all__ = [
    # Version
    "__version__",
    "__author__",
    
    # Models
    "SessionInfo",
    "SessionLifecycleState",
    "TokenID",
    "BotState",
    "Position",
    "Trade",
    "TradeAction",
    "TradeConfig",
    "OrderType",
    "TokenSide",
    "SimulatedFill",
    "FillLevel",
    "BalanceHistoryEntry",
    
    # Constants
    "GAMMA_API_HOST",
    "CLOB_API_HOST",
    "SESSION_DURATION_SECONDS",
    "FORCE_EXIT_SECONDS_BEFORE_END",
    
    # Configuration (PART 10)
    "BotConfig",
    "TradingConfig",
    "AIConfig",
    "DiscoveryConfig",
    "WebSocketConfig",
    "HeartbeatConfig",
    "LoggingConfig",
    "CircuitBreakerConfig",
    "MatchingEngineConfig",
    "EndpointsConfig",
    "SecretsConfig",
    "load_config",
    "validate_config",
    
    # Gamma API
    "GammaAPIClient",
    "GammaMarket",
    
    # Strike parser
    "parse_strike_price",
    "format_strike_price",
    
    # Session discovery
    "SessionManager",
    "SessionDiscoveryError",
    "NoActiveSessionError",
    "SessionMetadataError",
    "discover_and_subscribe",
    
    # AI Client
    "AIClient",
    
    # AI Strategy Engine (Legacy - kept for compatibility)
    "AIStrategyEngine",
    "ValidatedDecision",
    "UserPromptBuilder",
    "ResponseParser",
    "ResponseValidator",
    "RiskManagerOverride",
    "get_hold_decision",
    
    # Fast Trading Engine (Layer 1)
    "FastTradingEngine",
    "FastEngineConfig",
    "FastEngineDecision",
    "MomentumCalculator",
    "get_default_config",
    "get_aggressive_config",
    "get_conservative_config",
    
    # AI Strategist (Layer 2)
    "AIStrategist",
    "SessionPerformance",
    "MarketContext",
    "create_market_context",
    
    # Demo Mode (PART 8)
    "VirtualBalanceManager",
    "FillSimulator",
    "DemoExecutionEngine",
    "DemoReporter",
    
    # Data Collector (PART 4)
    "DataCollector",
    "MarketDataSnapshot",
]
