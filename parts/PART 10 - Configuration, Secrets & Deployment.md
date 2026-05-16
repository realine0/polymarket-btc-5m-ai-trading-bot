# PART 10: Configuration, Secrets & Deployment

This part covers everything needed to configure, secure, and run the bot — from configuration file structure and environment variables to the main entry point, startup sequence, graceful shutdown, and command-line interface. This is the final part that ties all previous parts together into a runnable application.

---

## 10.1 Configuration File Structure

```yaml
CONFIG_FILE: config/settings.yaml

# 
# POLYMARKET BTC 5M SESSION TRADING BOT — CONFIGURATION
# 
# --- Operating Mode ---
# "demo" = paper trading with real market data, no real orders
# "live" = real orders with real money
mode: "demo"

# --- Balance ---
# Starting balance for demo mode (USDC)
# In live mode, actual wallet balance is used
starting_balance: 100.00

# --- Trading Parameters ---
trading:
  # Maximum percentage of available balance per single trade
  # AI can suggest lower but NEVER higher
  max_position_pct: 0.10          # 10%
  
  # Maximum session loss as percentage of session starting balance
  # Trading halts for remainder of session if exceeded
  max_session_loss_pct: 0.05      # 5%
  
  # Maximum hourly loss as percentage of starting balance
  # Circuit breaker trips if exceeded
  max_hourly_loss_pct: 0.15       # 15%
  
  # Seconds before session end to force-exit all positions
  # Non-negotiable safety rule
  force_exit_seconds: 20
  
  # Minimum seconds remaining to allow new BUY orders
  min_time_for_new_trade: 30
  
  # Default order type for entries and exits
  # "FOK" = Fill-Or-Kill (safest, all or nothing)
  # "FAK" = Fill-And-Kill (partial fills OK)
  preferred_order_type: "FOK"
  
  # Maximum slippage tolerance in dollars
  # Limit price = best_ask + slippage (BUY) or best_bid - slippage (SELL)
  slippage_tolerance: 0.02        # 2 cents
  
  # Consecutive losses before cooldown (no trading)
  consecutive_loss_cooldown: 5
  
  # Consecutive losses before size reduction (50%)
  consecutive_loss_size_reduce: 3
  
  # Minimum net profit percentage target (after fees)
  # Trades with lower expected profit are rejected
  min_net_profit_pct: 0.01        # 1%
  
  # Maximum spread to allow entry
  max_entry_spread: 0.10          # 10 cents
  
  # Maximum order size as fraction of available ask/bid liquidity
  max_liquidity_fraction: 0.50    # 50% of available depth

# --- AI Configuration ---
ai:
  # Model identifier
  model: "gpt-4.1-nano-2025-04-14"
  
  # Base URL for OpenAI-compatible API
  # NOT openai.com — user provides custom endpoint
  # Set via environment variable: AI_BASE_URL
  base_url: "${AI_BASE_URL}"
  
  # API key for AI endpoint
  # Set via environment variable: AI_API_KEY
  api_key: "${AI_API_KEY}"
  
  # Maximum seconds to wait for AI response
  timeout_seconds: 5
  
  # AI call interval when no position is open (seconds)
  call_interval_idle: 3
  
  # AI call interval when position is open (seconds)
  call_interval_active: 2
  
  # Temperature for AI responses (lower = more consistent)
  temperature: 0.3
  
  # Maximum tokens in AI response
  max_tokens: 1024
  
  # Number of consecutive AI failures before entering fallback mode
  max_consecutive_failures: 3

# --- Session Discovery ---
discovery:
  # Primary discovery method: "gamma_api" or "websocket"
  primary_method: "gamma_api"
  
  # Gamma API polling interval (seconds) when searching for sessions
  poll_interval: 10
  
  # Known series slug for BTC 5m sessions (if known)
  # Leave empty to auto-discover
  series_slug: ""
  
  # Search keywords for finding BTC 5m sessions
  search_keywords:
    - "Bitcoin"
    - "BTC"
    - "5-minute"
    - "5 minute"
  
  # Pre-load next session during last N seconds of current session
  preload_window_seconds: 30

# --- WebSocket Configuration ---
websocket:
  # Reconnection settings
  reconnect_initial_delay: 1       # seconds
  reconnect_max_delay: 30          # seconds
  reconnect_max_attempts: 20
  
  # Heartbeat intervals
  rtds_heartbeat_interval: 5       # seconds
  clob_heartbeat_interval: 10      # seconds
  
  # Data staleness thresholds
  stale_warning_seconds: 10
  stale_critical_seconds: 30
  
  # Close positions if data stale for this long
  stale_force_exit_seconds: 30

# --- REST API Heartbeat (LIVE mode only) ---
heartbeat:
  interval: 5                      # seconds
  # If heartbeat lapses for 10s+ (with 5s buffer), exchange cancels all orders

# --- Logging ---
logging:
  # Log level: DEBUG, INFO, WARNING, ERROR, CRITICAL
  level: "INFO"
  
  # Log individual trades to console
  log_trades: true
  
  # Log AI decisions to console (verbose)
  log_ai_decisions: false
  
  # Log raw price stream to console (very verbose)
  log_price_stream: false
  
  # Log order book updates to console (very verbose)
  log_orderbook_updates: false
  
  # Directory for session log files
  session_log_dir: "./logs/sessions"
  
  # Directory for daily summary files
  daily_log_dir: "./logs/daily"
  
  # Console dashboard refresh interval (seconds)
  dashboard_refresh_interval: 5

# --- Circuit Breaker ---
circuit_breaker:
  # Auto-reset cooldown period (minutes)
  cooldown_minutes: 30
  
  # Trip on unexpected balance drop greater than this percentage
  balance_drop_alert_pct: 0.50     # 50%

# --- Matching Engine ---
matching_engine:
  # Avoid trading N minutes before scheduled restart
  pre_restart_buffer_minutes: 5
  
  # Scheduled restart: Tuesday 7:00 AM ET
  restart_day: "Tuesday"
  restart_hour_et: 7

# --- Polymarket Endpoints ---
endpoints:
  clob_api: "https://clob.polymarket.com"
  gamma_api: "https://gamma-api.polymarket.com"
  rtds_ws: "wss://ws-live-data.polymarket.com"
  market_ws: "wss://ws-subscriptions-clob.polymarket.com/ws/market"
  user_ws: "wss://ws-subscriptions-clob.polymarket.com/ws/user"
  chain_id: 137
```

