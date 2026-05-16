"""
Configuration loader for the Polymarket BTC 5M Trading Bot.

This module provides configuration dataclasses and functions to load
configuration from YAML files and environment variables.

Based on PART 10 specification.
"""

import os
import logging
from pathlib import Path
from dataclasses import dataclass, field
from typing import List, Optional

try:
    import yaml
except ImportError:
    yaml = None

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None


logger = logging.getLogger("polymarket_btc_bot.config")


@dataclass
class TradingConfig:
    """Trading parameters configuration."""
    max_position_pct: float = 0.10
    max_session_loss_pct: float = 0.05
    max_hourly_loss_pct: float = 0.15
    force_exit_seconds: int = 20
    min_time_for_new_trade: int = 30
    preferred_order_type: str = "FOK"
    slippage_tolerance: float = 0.02
    consecutive_loss_cooldown: int = 5
    consecutive_loss_size_reduce: int = 3
    min_net_profit_pct: float = 0.01
    max_entry_spread: float = 0.10
    max_liquidity_fraction: float = 0.50


@dataclass
class AIConfig:
    """AI configuration parameters."""
    model: str = "gpt-4.1-nano-2025-04-14"
    base_url: str = ""
    api_key: str = ""
    timeout_seconds: int = 5
    call_interval_idle: int = 3
    call_interval_active: int = 2
    temperature: float = 0.3
    max_tokens: int = 1024
    max_consecutive_failures: int = 3


@dataclass
class DiscoveryConfig:
    """Session discovery configuration."""
    primary_method: str = "gamma_api"
    poll_interval: int = 10
    series_slug: str = ""
    search_keywords: List[str] = field(default_factory=lambda: ["Bitcoin", "BTC", "5-minute", "5 minute"])
    preload_window_seconds: int = 30


@dataclass
class WebSocketConfig:
    """WebSocket connection configuration."""
    reconnect_initial_delay: int = 1
    reconnect_max_delay: int = 30
    reconnect_max_attempts: int = 20
    rtds_heartbeat_interval: int = 5
    clob_heartbeat_interval: int = 10
    stale_warning_seconds: int = 10
    stale_critical_seconds: int = 30
    stale_force_exit_seconds: int = 30


@dataclass
class HeartbeatConfig:
    """REST API heartbeat configuration."""
    interval: int = 5


@dataclass
class LoggingConfig:
    """Logging configuration."""
    level: str = "INFO"
    log_trades: bool = True
    log_ai_decisions: bool = False
    log_price_stream: bool = False
    log_orderbook_updates: bool = False
    session_log_dir: str = "./logs/sessions"
    daily_log_dir: str = "./logs/daily"
    dashboard_refresh_interval: int = 5


@dataclass
class CircuitBreakerConfig:
    """Circuit breaker configuration."""
    cooldown_minutes: int = 30
    balance_drop_alert_pct: float = 0.50


@dataclass
class MatchingEngineConfig:
    """Matching engine maintenance configuration."""
    pre_restart_buffer_minutes: int = 5
    restart_day: str = "Tuesday"
    restart_hour_et: int = 7


@dataclass
class EndpointsConfig:
    """Polymarket API endpoint configuration."""
    clob_api: str = "https://clob.polymarket.com"
    gamma_api: str = "https://gamma-api.polymarket.com"
    rtds_ws: str = "wss://ws-live-data.polymarket.com"
    market_ws: str = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
    user_ws: str = "wss://ws-subscriptions-clob.polymarket.com/ws/user"
    chain_id: int = 137


@dataclass
class SecretsConfig:
    """Secrets configuration (from environment variables only)."""
    private_key: str = ""
    api_key: str = ""
    api_secret: str = ""
    api_passphrase: str = ""
    wallet_address: str = ""
    funder_address: str = ""
    signature_type: int = 0
    api_nonce: int = 0


