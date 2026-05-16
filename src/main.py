"""
Main entry point for the Polymarket BTC 5M Trading Bot.

This module contains the PolymarketBot class which orchestrates all components
and the CLI interface for running the bot.

Based on PART 10 specification.
"""

import asyncio
import signal
import sys
import logging
import argparse
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

# Enable DEBUG logging for fast_engine to see decision details
logging.getLogger("src.fast_engine").setLevel(logging.DEBUG)

# Internal imports
from .config_loader import load_config, validate_config, BotConfig
from .constants import (
    CHAIN_ID,
    SIGNATURE_TYPE_EOA,
    SIGNATURE_TYPE_POLY_PROXY,
    SIGNATURE_TYPE_GNOSIS_SAFE,
)


logger = logging.getLogger("polymarket_btc_bot")


class PolymarketBot:
    """
    Main bot class that orchestrates all components.
    
    This class manages:
    - Configuration loading and validation
    - Component initialization
    - Main trading loop
    - Session discovery and lifecycle
    - Graceful shutdown
    """
    
    def __init__(self, config_path: str = "config/settings.yaml"):
        """
        Initialize the bot with configuration.
        
        Args:
            config_path: Path to the YAML configuration file
        """
        # Load and validate configuration
        self.config = load_config(config_path)
        errors = validate_config(self.config)
        if errors:
            for e in errors:
                print(f"CONFIG ERROR: {e}")
            sys.exit(1)
        
        # Setup logging
        self._setup_logging()
        self.log = logging.getLogger("polymarket_btc_bot")
        
        # Initialize Polymarket client (LIVE mode only)
        self.clob_client: Optional[object] = None
        if self.config.mode == "live":
            self.clob_client = self._init_clob_client()
        
        # Initialize components (will be set up in run())
        self.session_manager: Optional[object] = None
        self.data_collector: Optional[object] = None
        self.ai_strategist: Optional[object] = None
        self.fast_engine: Optional[object] = None
        self.trade_executor: Optional[object] = None
        self.risk_manager: Optional[object] = None
        self.reporter: Optional[object] = None
        self.dashboard: Optional[object] = None
        
        # Shutdown flag
        self.shutdown_requested = False
        
        # Background tasks list
        self.background_tasks: list = []
        
        # Track processed sessions to prevent re-entry
        self.processed_condition_ids: set = set()
    
    def _setup_logging(self) -> None:
        """Configure logging based on configuration."""
        log_level = getattr(logging, self.config.logging.level, logging.INFO)
        
        # Create logs directory if it doesn't exist
        Path(self.config.logging.session_log_dir).mkdir(parents=True, exist_ok=True)
        Path(self.config.logging.daily_log_dir).mkdir(parents=True, exist_ok=True)
        
        # Configure root logger
        logging.basicConfig(
            level=log_level,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"
        )
        
        # Ensure fast_engine DEBUG logging is always enabled (set at module import)
        # This allows us to see detailed decision-making while keeping other logs at INFO
        fast_engine_logger = logging.getLogger("src.fast_engine")
        if fast_engine_logger.level > logging.DEBUG:
            fast_engine_logger.setLevel(logging.DEBUG)
    
    def _init_clob_client(self) -> object:
        """
        Initialize the Polymarket CLOB client for LIVE mode.
        
        Returns:
            ClobClient instance
        """
        try:
            from py_clob_client.client import ClobClient
        except ImportError:
            self.log.error("py-clob-client not installed. Install with: pip install py-clob-client")
            sys.exit(1)
        
        # Map signature type
        sig_type_map = {
            0: SIGNATURE_TYPE_EOA,
            1: SIGNATURE_TYPE_POLY_PROXY,
            2: SIGNATURE_TYPE_GNOSIS_SAFE,
        }
        sig_type = sig_type_map.get(self.config.secrets.signature_type, 0)
        
        # Initialize client
        try:
            client = ClobClient(
                host=self.config.endpoints.clob_api,
                key=self.config.secrets.private_key,
                chain_id=self.config.endpoints.chain_id,
                signature_type=sig_type,
                funder=self.config.secrets.funder_address if self.config.secrets.funder_address else None
            )
            
            # Set API credentials if available
            if self.config.secrets.api_key and self.config.secrets.api_secret and self.config.secrets.api_passphrase:
                # Use existing credentials
                from py_clob_client.client import ApiCreds
                creds = ApiCreds(
                    api_key=self.config.secrets.api_key,
                    api_secret=self.config.secrets.api_secret,
                    api_passphrase=self.config.secrets.api_passphrase
                )
                client.set_api_creds(creds)
                self.log.info("CLOB client initialized with existing API credentials")
            else:
                # Create new API credentials
                self.log.info("Creating new API credentials...")
                creds = client.create_or_derive_api_creds()
                client.set_api_creds(creds)
                self.log.info("CLOB client initialized — new API credentials created")
                self.log.info("=" * 60)
                self.log.info("IMPORTANT: New API credentials were created for this wallet.")
                self.log.info("Save them to config/.env from your local runtime if you need to reuse them.")
                self.log.info("Credentials are not printed to logs to avoid accidental disclosure.")
                self.log.info("=" * 60)
            
            return client
        
        except Exception as e:
            self.log.error(f"Failed to initialize CLOB client: {e}", exc_info=True)
            sys.exit(1)
    
    async def run(self) -> None:
        """Main bot execution loop."""
        # Calculate actual max position (35% for demo, config value for live)
        actual_max_position = 0.35 if self.config.mode == "demo" else self.config.trading.max_position_pct
        
        self.log.info("=" * 60)
        self.log.info(f"  POLYMARKET BTC 5M BOT — {self.config.mode.upper()} MODE")
        self.log.info(f"  Starting Balance: ${self.config.starting_balance:.2f}")
        self.log.info(f"  AI Model: {self.config.ai.model}")
        self.log.info(f"  Max Position: {actual_max_position*100:.0f}% ({'demo mode' if self.config.mode == 'demo' else 'live mode'})")
        self.log.info(f"  Force Exit: {self.config.trading.force_exit_seconds}s before end")
        self.log.info("=" * 60)
        
        # Import components here to avoid circular imports
        try:
            from .session_discovery import SessionManager, NoActiveSessionError, SessionMetadataError
            from .gamma_api import GammaAPIClient
            from .data_collector import DataCollector
            from .ai_client import AIClient
            from .ai_strategist import AIStrategist, SessionPerformance, create_market_context
            from .fast_engine import FastTradingEngine, get_default_config
            from .demo_execution import DemoExecutionEngine
            from .risk_manager import RiskManager
            from .reporting import Reporter
            from .dashboard import create_dashboard
        except ImportError as e:
            self.log.error(f"Failed to import required modules: {e}")
            self.log.error("Some components may not be implemented yet.")
            return
        
        try:
            # Initialize components
            self.log.info("Initializing components...")
            
            # Gamma API Client
            gamma_client = GammaAPIClient(host=self.config.endpoints.gamma_api)
            
            # Session Manager
            self.session_manager = SessionManager(
                gamma_client=gamma_client,
                clob_client=self.clob_client,
                poll_interval=self.config.discovery.poll_interval,
            )
            
            # Data Collector (WebSocket connections)
            self.data_collector = DataCollector(self.config)
            
            # Set callbacks for session events
            self.data_collector.on_new_market = self._on_new_market_event
            self.data_collector.on_market_resolved = self._on_market_resolved_event
            
            # AI Client
            ai_client = AIClient(
                base_url=self.config.ai.base_url,
                api_key=self.config.ai.api_key,
                model=self.config.ai.model,
                timeout=self.config.ai.timeout_seconds,
            )
            
            # AI Strategist - Layer 2: sets strategy at session start
            self.ai_strategist = AIStrategist(
                ai_client=ai_client,
                performance_history_dir=self.config.logging.daily_log_dir,
                max_history_sessions=10,
            )
            
            # Fast Trading Engine - Layer 1: instant decisions
            self.fast_engine = FastTradingEngine(config=get_default_config())
            
            # Trade Executor (Demo mode for now)
            if self.config.mode == "demo":
                self.trade_executor = DemoExecutionEngine(config=self.config)
            else:
                # TODO: Live mode executor
                self.log.error("LIVE mode execution not yet implemented")
                return
            
            # Risk Manager
            self.risk_manager = RiskManager(
                config=self.config,
                client=self.clob_client,
            )
            
            # Reporter
            self.reporter = Reporter(config=self.config)
            
            # Live Dashboard
            self.dashboard = create_dashboard(enabled=True)
            
            self.log.info("Components initialized successfully")
            
            # Start background tasks (WebSocket connections)
            self.log.info("Starting WebSocket connections...")
            dc_tasks = await self.data_collector.start()
            self.background_tasks.extend(dc_tasks)
            
            # Wait for initial data connectivity
            await self._wait_for_data()
            
            # Main session loop
            self.log.info("Starting main session loop...")
            await self._session_loop()
        
        except KeyboardInterrupt:
            self.log.info("Keyboard interrupt received")
        except Exception as e:
            self.log.critical(f"Unhandled exception: {e}", exc_info=True)
        finally:
            await self._shutdown()
    
    async def _wait_for_data(self) -> None:
        """Wait until we have basic data connectivity."""
        self.log.info("Waiting for data connections...")
        
        timeout = 30  # seconds
        start = datetime.now(timezone.utc)
        
        while True:
            elapsed = (datetime.now(timezone.utc) - start).total_seconds()
            
            if elapsed > timeout:
                self.log.error("Timeout waiting for data connections")
                if not self.data_collector.snapshot.chainlink_price:
                    self.log.critical("No Chainlink price feed — cannot operate")
                    raise RuntimeError("Data connection timeout")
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
    
    async def _session_loop(self) -> None:
        """Main loop: discover sessions, trade, repeat."""
        from .session_discovery import NoActiveSessionError, SessionMetadataError
        
        while not self.shutdown_requested:
            try:
                # Phase 1: Discover active session
                self.log.info("Searching for active BTC 5m session...")
                
                try:
                    # Get current BTC price for strike validation
                    current_btc_price = self.data_collector.snapshot.chainlink_price
                    session = await self.session_manager.discover_session(current_btc_price=current_btc_price)
                
                except NoActiveSessionError:
                    self.log.info("No active session found, calculating next session start time...")
                    
                    # Calculate next session start time
                    # Sessions start every 5 minutes (300 seconds)
                    # Round current time up to next 5-minute interval
                    import time
                    now = time.time()
                    next_session_start = ((int(now) // 300) + 1) * 300
                    wait_seconds = next_session_start - now
                    
                    # Wait until 5 seconds before session starts (give it time to appear on API)
                    # Minimum 1 second wait to prevent tight loops
                    wait_seconds = max(1, wait_seconds - 5)
                    
                    self.log.info(f"Next session starts at {time.strftime('%H:%M:%S', time.localtime(next_session_start))} (in {wait_seconds:.0f}s)")
                    self.log.info(f"Sleeping until {time.strftime('%H:%M:%S', time.localtime(next_session_start - 5))}...")
                    
                    await asyncio.sleep(wait_seconds)
                    continue
                    
                except SessionMetadataError as e:
                    self.log.error(f"Session metadata error: {e}")
                    await asyncio.sleep(2)
                    continue
                
                self.log.info(f"Session found: Strike ${session.strike_price:,.2f}")
                self.log.info(f"  Time remaining: {session.time_remaining:.0f}s")
                self.log.info(f"  Condition ID: {session.condition_id[:16]}...")
                
                # Check if we've already processed this session
                if session.condition_id in self.processed_condition_ids:
                    self.log.info(f"Session {session.condition_id[:16]}... already processed, skipping")
                    
                    # Sessions are back-to-back every 5 minutes (00-05, 05-10, etc.)
                    # Next session starts at this session's end_time
                    # Wait 5 seconds before that to give the API time to list it
                    import time
                    now = time.time()
                    next_session_start = session.end_time  # Next session starts when this one ends
                    wait_seconds = max(1, next_session_start - now - 5)  # Wake up 5s before start
                    self.log.info(f"Next session starts at {time.strftime('%H:%M:%S', time.localtime(next_session_start))} (in {max(0, next_session_start - now):.0f}s)")
                    await asyncio.sleep(wait_seconds)
                    continue
                
                # Mark session as processed
                self.processed_condition_ids.add(session.condition_id)
                self.log.info(f"Tracking new session: {len(self.processed_condition_ids)} sessions processed")
                
                # Phase 2: Subscribe to session data
                await self.data_collector.subscribe_to_session(session)
                
                # Phase 3: Initialize components for this session
                self.trade_executor.reset_for_new_session()
                available_balance = self.trade_executor.available_balance
                
                self.risk_manager.on_session_start(available_balance)
                self.reporter.on_session_start(session, available_balance)
                
                # Phase 4: Run trading session
                self.log.info("Starting trading session...")
                await self._run_session(session)
                
                # Phase 5: Session complete
                await self.data_collector.unsubscribe_from_session(session)
                
                # Get resolution from data collector
                resolution = self.data_collector.snapshot.resolution_winner
                self.reporter.on_session_end(session, resolution)
                
                self.log.info("Session complete, calculating next session start time...")
                
                # Sessions are back-to-back: next session starts at this session's end_time
                # Wait 5 seconds before that to give the API time to list it
                import time
                next_session_start = session.end_time  # Next starts when this ends
                wait_seconds = max(1, next_session_start - time.time() - 5)  # Wake up 5s before
                
                self.log.info(f"Next session starts at {time.strftime('%H:%M:%S', time.localtime(next_session_start))} (in {max(0, next_session_start - time.time()):.0f}s)")
                await asyncio.sleep(wait_seconds)
            
            except Exception as e:
                self.log.error(f"Error in session loop: {e}", exc_info=True)
                await asyncio.sleep(5)
    
    async def _run_session(self, session) -> None:
        """
        Execute trading within a single session using two-layer architecture.
        
        TWO-LAYER ARCHITECTURE:
        - Layer 1 (Fast Engine): Makes instant decisions on every price update (<1ms)
        - Layer 2 (AI Strategist): Sets strategy config ONCE at session start
        
        Main loop (runs ~10x per second for instant decisions):
        1. Update price in fast engine
        2. Evaluate decision (BUY/SELL/HOLD)
        3. Execute trades immediately
        4. No waiting for AI responses
        
        Args:
            session: SessionInfo object for the current session
        """
        from .models import SessionPnL, PriceData, OrderBook
        from .ai_strategist import SessionPerformance, create_market_context
        
        # Initialize session tracking
        session_start_balance = self.trade_executor.available_balance
        session_pnl = SessionPnL(
            session_condition_id=session.condition_id,
            starting_balance=session_start_balance,
            current_balance=session_start_balance,
        )
        
        # Track max drawdown for session performance
        max_balance = session_start_balance
        max_drawdown = 0.0
        
        # =================================================================
        # LAYER 2: Get strategy config from AI Strategist (called ONCE)
        # =================================================================
        self.log.info("Requesting strategy config from AI Strategist...")
        
        try:
            # Build market context for AI
            snapshot = self.data_collector.snapshot
            up_depth = sum(level.size for level in (snapshot.up_asks[:3] if snapshot.up_asks else [])) if hasattr(snapshot, 'up_asks') else 100.0
            down_depth = sum(level.size for level in (snapshot.down_asks[:3] if snapshot.down_asks else [])) if hasattr(snapshot, 'down_asks') else 100.0
            
            market_context = create_market_context(
                current_price=snapshot.chainlink_price or 0.0,
                price_1h_ago=None,  # TODO: track historical prices
                volatility_1h=0.0,  # TODO: calculate from history
                up_book_depth=up_depth,
                down_book_depth=down_depth,
                up_spread=snapshot.up_spread or 0.05,
                down_spread=snapshot.down_spread or 0.05,
            )
            
            # Get recent performance for AI context
            recent_sessions = self.ai_strategist.get_recent_performance(count=5)
            
            # AI Strategist generates session config (SINGLE AI CALL)
            session_config = await self.ai_strategist.get_session_config(
                recent_sessions=recent_sessions,
                market_context=market_context,
                mode=self.config.mode,
            )
            
            self.log.info(
                f"AI Strategist config: aggressiveness={session_config.aggressiveness:.2f}, "
                f"max_position={session_config.max_position_pct:.1%}, "
                f"min_confidence={session_config.min_confidence_score:.2f}"
            )
            
        except Exception as e:
            self.log.error(f"AI Strategist error: {e}, using defaults")
            from .fast_engine import get_default_config
            session_config = get_default_config()
        
        # Configure fast engine with AI's strategy
        self.fast_engine.set_config(session_config)
        self.fast_engine.reset_for_session(session)
        
        # Start live dashboard
        if self.dashboard:
            self.dashboard.mode = self.config.mode
            self.dashboard.score_threshold = session_config.min_confidence_score
            self.dashboard.start()
        
        # =================================================================
        # LAYER 1: Fast Trading Loop (instant decisions, no AI waiting)
        # =================================================================
        self.log.info("Starting fast trading loop...")
        
        last_log_time = 0.0
        log_interval = 5.0  # Log status every 5 seconds
        
        # Main trading loop - runs fast (~100ms cycles for instant response)
        while session.time_remaining > 0 and not self.shutdown_requested:
            loop_start = datetime.now(timezone.utc).timestamp()
            
            # Get current market snapshot
            snapshot = self.data_collector.snapshot
            
            # Update session P&L
            session_pnl.current_balance = self.trade_executor.available_balance
            session_pnl.net_profit = session_pnl.current_balance - session_pnl.starting_balance
            
            # Track max drawdown
            if session_pnl.current_balance > max_balance:
                max_balance = session_pnl.current_balance
            current_drawdown = max_balance - session_pnl.current_balance
            if current_drawdown > max_drawdown:
                max_drawdown = current_drawdown
            
            # Skip if no price data
            if not snapshot.chainlink_price:
                await asyncio.sleep(0.1)
                continue
            
            # Update fast engine with latest price
            self.fast_engine.update_price(
                snapshot.chainlink_price,
                snapshot.chainlink_timestamp or datetime.now(timezone.utc).timestamp()
            )
            
            # Build order books for fast engine
            yes_book = OrderBook(
                token_id=session.up_token_id,
                side="UP",
                bids=snapshot.up_bids if hasattr(snapshot, 'up_bids') else [],
                asks=snapshot.up_asks if hasattr(snapshot, 'up_asks') else [],
                best_bid=snapshot.up_best_bid,
                best_ask=snapshot.up_best_ask,
                midpoint=(
                    (snapshot.up_best_bid + snapshot.up_best_ask) / 2
                    if snapshot.up_best_bid and snapshot.up_best_ask
                    else None
                ),
                last_update=datetime.now(timezone.utc).timestamp(),
            )
            
            no_book = OrderBook(
                token_id=session.down_token_id,
                side="DOWN",
                bids=snapshot.down_bids if hasattr(snapshot, 'down_bids') else [],
                asks=snapshot.down_asks if hasattr(snapshot, 'down_asks') else [],
                best_bid=snapshot.down_best_bid,
                best_ask=snapshot.down_best_ask,
                midpoint=(
                    (snapshot.down_best_bid + snapshot.down_best_ask) / 2
                    if snapshot.down_best_bid and snapshot.down_best_ask
                    else None
                ),
                last_update=datetime.now(timezone.utc).timestamp(),
            )
            
            # =============================================================
            # FAST ENGINE EVALUATION (instant, <1ms, no AI)
            # =============================================================
            fast_decision = self.fast_engine.evaluate(
                session=session,
                yes_book=yes_book,
                no_book=no_book,
                position=self.trade_executor.current_position,
                balance=self.trade_executor.available_balance,
                current_price=snapshot.chainlink_price,
            )
            
            # Update dashboard with current state
            if self.dashboard:
                momentum = self.fast_engine.get_momentum_stats()
                self.dashboard.update(
                    session_id=session.condition_id,
                    strike_price=session.strike_price,
                    time_remaining=session.time_remaining,
                    current_btc_price=snapshot.chainlink_price or 0.0,
                    price_delta=(snapshot.chainlink_price or 0.0) - session.strike_price,
                    price_delta_pct=((snapshot.chainlink_price or session.strike_price) - session.strike_price) / session.strike_price * 100 if session.strike_price > 0 else 0.0,
                    momentum_10s=momentum.get('momentum_10s'),
                    momentum_30s=momentum.get('momentum_30s'),
                    momentum_60s=momentum.get('momentum_60s'),
                    current_score=fast_decision.confidence if fast_decision.direction else None,
                    last_action=fast_decision.action,
                    last_direction=fast_decision.direction,
                    last_reason=fast_decision.reasoning,
                    has_position=self.trade_executor.has_position,
                    position_direction=self.trade_executor.current_position.direction if self.trade_executor.current_position else None,
                    position_entry_price=self.trade_executor.current_position.entry_price if self.trade_executor.current_position else 0.0,
                    position_size=self.trade_executor.current_position.entry_size if self.trade_executor.current_position else 0.0,
                    position_unrealized_pnl=self.trade_executor.current_position.unrealized_pnl if self.trade_executor.current_position else 0.0,
                    position_unrealized_pnl_pct=self.trade_executor.current_position.unrealized_pnl_pct * 100 if self.trade_executor.current_position else 0.0,
                    balance=self.trade_executor.available_balance,
                    session_start_balance=session_start_balance,
                    session_pnl=session_pnl.net_profit,
                    session_pnl_pct=session_pnl.net_profit / session_start_balance * 100 if session_start_balance > 0 else 0.0,
                    total_pnl=self.trade_executor.total_pnl,
                    up_bid=snapshot.up_best_bid,
                    up_ask=snapshot.up_best_ask,
                    up_spread=snapshot.up_spread,
                    down_bid=snapshot.down_best_bid,
                    down_ask=snapshot.down_best_ask,
                    down_spread=snapshot.down_spread,
                )
            
            # Execute decision
            if fast_decision.action == "BUY" and not self.trade_executor.has_position:
                # Convert fast decision to trade decision
                trade_decision = self.fast_engine.to_trade_decision(fast_decision, session)
                
                # Calculate TP/SL prices based on entry estimate
                if fast_decision.direction == "UP" and yes_book.best_ask:
                    entry_estimate = yes_book.best_ask
                    trade_decision.take_profit_price = entry_estimate * (1 + session_config.take_profit_pct)
                    trade_decision.stop_loss_price = entry_estimate * (1 - session_config.stop_loss_pct)
                elif fast_decision.direction == "DOWN" and no_book.best_ask:
                    entry_estimate = no_book.best_ask
                    trade_decision.take_profit_price = entry_estimate * (1 + session_config.take_profit_pct)
                    trade_decision.stop_loss_price = entry_estimate * (1 - session_config.stop_loss_pct)
                
                # Execute buy
                position = await self.trade_executor.execute_buy(
                    decision=trade_decision,
                    session=session,
                    snapshot=snapshot,
                )
                
                if position:
                    self.fast_engine.on_trade_executed(fast_decision)
                    self.log.info(
                        f"[FAST] Position opened: {position.direction} "
                        f"{position.entry_size:.0f} shares @ ${position.entry_price:.4f} "
                        f"| TP=${trade_decision.take_profit_price:.4f} SL=${trade_decision.stop_loss_price:.4f}"
                    )
            
            elif fast_decision.action == "SELL" and self.trade_executor.has_position:
                # Execute sell
                closed = await self.trade_executor.execute_sell(
                    reason=fast_decision.exit_reason or "fast_engine_sell",
                    session=session,
                    snapshot=snapshot,
                )
                
                if closed:
                    # Notify fast engine of trade result
                    self.fast_engine.on_trade_closed(closed.net_pnl)
                    
                    # Update session P&L tracking
                    session_pnl.trades_count += 1
                    if closed.net_pnl > 0:
                        session_pnl.winning_trades += 1
                        session_pnl.gross_profit += closed.net_pnl
                    else:
                        session_pnl.losing_trades += 1
                        session_pnl.gross_loss += abs(closed.net_pnl)
                    session_pnl.total_fees_paid += closed.entry_fee + closed.exit_fee
                    
                    # Report trade
                    balance_before = session_start_balance + session_pnl.net_profit - closed.net_pnl
                    self.reporter.on_trade_closed(closed, self.trade_executor.available_balance, balance_before)
                    
                    self.log.info(
                        f"[FAST] Position closed: {fast_decision.exit_reason or 'sell'} "
                        f"| P&L: ${closed.net_pnl:+.2f}"
                    )
            
            # Periodic status logging
            if loop_start - last_log_time > log_interval:
                last_log_time = loop_start
                momentum = self.fast_engine.get_momentum_stats()
                momentum_30s = momentum.get('momentum_30s')
                momentum_str = f"{momentum_30s:.1f}/s" if momentum_30s is not None else "N/A"
                self.log.debug(
                    f"[FAST] Time:{session.time_remaining:.0f}s | "
                    f"BTC:${snapshot.chainlink_price:,.0f} | "
                    f"Momentum30s:{momentum_str} | "
                    f"P&L:${session_pnl.net_profit:+.2f}"
                )
            
            # Check hourly report
            self.reporter.check_hourly_report()
            
            # Fast loop cycle (100ms for responsive decisions)
            await asyncio.sleep(0.1)
        
        # Force close any remaining position at session end
        if self.trade_executor.has_position:
            self.log.warning("Session ended with open position — force closing")
            closed = await self.trade_executor.execute_sell(
                reason="session_end",
                session=session,
                snapshot=snapshot,
            )
            if closed:
                self.fast_engine.on_trade_closed(closed.net_pnl)
                session_pnl.trades_count += 1
                if closed.net_pnl > 0:
                    session_pnl.winning_trades += 1
                else:
                    session_pnl.losing_trades += 1
        
        # =================================================================
        # SESSION END: Review with AI Strategist (called ONCE)
        # =================================================================
        self.log.info("Session ended, recording performance...")
        
        # Determine market direction (how session resolved)
        resolution = self.data_collector.snapshot.resolution_winner or "UNKNOWN"
        
        # Build session performance record
        session_performance = SessionPerformance(
            session_id=session.condition_id,
            session_time=datetime.now(timezone.utc),
            strike_price=session.strike_price,
            starting_balance=session_start_balance,
            ending_balance=self.trade_executor.available_balance,
            net_pnl=session_pnl.net_profit,
            trades_count=session_pnl.trades_count,
            winning_trades=session_pnl.winning_trades,
            losing_trades=session_pnl.losing_trades,
            win_rate=(session_pnl.winning_trades / session_pnl.trades_count * 100) if session_pnl.trades_count > 0 else 0.0,
            avg_trade_pnl=(session_pnl.net_profit / session_pnl.trades_count) if session_pnl.trades_count > 0 else 0.0,
            max_drawdown=max_drawdown,
            market_direction=resolution,
            btc_volatility=0.0,  # TODO: calculate
            config_used=session_config.to_dict(),
        )
        
        # AI reviews session (async, non-blocking)
        try:
            review = await self.ai_strategist.review_session(
                session=session,
                performance=session_performance,
                config_used=session_config,
            )
            if review.get("session_grade"):
                self.log.info(
                    f"AI Session Review: Grade {review.get('session_grade')} - "
                    f"{review.get('performance_summary', 'N/A')}"
                )
        except Exception as e:
            self.log.error(f"Failed to review session: {e}")
        
        self.log.info(
            f"Session complete: {session_pnl.trades_count} trades, "
            f"P&L: ${session_pnl.net_profit:+.2f}, "
            f"Win rate: {session_performance.win_rate:.0f}%"
        )
        
        # Stop dashboard at session end
        if self.dashboard:
            self.dashboard.stop()
    
    def _calculate_win_rate(self) -> float:
        """Calculate overall win rate from closed positions."""
        closed = self.trade_executor.closed_positions
        if not closed:
            return 0.0
        wins = sum(1 for p in closed if p.net_pnl > 0)
        return (wins / len(closed)) * 100
    
    def _build_snapshot_summary(self, snapshot) -> dict:
        """
        Build a compact snapshot dict for logging.
        
        Args:
            snapshot: Market data snapshot
        
        Returns:
            Dictionary with key snapshot data
        """
        return {
            "chainlink_price": getattr(snapshot, "chainlink_price", None),
            "binance_price": getattr(snapshot, "binance_price", None),
            "strike_price": getattr(snapshot, "strike_price", None),
            "price_delta": getattr(snapshot, "price_delta_from_strike", None),
            "momentum_10s": getattr(snapshot, "price_momentum_10s", None),
            "up_midpoint": getattr(snapshot, "up_token_midpoint", None),
            "down_midpoint": getattr(snapshot, "down_token_midpoint", None),
            "up_spread": getattr(snapshot, "up_spread", None),
            "down_spread": getattr(snapshot, "down_spread", None),
        }
    
    async def _shutdown(self) -> None:
        """Graceful shutdown procedure."""
        self.log.info("Initiating shutdown...")
        
        # Step 1: Close any open positions
        if self.trade_executor:
            current_position = getattr(self.trade_executor, 'current_position', None)
            if current_position and current_position.is_open:
                self.log.warning("Open position detected during shutdown — force closing")
                try:
                    # TODO: Implement force exit
                    # For demo mode, just close the position
                    if hasattr(self.trade_executor, 'force_close_position'):
                        await self.trade_executor.force_close_position()
                except Exception as e:
                    self.log.error(f"Failed to close position during shutdown: {e}")
        
        # Step 2: Cancel all open orders (LIVE mode)
        if self.config.mode == "live" and self.clob_client:
            try:
                self.log.info("Cancelling all open orders...")
                self.clob_client.cancel_all()
                self.log.info("All open orders cancelled")
            except Exception as e:
                self.log.error(f"Failed to cancel orders during shutdown: {e}")
        
        # Step 3: Stop risk manager background tasks
        if self.risk_manager:
            try:
                if hasattr(self.risk_manager, 'stop_background_tasks'):
                    await self.risk_manager.stop_background_tasks()
            except Exception as e:
                self.log.error(f"Error stopping risk manager: {e}")
        
        # Step 4: Stop data collector
        if self.data_collector:
            await self.data_collector.stop()
        
        # Step 4.5: Stop dashboard
        if self.dashboard:
            try:
                self.dashboard.stop()
            except Exception as e:
                self.log.error(f"Error stopping dashboard: {e}")
        
        # Step 5: Cancel all background tasks
        if self.background_tasks:
            self.log.info(f"Cancelling {len(self.background_tasks)} background tasks...")
            for task in self.background_tasks:
                task.cancel()
            
            # Wait for cancellation
            await asyncio.gather(*self.background_tasks, return_exceptions=True)
            self.log.info("Background tasks cancelled")
        
        # Step 6: Final report
        if self.reporter:
            try:
                self.reporter.on_shutdown()
            except Exception as e:
                self.log.error(f"Error generating shutdown report: {e}")
        
        self.log.info("Shutdown complete")

    async def _on_new_market_event(self, market_data: dict) -> None:
        """Callback when new market is detected via WebSocket."""
        self.log.debug(f"New market event received: {market_data.get('id')}")
        # Could trigger session discovery refresh here
        # For now, session manager polls are sufficient

    async def _on_market_resolved_event(self, resolution_data: dict) -> None:
        """Callback when market is resolved via WebSocket."""
        market_id = resolution_data.get('market')
        winner = resolution_data.get('winning_outcome')
        self.log.info(f"Market resolved via WebSocket: {market_id[:16]}... → {winner}")


def main() -> None:
    """CLI entry point for the bot."""
    parser = argparse.ArgumentParser(
        description="Polymarket BTC 5-Minute Session Trading Bot",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Run with default config
  python -m src.main
  
  # Run with custom config
  python -m src.main --config config/custom.yaml
  
  # Override mode to demo
  python -m src.main --mode demo
  
  # Override starting balance
  python -m src.main --balance 500
  
  # Run in live mode with custom balance
  python -m src.main --mode live --balance 1000
        """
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
    try:
        bot = PolymarketBot(config_path=args.config)
    except Exception as e:
        print(f"Failed to initialize bot: {e}")
        sys.exit(1)
    
    # Apply CLI overrides
    if args.mode:
        bot.config.mode = args.mode
        print(f"Mode overridden to: {args.mode}")
    
    if args.balance:
        bot.config.starting_balance = args.balance
        print(f"Starting balance overridden to: ${args.balance:.2f}")
    
    # Re-validate after overrides
    from .config_loader import validate_config
    errors = validate_config(bot.config)
    if errors:
        print("\nConfiguration errors after overrides:")
        for e in errors:
            print(f"  ERROR: {e}")
        sys.exit(1)
    
    # Setup signal handlers for graceful shutdown
    def signal_handler(sig, frame):
        bot.shutdown_requested = True
        print("\n\nShutdown signal received. Closing positions and exiting...")
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    # Run the bot
    try:
        asyncio.run(bot.run())
    except KeyboardInterrupt:
        print("\nBot stopped by user")
    except Exception as e:
        print(f"\nBot crashed: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