---

## 10.2 Environment Variables and Secrets

```
ENV_FILE: config/.env

# # SECRETS — NEVER COMMIT THIS FILE TO VERSION CONTROL
# 
# --- Polymarket Wallet ---
# Private key of the trading wallet (with 0x prefix)
# Required for ALL modes (even demo needs it for API credential creation)
# Wait — in DEMO mode, we don't create real API credentials
# So private key is only required for LIVE mode
POLYMARKET_PRIVATE_KEY=0xYOUR_PRIVATE_KEY_HERE

# --- Polymarket API Credentials ---
# Created via L1 authentication (create_or_derive_api_creds)
# If empty, bot will attempt to create them on first LIVE mode run
POLYMARKET_API_KEY=
POLYMARKET_API_SECRET=
POLYMARKET_API_PASSPHRASE=

# --- Polymarket Wallet Addresses ---
# Your wallet address on Polygon
POLYMARKET_WALLET_ADDRESS=0xYOUR_WALLET_ADDRESS

# Funder address (same as wallet for EOA, proxy for POLY_PROXY)
POLYMARKET_FUNDER_ADDRESS=0xYOUR_FUNDER_ADDRESS

# Signature type: 0 = EOA, 1 = POLY_PROXY, 2 = POLY_GNOSIS_SAFE
POLYMARKET_SIGNATURE_TYPE=0

# --- AI Configuration ---
# Base URL for OpenAI-compatible API endpoint
AI_BASE_URL=https://your-custom-ai-endpoint.com
AI_API_KEY=your_ai_api_key_here

# --- Optional ---
# API credential nonce (for recovery)
POLYMARKET_API_NONCE=0
```

### 10.2.1 Secrets Security Rules

```
SECRETS_RULE_001: Never Expose Private Key
  - Private key is NEVER logged, printed, or included in reports
  - Private key is NEVER sent to the AI model
  - Private key is read once at startup and held in memory only
  - config/.env must be in .gitignore

SECRETS_RULE_002: API Credentials Storage
  - After first creation, store api_key, api_secret, api_passphrase in .env
  - On subsequent runs, load from .env (avoid re-creating)
  - Re-creating invalidates previous credentials
  - Store the nonce used during creation for recovery

SECRETS_RULE_003: AI API Key Security
  - AI API key is sent only to the configured base_url
  - Never log the full AI API key (mask all but last 4 characters)
  - AI API key has no access to trading functions — separate concern

SECRETS_RULE_004: File Permissions
  - config/.env should have permissions 600 (owner read/write only)
  - chmod 600 config/.env
```

---

## 10.3 Configuration Loader