@dataclass
class BotConfig:
    """
    Main bot configuration container.
    
    This is the top-level configuration object that contains all
    sub-configurations for the bot.
    """
    mode: str = "demo"
    starting_balance: float = 100.00
    trading: TradingConfig = field(default_factory=TradingConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    discovery: DiscoveryConfig = field(default_factory=DiscoveryConfig)
    websocket: WebSocketConfig = field(default_factory=WebSocketConfig)
    heartbeat: HeartbeatConfig = field(default_factory=HeartbeatConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    circuit_breaker: CircuitBreakerConfig = field(default_factory=CircuitBreakerConfig)
    matching_engine: MatchingEngineConfig = field(default_factory=MatchingEngineConfig)
    endpoints: EndpointsConfig = field(default_factory=EndpointsConfig)
    secrets: SecretsConfig = field(default_factory=SecretsConfig)
    
    # Convenience properties for Reporter compatibility
    @property
    def session_log_dir(self) -> str:
        return self.logging.session_log_dir
    
    @property
    def daily_log_dir(self) -> str:
        return self.logging.daily_log_dir


def load_config(
    config_path: str = "config/settings.yaml",
    env_path: str = "config/.env"
) -> BotConfig:
    """
    Load configuration from YAML file and environment variables.
    
    Environment variables override YAML values for secrets.
    
    Args:
        config_path: Path to the YAML configuration file
        env_path: Path to the .env file with secrets
    
    Returns:
        BotConfig object with all configuration loaded
    """
    # Load .env file if dotenv is available
    if load_dotenv:
        load_dotenv(env_path)
    
    # Load YAML if yaml is available
    yaml_config = {}
    if yaml:
        config_file = Path(config_path)
        if config_file.exists():
            with open(config_file) as f:
                yaml_config = yaml.safe_load(f) or {}
        else:
            logger.warning(f"Config file not found: {config_path}, using defaults")
    else:
        logger.warning("PyYAML not installed, using default configuration")
    
    # Build config object
    config = BotConfig()
    
    # Top-level
    config.mode = yaml_config.get("mode", "demo")
    config.starting_balance = yaml_config.get("starting_balance", 100.00)
    
    # Trading
    trading_yaml = yaml_config.get("trading", {})
    if trading_yaml:
        config.trading = TradingConfig(
            max_position_pct=trading_yaml.get("max_position_pct", 0.10),
            max_session_loss_pct=trading_yaml.get("max_session_loss_pct", 0.05),
            max_hourly_loss_pct=trading_yaml.get("max_hourly_loss_pct", 0.15),
            force_exit_seconds=trading_yaml.get("force_exit_seconds", 20),
            min_time_for_new_trade=trading_yaml.get("min_time_for_new_trade", 30),
            preferred_order_type=trading_yaml.get("preferred_order_type", "FOK"),
            slippage_tolerance=trading_yaml.get("slippage_tolerance", 0.02),
            consecutive_loss_cooldown=trading_yaml.get("consecutive_loss_cooldown", 5),
            consecutive_loss_size_reduce=trading_yaml.get("consecutive_loss_size_reduce", 3),
            min_net_profit_pct=trading_yaml.get("min_net_profit_pct", 0.01),
            max_entry_spread=trading_yaml.get("max_entry_spread", 0.10),
            max_liquidity_fraction=trading_yaml.get("max_liquidity_fraction", 0.50),
        )
    
    # AI
    ai_yaml = yaml_config.get("ai", {})
    config.ai = AIConfig(
        model=ai_yaml.get("model", "gpt-4.1-nano-2025-04-14"),
        base_url=os.getenv("AI_BASE_URL", ai_yaml.get("base_url", "")).replace("${AI_BASE_URL}", os.getenv("AI_BASE_URL", "")),
        api_key=os.getenv("AI_API_KEY", ai_yaml.get("api_key", "")).replace("${AI_API_KEY}", os.getenv("AI_API_KEY", "")),
        timeout_seconds=ai_yaml.get("timeout_seconds", 5),
        call_interval_idle=ai_yaml.get("call_interval_idle", 3),
        call_interval_active=ai_yaml.get("call_interval_active", 2),
        temperature=ai_yaml.get("temperature", 0.3),
        max_tokens=ai_yaml.get("max_tokens", 1024),
        max_consecutive_failures=ai_yaml.get("max_consecutive_failures", 3)
    )
    
    # Discovery
    disc_yaml = yaml_config.get("discovery", {})
    if disc_yaml:
        config.discovery = DiscoveryConfig(
            primary_method=disc_yaml.get("primary_method", "gamma_api"),
            poll_interval=disc_yaml.get("poll_interval", 10),
            series_slug=disc_yaml.get("series_slug", ""),
            search_keywords=disc_yaml.get("search_keywords", ["Bitcoin", "BTC", "5-minute", "5 minute"]),
            preload_window_seconds=disc_yaml.get("preload_window_seconds", 30)
        )
    
    # WebSocket
    ws_yaml = yaml_config.get("websocket", {})
    if ws_yaml:
        config.websocket = WebSocketConfig(
            reconnect_initial_delay=ws_yaml.get("reconnect_initial_delay", 1),
            reconnect_max_delay=ws_yaml.get("reconnect_max_delay", 30),
            reconnect_max_attempts=ws_yaml.get("reconnect_max_attempts", 20),
            rtds_heartbeat_interval=ws_yaml.get("rtds_heartbeat_interval", 5),
            clob_heartbeat_interval=ws_yaml.get("clob_heartbeat_interval", 10),
            stale_warning_seconds=ws_yaml.get("stale_warning_seconds", 10),
            stale_critical_seconds=ws_yaml.get("stale_critical_seconds", 30),
            stale_force_exit_seconds=ws_yaml.get("stale_force_exit_seconds", 30),
        )
    
    # Heartbeat
    hb_yaml = yaml_config.get("heartbeat", {})
    if hb_yaml:
        config.heartbeat = HeartbeatConfig(
            interval=hb_yaml.get("interval", 5)
        )
    
    # Logging
    log_yaml = yaml_config.get("logging", {})
    if log_yaml:
        config.logging = LoggingConfig(
            level=log_yaml.get("level", "INFO"),
            log_trades=log_yaml.get("log_trades", True),
            log_ai_decisions=log_yaml.get("log_ai_decisions", False),
            log_price_stream=log_yaml.get("log_price_stream", False),
            log_orderbook_updates=log_yaml.get("log_orderbook_updates", False),
            session_log_dir=log_yaml.get("session_log_dir", "./logs/sessions"),
            daily_log_dir=log_yaml.get("daily_log_dir", "./logs/daily"),
            dashboard_refresh_interval=log_yaml.get("dashboard_refresh_interval", 5),
        )
    
    # Circuit Breaker
    cb_yaml = yaml_config.get("circuit_breaker", {})
    if cb_yaml:
        config.circuit_breaker = CircuitBreakerConfig(
            cooldown_minutes=cb_yaml.get("cooldown_minutes", 30),
            balance_drop_alert_pct=cb_yaml.get("balance_drop_alert_pct", 0.50),
        )
    
    # Matching Engine
    me_yaml = yaml_config.get("matching_engine", {})
    if me_yaml:
        config.matching_engine = MatchingEngineConfig(
            pre_restart_buffer_minutes=me_yaml.get("pre_restart_buffer_minutes", 5),
            restart_day=me_yaml.get("restart_day", "Tuesday"),
            restart_hour_et=me_yaml.get("restart_hour_et", 7),
        )
    
    # Endpoints
    ep_yaml = yaml_config.get("endpoints", {})
    if ep_yaml:
        config.endpoints = EndpointsConfig(
            clob_api=ep_yaml.get("clob_api", "https://clob.polymarket.com"),
            gamma_api=ep_yaml.get("gamma_api", "https://gamma-api.polymarket.com"),
            rtds_ws=ep_yaml.get("rtds_ws", "wss://ws-live-data.polymarket.com"),
            market_ws=ep_yaml.get("market_ws", "wss://ws-subscriptions-clob.polymarket.com/ws/market"),
            user_ws=ep_yaml.get("user_ws", "wss://ws-subscriptions-clob.polymarket.com/ws/user"),
            chain_id=ep_yaml.get("chain_id", 137),
        )
    
    # Secrets — always from environment variables
    config.secrets = SecretsConfig(
        private_key=os.getenv("POLYMARKET_PRIVATE_KEY", os.getenv("POLY_PRIVATE_KEY", "")),
        api_key=os.getenv("POLYMARKET_API_KEY", os.getenv("POLY_API_KEY", "")),
        api_secret=os.getenv("POLYMARKET_API_SECRET", os.getenv("POLY_API_SECRET", "")),
        api_passphrase=os.getenv("POLYMARKET_API_PASSPHRASE", os.getenv("POLY_API_PASSPHRASE", "")),
        wallet_address=os.getenv("POLYMARKET_WALLET_ADDRESS", os.getenv("POLY_ADDRESS", "")),
        funder_address=os.getenv("POLYMARKET_FUNDER_ADDRESS", ""),
        signature_type=int(os.getenv("POLYMARKET_SIGNATURE_TYPE", os.getenv("POLY_SIGNATURE_TYPE", "0"))),
        api_nonce=int(os.getenv("POLYMARKET_API_NONCE", os.getenv("POLY_API_NONCE", "0")))
    )
    
    return config


def validate_config(config: BotConfig) -> List[str]:
    """
    Validate configuration and return list of errors.
    
    Empty list means configuration is valid.
    
    Args:
        config: BotConfig object to validate
    
    Returns:
        List of error messages (empty if valid)
    """
    errors: List[str] = []
    
    # Mode validation
    if config.mode not in ("demo", "live"):
        errors.append(f"Invalid mode: '{config.mode}'. Must be 'demo' or 'live'.")
    
    # Balance validation
    if config.starting_balance <= 0:
        errors.append("starting_balance must be positive.")
    
    # AI validation
    if not config.ai.base_url:
        errors.append("AI base_url is required. Set AI_BASE_URL environment variable.")
    if not config.ai.api_key:
        errors.append("AI api_key is required. Set AI_API_KEY environment variable.")
    
    # Live mode validation
    if config.mode == "live":
        if not config.secrets.private_key:
            errors.append("POLYMARKET_PRIVATE_KEY is required for live mode.")
        if not config.secrets.wallet_address:
            errors.append("POLYMARKET_WALLET_ADDRESS is required for live mode.")
        if not config.secrets.funder_address:
            errors.append("POLYMARKET_FUNDER_ADDRESS is required for live mode.")
        if config.secrets.signature_type not in (0, 1, 2):
            errors.append("POLYMARKET_SIGNATURE_TYPE must be 0, 1, or 2.")
    
    # Trading parameter validation
    if not 0 < config.trading.max_position_pct <= 1.0:
        errors.append("max_position_pct must be between 0 and 1.0")
    if not 0 < config.trading.max_session_loss_pct <= 1.0:
        errors.append("max_session_loss_pct must be between 0 and 1.0")
    if config.trading.force_exit_seconds < 10:
        errors.append("force_exit_seconds must be at least 10")
    if config.trading.force_exit_seconds > 60:
        errors.append("force_exit_seconds should not exceed 60")
    
    # Order type validation
    if config.trading.preferred_order_type not in ("GTC", "GTD", "FOK", "FAK"):
        errors.append(f"Invalid preferred_order_type: '{config.trading.preferred_order_type}'. Must be GTC, GTD, FOK, or FAK.")
    
    # Discovery method validation
    if config.discovery.primary_method not in ("gamma_api", "websocket"):
        errors.append(f"Invalid discovery primary_method: '{config.discovery.primary_method}'. Must be 'gamma_api' or 'websocket'.")
    
    # Logging level validation
    valid_log_levels = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
    if config.logging.level not in valid_log_levels:
        errors.append(f"Invalid logging level: '{config.logging.level}'. Must be one of {valid_log_levels}.")
    
    return errors