```python
CONFIG_LOADER:

import os
import yaml
from pathlib import Path
from dataclasses import dataclass, field
from typing import List, Optional
from dotenv import load_dotenv


@dataclass
class TradingConfig:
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
    primary_method: str = "gamma_api"
    poll_interval: int = 10
    series_slug: str = ""
    search_keywords: List[str] = field(default_factory=lambda: ["Bitcoin", "BTC", "5-minute"])
    preload_window_seconds: int = 30


@dataclass
class WebSocketConfig:
    reconnect_initial_delay: int = 1
    reconnect_max_delay: int = 30
    reconnect_max_attempts: int = 20
    rtds_heartbeat_interval: int = 5
    clob_heartbeat_interval: int = 10
    stale_warning_seconds: int = 10
    stale_critical_seconds: int = 30
    stale_force_exit_seconds: int = 30


@dataclass
class LoggingConfig:
    level: str = "INFO"
    log_trades: bool = True
    log_ai_decisions: bool = False
    log_price_stream: bool = False
    log_orderbook_updates: bool = False
    session_log_dir: str = "./logs/sessions"
    daily_log_dir: str = "./logs/daily"
    dashboard_refresh_interval: int = 5


@dataclass
class EndpointsConfig:
    clob_api: str = "https://clob.polymarket.com"
    gamma_api: str = "https://gamma-api.polymarket.com"
    rtds_ws: str = "wss://ws-live-data.polymarket.com"
    market_ws: str = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
    user_ws: str = "wss://ws-subscriptions-clob.polymarket.com/ws/user"
    chain_id: int = 137


@dataclass
class SecretsConfig:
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
    mode: str = "demo"
    starting_balance: float = 100.00
    trading: TradingConfig = field(default_factory=TradingConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    discovery: DiscoveryConfig = field(default_factory=DiscoveryConfig)
    websocket: WebSocketConfig = field(default_factory=WebSocketConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    endpoints: EndpointsConfig = field(default_factory=EndpointsConfig)
    secrets: SecretsConfig = field(default_factory=SecretsConfig)


def load_config(
    config_path: str = "config/settings.yaml",
    env_path: str = "config/.env"
) -> BotConfig:
    """
    Load configuration from YAML file and environment variables.
    Environment variables override YAML values for secrets.
    """
    
    # Load .env file
    load_dotenv(env_path)
    
    # Load YAML
    config_file = Path(config_path)
    if config_file.exists():
        with open(config_file) as f:
            yaml_config = yaml.safe_load(f) or {}
    else:
        yaml_config = {}
    
    # Build config object
    config = BotConfig()
    
    # Top-level
    config.mode = yaml_config.get("mode", "demo")
    config.starting_balance = yaml_config.get("starting_balance", 100.00)
    
    # Trading
    trading_yaml = yaml_config.get("trading", {})
    config.trading = TradingConfig(**{
        k: trading_yaml.get(k, getattr(TradingConfig, k, None))
        for k in TradingConfig.__dataclass_fields__
        if k in trading_yaml
    }) if trading_yaml else TradingConfig()
    
    # AI
    ai_yaml = yaml_config.get("ai", {})
    config.ai = AIConfig(
        model=ai_yaml.get("model", "gpt-4.1-nano-2025-04-14"),
        base_url=os.getenv("AI_BASE_URL", ai_yaml.get("base_url", "")),
        api_key=os.getenv("AI_API_KEY", ai_yaml.get("api_key", "")),
        timeout_seconds=ai_yaml.get("timeout_seconds", 5),
        call_interval_idle=ai_yaml.get("call_interval_idle", 3),
        call_interval_active=ai_yaml.get("call_interval_active", 2),
        temperature=ai_yaml.get("temperature", 0.3),
        max_tokens=ai_yaml.get("max_tokens", 1024),
        max_consecutive_failures=ai_yaml.get("max_consecutive_failures", 3)
    )
    
    # Discovery
    disc_yaml = yaml_config.get("discovery", {})
    config.discovery = DiscoveryConfig(
        primary_method=disc_yaml.get("primary_method", "gamma_api"),
        poll_interval=disc_yaml.get("poll_interval", 10),
        series_slug=disc_yaml.get("series_slug", ""),
        search_keywords=disc_yaml.get("search_keywords", ["Bitcoin", "BTC", "5-minute"]),
        preload_window_seconds=disc_yaml.get("preload_window_seconds", 30)
    )
    
    # WebSocket, Logging, Endpoints — same pattern
    ws_yaml = yaml_config.get("websocket", {})
    config.websocket = WebSocketConfig(**{
        k: ws_yaml[k] for k in WebSocketConfig.__dataclass_fields__ if k in ws_yaml
    }) if ws_yaml else WebSocketConfig()
    
    log_yaml = yaml_config.get("logging", {})
    config.logging = LoggingConfig(**{
        k: log_yaml[k] for k in LoggingConfig.__dataclass_fields__ if k in log_yaml
    }) if log_yaml else LoggingConfig()
    
    ep_yaml = yaml_config.get("endpoints", {})
    config.endpoints = EndpointsConfig(**{
        k: ep_yaml[k] for k in EndpointsConfig.__dataclass_fields__ if k in ep_yaml
    }) if ep_yaml else EndpointsConfig()
    
    # Secrets — always from environment variables
    config.secrets = SecretsConfig(
        private_key=os.getenv("POLYMARKET_PRIVATE_KEY", ""),
        api_key=os.getenv("POLYMARKET_API_KEY", ""),
        api_secret=os.getenv("POLYMARKET_API_SECRET", ""),
        api_passphrase=os.getenv("POLYMARKET_API_PASSPHRASE", ""),
        wallet_address=os.getenv("POLYMARKET_WALLET_ADDRESS", ""),
        funder_address=os.getenv("POLYMARKET_FUNDER_ADDRESS", ""),
        signature_type=int(os.getenv("POLYMARKET_SIGNATURE_TYPE", "0")),
        api_nonce=int(os.getenv("POLYMARKET_API_NONCE", "0"))
    )
    
    return config


def validate_config(config: BotConfig) -> List[str]:
    """
    Validate configuration and return list of errors.
    Empty list = valid.
    """
    errors = []
    
    # Mode validation
    if config.mode not in ("demo", "live"):
        errors.append(f"Invalid mode: '{config.mode}'. Must be 'demo' or 'live'.")
    
    # Balance validation
    if config.starting_balance <= 0:
        errors.append("starting_balance must be positive.")
    
    # AI validation
    if not config.ai.base_url:
        errors.append("AI base_url is required. Set AI_BASE_URL env var.")
    if not config.ai.api_key:
        errors.append("AI api_key is required. Set AI_API_KEY env var.")
    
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
    
    return errors
```

---

## 10.4 Main Entry Point

```python
MAIN_ENTRY_POINT: src/main.py

import asyncio
import signal
import sys
import logging
from datetime import datetime

# Internal imports
from config_loader import load_config, validate_config
from session_manager import SessionManager
from data_collector import DataCollector
from ai_engine import AIEngine
from trade_executor import TradeExecutor
from risk_manager import RiskManager
from reporter import Reporter


class PolymarketBot:
    """
    Main bot class that orchestrates all components.
    """
    
    def __init__(self, config_path: str = "config/settings.yaml"):
        # Load configuration
        self.config = load_config(config_path)
        errors = validate_config(self.config)
        if errors:
            for e in errors:
                print(f"CONFIG ERROR: {e}")
            sys.exit(1)
        
        # Setup logging
        logging.basicConfig(
            level=getattr(logging, self.config.logging.level),
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"
        )
        self.log = logging.getLogger("bot")
        
        # Initialize Polymarket client (LIVE mode only)
        self.clob_client = None
        if self.config.mode == "live":
            self.clob_client = self._init_clob_client()
        
        # Initialize components
        self.session_manager = SessionManager(self.config)
        self.data_collector = DataCollector(self.config)
        self.ai_engine = AIEngine(self.config)
        self.trade_executor = TradeExecutor(
            mode=self.config.mode,
            client=self.clob_client,
            config=self.config
        )
        self.risk_manager = RiskManager(self.config, self.clob_client)
        self.reporter = Reporter(self.config)
        
        # Shutdown flag
        self.shutdown_requested = False
    
    def _init_clob_client(self):
        """Initialize the Polymarket CLOB client for LIVE mode."""
        from py_clob_client.client import ClobClient
        
        client = ClobClient(
            host=self.config.endpoints.clob_api,
            key=self.config.secrets.private_key,
            chain_id=self.config.endpoints.chain_id,
            signature_type=self.config.secrets.signature_type,
            funder=self.config.secrets.funder_address
        )
        
        # Set API credentials if available
        if self.config.secrets.api_key:
            client.set_api_creds(client.create_or_derive_api_creds(
                # Use existing credentials
            ))
            self.log.info("CLOB client initialized with existing API credentials")
        else:
            # Create new API credentials
            creds = client.create_or_derive_api_creds()
            client.set_api_creds(creds)
            self.log.info("CLOB client initialized — new API credentials created")
                self.log.info("IMPORTANT: New API credentials were created for this wallet.")
                self.log.info("Save them to config/.env from your local runtime if you need to reuse them.")
                self.log.info("Credentials are not printed to logs to avoid accidental disclosure.")
        
        return client
    
    async def run(self):
        """Main bot execution loop."""
        self.log.info("=" * 60)
        self.log.info(f"  POLYMARKET BTC 5M BOT — {self.config.mode.upper()} MODE")
        self.log.info(f"  Starting Balance: ${self.config.starting_balance:.2f}")
        self.log.info(f"  AI Model: {self.config.ai.model}")
        self.log.info(f"  Max Position: {self.config.trading.max_position_pct*100:.0f}%")
        self.log.info(f"  Force Exit: {self.config.trading.force_exit_seconds}s before end")
        self.log.info("=" * 60)
        
        # Start background tasks
        background_tasks = []
        
        try:
            # Start data collector (WebSocket connections)
            dc_tasks = await self.data_collector.start()
            background_tasks.extend(dc_tasks)
            
            # Start risk manager background tasks
            rm_tasks = await self.risk_manager.start_background_tasks()
            background_tasks.extend(rm_tasks)
            
            # Wait for initial data
            await self._wait_for_data()
            
            # Main session loop
            await self._session_loop()
        
        except KeyboardInterrupt:
            self.log.info("Keyboard interrupt received")
        except Exception as e:
            self.log.critical(f"Unhandled exception: {e}", exc_info=True)
        finally:
            await self._shutdown(background_tasks)
    
    async def _wait_for_data(self):
        """Wait until we have basic data connectivity."""
        self.log.info("Waiting for data connections...")
        
        timeout = 30  # seconds
        start = datetime.utcnow()
        
        while True:
            elapsed = (datetime.utcnow() - start).total_seconds()
            
            if elapsed > timeout:
                self.log.error("Timeout waiting for data connections")
                if not self.data_collector.snapshot.chainlink_price:
                    self.log.critical("No Chainlink price feed — cannot operate")
                    sys.exit(1)
                break
            
            snapshot = self.data_collector.snapshot
            
            has_price = snapshot.chainlink_price is not None
            has_binance = snapshot.binance_price is not None
            
            if has_price:
                self.log.info(f"Chainlink connected: BTC = ${snapshot.chainlink_price:,.2f}")
                if has_binance:
                    self.log.info(f"Binance connected: BTC = ${snapshot.binance_price:,.2f}")
                break
            
            await asyncio.sleep(1)
        
        self.log.info("Data connections established")
    
    async def _session_loop(self):
        """Main loop: discover sessions, trade, repeat."""
        
        while not self.shutdown_requested:
            try:
                # Phase 1: Discover active session
                self.log.info("Searching for active BTC 5m session...")
                session = await self.session_manager.find_active_session(
                    self.data_collector.snapshot
                )
                
                if session is None:
                    self.log.info("No active session found, waiting...")
                    await asyncio.sleep(self.config.discovery.poll_interval)
                    continue
                
                self.log.info(f"Session found: Strike ${session.strike_price:,.2f}")
                self.log.info(f"  Time remaining: {session.time_remaining:.0f}s")
                self.log.info(f"  Condition ID: {session.condition_id[:16]}...")
                
                # Phase 2: Subscribe to session data
                await self.data_collector.subscribe_to_session(session)
                
                # Phase 3: Initialize components for this session
                self.trade_executor.reset_for_new_session()
                self.risk_manager.on_session_start(self.trade_executor.available_balance)
                self.reporter.on_session_start(session, self.trade_executor.available_balance)
                
                # Phase 4: Run trading session
                await self._run_session(session)
                
                # Phase 5: Session complete
                await self.data_collector.unsubscribe_from_session(session)
                resolution = self.data_collector.snapshot.resolution_winner
                self.reporter.on_session_end(session, resolution)
                
                self.log.info("Session complete, searching for next...")
            
            except Exception as e:
                self.log.error(f"Error in session loop: {e}", exc_info=True)
                await asyncio.sleep(5)
    
    async def _run_session(self, session):
        """Execute trading within a single session."""
        
        # Start session timer monitor
        timer_task = asyncio.create_task(
            self.risk_manager.session_timer_monitor(
                session, self.trade_executor, self.data_collector.snapshot
            )
        )
        
        # Dashboard refresh task
        dashboard_task = asyncio.create_task(
            self._dashboard_loop(session)
        )
        
        try:
            while session.time_remaining > 0 and not self.shutdown_requested:
                
                # Check if we're past force exit time
                if session.is_force_exit_time:
                    break
                
                # Check if trading is allowed
                can_trade, reason = self.risk_manager.can_trade()
                
                # Get current snapshot
                snapshot = self.data_collector.snapshot
                snapshot.strike_price = session.strike_price
                snapshot.session_end_time = session.end_time
                snapshot.time_remaining_seconds = session.time_remaining
                snapshot.tick_size = session.tick_size
                
                # Determine AI call interval
                if self.trade_executor.current_position:
                    interval = self.config.ai.call_interval_active
                else:
                    interval = self.config.ai.call_interval_idle
                
                # Call AI for decision
                decision = await self.ai_engine.get_decision(
                    snapshot=snapshot,
                    position=self.trade_executor.current_position,
                    session=session,
                    reporter_stats=self.reporter.get_ai_context_stats(),
                    available_balance=self.trade_executor.available_balance
                )
                
                # Log AI decision
                self.reporter.on_ai_decision(decision, self._build_snapshot_summary(snapshot))
                
                # Validate decision through risk manager
                approved, val_reason, final_decision = self.risk_manager.validate_decision(
                    decision, session, snapshot,
                    self.trade_executor.current_position,
                    self.trade_executor.available_balance
                )
                
                # Execute if approved
                if approved and final_decision.action != "HOLD":
                    result = await self.trade_executor.execute_decision(
                        final_decision, session, snapshot
                    )
                    
                    if result and isinstance(result, ClosedPosition):
                        self.risk_manager.on_trade_closed(result)
                        self.reporter.on_trade_closed(
                            result, self.trade_executor.available_balance
                        )
                
                # Position monitoring (if position is open)
                if self.trade_executor.current_position:
                    exit_result = await self._check_position_exits(session, snapshot)
                    if exit_result:
                        self.risk_manager.on_trade_closed(exit_result)
                        self.reporter.on_trade_closed(
                            exit_result, self.trade_executor.available_balance
                        )
                
                # Hourly report check
                self.reporter.check_hourly_report()
                
                # Wait for next cycle
                await asyncio.sleep(interval)
        
        finally:
            timer_task.cancel()
            dashboard_task.cancel()
            
            try:
                await timer_task
            except asyncio.CancelledError:
                pass
            try:
                await dashboard_task
            except asyncio.CancelledError:
                pass
    
    async def _check_position_exits(self, session, snapshot):
        """Check if current position should be exited."""
        position = self.trade_executor.current_position
        if position is None:
            return None
        
        # Update current price
        if position.direction == "UP":
            current_bid = snapshot.up_best_bid
        else:
            current_bid = snapshot.down_best_bid
        
        if current_bid is None:
            return None
        
        position.update_current_price(current_bid)
        
        # Check exit conditions
        reason = None
        
        if snapshot.is_data_critical_stale:
            reason = "stale_data_exit"
        elif position.stop_loss_price and current_bid <= position.stop_loss_price:
            reason = "stop_loss"
        elif position.take_profit_price and current_bid >= position.take_profit_price:
            reason = "take_profit"
        elif position.max_hold_until and datetime.utcnow() >= position.max_hold_until:
            reason = "max_hold"
        
        if reason:
            self.log.info(f"Position exit triggered: {reason}")
            return await self.trade_executor._execute_sell(
                position, reason, session, snapshot
            )
        
        return None
    
    async def _dashboard_loop(self, session):
        """Periodically refresh the console dashboard."""
        while True:
            try:
                risk_status = {
                    "can_trade": self.risk_manager.can_trade()[0],
                    "reason": self.risk_manager.can_trade()[1]
                }
                self.reporter.print_dashboard(
                    session,
                    self.data_collector.snapshot,
                    self.trade_executor.current_position,
                    risk_status
                )
                await asyncio.sleep(self.config.logging.dashboard_refresh_interval)
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(5)
    
    def _build_snapshot_summary(self, snapshot):
        """Build a compact snapshot dict for logging."""
        return {
            "chainlink_price": snapshot.chainlink_price,
            "binance_price": snapshot.binance_price,
            "strike_price": snapshot.strike_price,
            "price_delta": snapshot.price_delta_from_strike,
            "momentum_10s": snapshot.price_momentum_10s,
            "up_midpoint": snapshot.up_token_midpoint,
            "down_midpoint": snapshot.down_token_midpoint,
            "up_spread": snapshot.up_spread,
            "down_spread": snapshot.down_spread
        }
    
    async def _shutdown(self, background_tasks):
        """Graceful shutdown procedure."""
        self.log.info("Initiating shutdown...")
        
        # Step 1: Close any open positions
        if self.trade_executor.current_position:
            self.log.warning("Open position detected during shutdown — force closing")
            # Use current session if available
            if self.session_manager.current_session:
                await self.trade_executor.force_exit_position(
                    self.session_manager.current_session,
                    self.data_collector.snapshot
                )
        
        # Step 2: Cancel all open orders (LIVE mode)
        if self.config.mode == "live" and self.clob_client:
            try:
                self.clob_client.cancel_all()
                self.log.info("All open orders cancelled")
            except Exception as e:
                self.log.error(f"Failed to cancel orders during shutdown: {e}")
        
        # Step 3: Stop risk manager
        await self.risk_manager.stop_background_tasks()
        
        # Step 4: Stop data collector
        await self.data_collector.stop()
        
        # Step 5: Cancel all background tasks
        for task in background_tasks:
            task.cancel()
        
        await asyncio.gather(*background_tasks, return_exceptions=True)
        
        # Step 6: Final report
        self.reporter.on_shutdown()
        
        self.log.info("Shutdown complete")


# === CLI Entry Point ===

def main():
    import argparse
    
    parser = argparse.ArgumentParser(
        description="Polymarket BTC 5-Minute Session Trading Bot"
    )
    parser.add_argument(
        "--config", "-c",
        default="config/settings.yaml",
        help="Path to configuration file (default: config/settings.yaml)"
    )
    parser.add_argument(
        "--mode", "-m",
        choices=["demo", "live"],
        default=None,
        help="Override operating mode (default: from config file)"
    )
    parser.add_argument(
        "--balance", "-b",
        type=float,
        default=None,
        help="Override starting balance for demo mode"
    )
    
    args = parser.parse_args()
    
    # Create bot
    bot = PolymarketBot(config_path=args.config)
    
    # Apply CLI overrides
    if args.mode:
        bot.config.mode = args.mode
    if args.balance:
        bot.config.starting_balance = args.balance
    
    # Re-validate after overrides
    errors = validate_config(bot.config)
    if errors:
        for e in errors:
            print(f"CONFIG ERROR: {e}")
        sys.exit(1)
    
    # Setup signal handlers for graceful shutdown
    def signal_handler(sig, frame):
        bot.shutdown_requested = True
        print("\nShutdown signal received. Closing positions and exiting...")
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    # Run
    asyncio.run(bot.run())


if __name__ == "__main__":
    main()
```

---

## 10.5 Dependencies

```
REQUIREMENTS: requirements.txt

# Polymarket SDK
py-clob-client>=0.5.0

# WebSocket
websockets>=12.0

# HTTP
httpx>=0.25.0
requests>=2.31.0

# Configuration
pyyaml>=6.0
python-dotenv>=1.0.0

# Async utilities
asyncio-extras>=1.3.2

# Data handling
orjson>=3.9.0

# Typing and dataclasses (stdlib, Python 3.11+)
# No external dependency needed

# Logging (stdlib)
# No external dependency needed
```

---

## 10.6 Project Files Summary

```
PROJECT_FILES:

polymarket-btc-bot/
│
├── config/
│   ├── settings.yaml              # Bot configuration (PART 10.1)
│   ├── .env                       # Secrets — NEVER commit (PART 10.2)
│   └── .env.example               # Template for .env (safe to commit)
│
├── src/
│   ├── main.py                    # Entry point + PolymarketBot class (PART 10.4)
│   ├── constants.py               # All rules, limits, constants (PART 2)
│   ├── models.py                  # Data models:
│   │                              #   SessionInfo (PART 3)
│   │                              #   MarketDataSnapshot, OrderLevel (PART 4)
│   │                              #   TradeDecision (PART 5)
│   │                              #   Position, ClosedPosition (PART 6)
│   │                              #   BotConfig and sub-configs (PART 10)
│   │
│   ├── config_loader.py           # Configuration loading + validation (PART 10.3)
│   │
│   ├── session_manager.py         # Session discovery + lifecycle (PART 3)
│   │                              #   - Gamma API discovery
│   │                              #   - CLOB market data fetching
│   │                              #   - Strike price parsing
│   │                              #   - Session state machine
│   │                              #   - new_market event handling
│   │
│   ├── data_collector.py          # WebSocket connections + snapshot (PART 4)
│   │                              #   - RTDS price stream (WS-1)
│   │                              #   - Market channel (WS-2)
│   │                              #   - User channel (WS-3, LIVE only)
│   │                              #   - MarketDataSnapshot management
│   │                              #   - Reconnection logic
│   │                              #   - REST fallback
│   │
│   ├── ai_engine.py               # AI strategy engine (PART 5)
│   │                              #   - System prompt (static)
│   │                              #   - User prompt builder (dynamic)
│   │                              #   - API client
│   │                              #   - Response parsing + validation
│   │                              #   - Fallback logic
│   │
│   ├── trade_executor.py          # Trade execution (PART 6)
│   │                              #   - DEMO mode simulation
│   │                              #   - LIVE mode SDK integration
│   │                              #   - Position monitoring
│   │                              #   - Force exit procedure
│   │                              #   - Order cancellation
│   │
│   ├── risk_manager.py            # Risk management (PART 7)
│   │                              #   - Session timer monitor
│   │                              #   - Heartbeat manager
│   │                              #   - Loss limit monitor
│   │                              #   - Connection health monitor
│   │                              #   - Position validator
│   │                              #   - Circuit breaker
│   │                              #   - Matching engine monitor
│   │
│   ├── reporter.py                # Reporting + display (PART 9)
│   │                              #   - Trade record storage (JSONL)
│   │                              #   - Cumulative statistics
│   │                              #   - Console display (dashboard, summaries)
│   │                              #   - Daily summary file
│   │
│   └── utils.py                   # Utility functions
│                                  #   - align_to_tick()
│                                  #   - estimate_fee()
│                                  #   - parse_iso_datetime()
│                                  #   - format_pnl()
│                                  #   - format_duration()
│
├── logs/
│   ├── sessions/
│   │   └── {YYYY-MM-DD}/
│   │       ├── {condition_id}_trades.jsonl
│   │       ├── {condition_id}_ai.jsonl
│   │       └── daily_summary.json
│   └── bot.log                    # Main application log
│
├── tests/
│   ├── test_session_manager.py
│   ├── test_ai_engine.py
│   ├── test_trade_executor.py
│   ├── test_risk_manager.py
│   ├── test_reporter.py
│   ├── test_strike_parser.py
│   └── test_config_loader.py
│
├── requirements.txt               # Python dependencies (PART 10.5)
├── .gitignore                     # Must include config/.env, logs/
└── README.md                      # Project overview + setup guide
```

---

## 10.7 .gitignore

```
GITIGNORE: .gitignore

# Secrets
config/.env
*.pem
*.key

# Logs
logs/

# Python
__pycache__/
*.pyc
*.pyo
*.egg-info/
dist/
build/
.eggs/
venv/
.venv/
env/

# IDE
.vscode/
.idea/
*.swp
*.swo

# OS
.DS_Store
Thumbs.db
```

---

## 10.8 Quick Start Guide

```
QUICKSTART:

Step 1 — Clone and install:
  git clone <repository>
  cd polymarket-btc-bot
  python -m venv venv
  source venv/bin/activate          # Linux/Mac
  venv\Scripts\activate             # Windows
  pip install -r requirements.txt

Step 2 — Configure secrets:
  cp config/.env.example config/.env
  # Edit config/.env:
  #   Set AI_BASE_URL and AI_API_KEY (required for both modes)
  #   For LIVE mode: set POLYMARKET_PRIVATE_KEY and wallet addresses

Step 3 — Configure bot:
  # Edit config/settings.yaml
  # Default settings work well for initial demo testing
  # Key settings to review:
  #   mode: "demo"               (start with demo!)
  #   starting_balance: 100.00   (virtual balance for demo)
  #   trading.max_position_pct: 0.10

Step 4 — Run in DEMO mode:
  python src/main.py
  # Or with CLI overrides:
  python src/main.py --mode demo --balance 100

Step 5 — Monitor performance:
  # Watch the live dashboard in terminal
  # After 1 hour, check logs/sessions/{date}/daily_summary.json
  # Review AI decisions in *_ai.jsonl files
  # Review trades in *_trades.jsonl files

Step 6 — Tune and iterate:
  # If AI is too aggressive: increase min_net_profit_pct, decrease max_position_pct
  # If AI is too passive: decrease ai.call_interval, increase max_position_pct
  # If too many losses: increase consecutive_loss_cooldown, max_entry_spread
  # If fees eat profits: focus on tokens with wider price moves

Step 7 — Go LIVE (when ready):
  # After successful demo testing:
  #   Set POLYMARKET_PRIVATE_KEY in .env
  #   Set wallet addresses in .env
  #   Change mode to "live" in settings.yaml
  #   Start with SMALL balance
  python src/main.py --mode live
```

---

## 10.9 Implementation Checklist

```
IMPLEMENTATION_CHECKLIST_PART_10:

□ Configuration
  □ settings.yaml with all sections
  □ .env file for secrets
  □ .env.example template (safe to commit)
  □ BotConfig dataclass hierarchy
  □ load_config() function (YAML + env vars)
  □ validate_config() function
  □ CLI argument parsing (--mode, --balance, --config)

□ Main Entry Point
  □ PolymarketBot class
  □ Component initialization
  □ CLOB client initialization (LIVE mode)
  □ Data connection wait loop
  □ Session discovery → trading → next session loop
  □ Per-session trading loop with AI + execution + monitoring
  □ Dashboard refresh loop
  □ Signal handlers (SIGINT, SIGTERM)
  □ Graceful shutdown procedure
    □ Close open positions
    □ Cancel all orders
    □ Stop background tasks
    □ Final report

□ Dependencies
  □ requirements.txt with all packages
  □ Python 3.11+ requirement documented

□ Project Structure
  □ All directories created
  □ All source files mapped to plan parts
  □ .gitignore configured
  □ README.md with quickstart

□ Security
  □ Private key never logged or exposed
  □ .env file permissions (600)
  □ .env excluded from version control
  □ AI API key masked in logs
```

---

## 10.10 COMPLETE PROJECT PLAN SUMMARY

```
PLAN SUMMARY:

Total Parts: 10 (Parts 1-7, 9-10 delivered; Part 8 skipped as
covered within PART 6 DEMO execution and PART 9 reporting)

PART 1:  Project Overview & Architecture
         - Purpose, strategy, architecture diagram, tech stack,
           concurrency model, directory structure, data flow

PART 2:  Rules & Constants Reference
         - Auth rules (5), Order rules (13), Heartbeat rules (3),
           Fee rules (6), Rate limit rules (6), Safety rules (7),
           Connection rules (3), Error rules (4), Timing constants (8),
           Endpoint constants (4), Default configs (4)

PART 3:  Session Discovery & Market Data Pipeline
         - Gamma API discovery, CLOB data fetching, strike price parsing,
           session metadata extraction, session lifecycle state machine,
           session transition logic, WebSocket session detection

PART 4:  Real-Time Data Collection (WebSockets)
         - 3 WebSocket connections (RTDS, Market, User),
           7 Market WS event types, 2 User WS event types,
           MarketDataSnapshot unified state, reconnection logic,
           REST fallback, concurrency handling

PART 5:  AI Strategy Engine
         - System prompt design, user prompt template with all fields,
           AI API client, response parsing, 10-rule validation,
           8-rule risk override layer, call timing, fallback logic

PART 6:  Trade Execution Engine
         - Position model, pre-trade checks, order parameter calculation,
           DEMO mode simulation, LIVE mode SDK integration,
           position monitoring loop, force exit procedure,
           order cancellation

PART 7:  Risk Manager & Safety Systems
         - Session timer monitor, heartbeat manager, loss limit monitor,
           connection health monitor, position validator (13 checks),
           circuit breaker (7 trip conditions), matching engine handler,
           unified RiskManager class

PART 9:  Reporting & Performance Tracking
         - Trade log format (JSONL), daily summary file,
           cumulative statistics tracker (20+ metrics),
           console display (live dashboard, session summary,
           hourly report, shutdown report), Reporter class

PART 10: Configuration, Secrets & Deployment
         - YAML configuration file, environment variables,
           secrets security, configuration loader, main entry point,
           CLI interface, graceful shutdown, dependencies,
           project structure, quickstart guide

Total implementation items across all checklists: ~180+
```
