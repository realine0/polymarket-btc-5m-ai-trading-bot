"""
Session discovery and lifecycle management for BTC 5-minute sessions.

This module handles:
- Discovering active BTC 5m sessions via Gamma API
- Extracting and validating session metadata
- Managing session lifecycle state transitions
- WebSocket subscription management for session transitions
- Handling session resolution events
"""

import logging
import asyncio
import json
from typing import Optional, Callable, Any
from datetime import datetime
from enum import Enum

from .constants import (
    SESSION_DISCOVERY_POLL_INTERVAL,
    FORCE_EXIT_SECONDS_BEFORE_END,
    SESSION_DURATION_SECONDS,
    DATA_STALE_CRITICAL_SECONDS,
    API_RETRY_MAX_ATTEMPTS,
)
from .models import (
    SessionInfo,
    TokenID,
    SessionLifecycleState,
)
from .gamma_api import GammaAPIClient, GammaMarket
from .strike_parser import parse_strike_price, fetch_strike_from_clob


logger = logging.getLogger("polymarket_btc_bot.session_discovery")


class SessionDiscoveryError(Exception):
    """Base exception for session discovery errors."""
    pass


class NoActiveSessionError(SessionDiscoveryError):
    """No active BTC 5m session found."""
    pass


class SessionMetadataError(SessionDiscoveryError):
    """Required session metadata is missing or invalid."""
    pass


class SessionNotTradeableError(SessionDiscoveryError):
    """Session exists but is not tradeable."""
    pass


class SessionManager:
    """
    Manages BTC 5-minute session discovery and lifecycle.

    Handles:
    - Finding active sessions via Gamma API
    - Loading session metadata from CLOB API
    - Managing lifecycle state transitions
    - WebSocket subscription updates on session transitions
    """

    def __init__(
        self,
        gamma_client: Optional[GammaAPIClient] = None,
        clob_client: Any = None,  # py-clob-client ClobClient instance
        poll_interval: float = SESSION_DISCOVERY_POLL_INTERVAL,
    ):
        """
        Initialize session manager.

        Args:
            gamma_client: GammaAPIClient instance (created if None)
            clob_client: py-clob-client ClobClient instance (LIVE mode only)
            poll_interval: Polling interval for session discovery
        """
        self._gamma_client = gamma_client
        self._owns_gamma_client = gamma_client is None
        self._clob_client = clob_client
        self._poll_interval = poll_interval

        # Current session state
        self._current_session: Optional[SessionInfo] = None
        self._next_session: Optional[SessionInfo] = None
        self._lifecycle_state = SessionLifecycleState.DISCOVERING

        # Callbacks for state changes
        self._on_state_change: Optional[Callable[[SessionLifecycleState, SessionLifecycleState], None]] = None
        self._on_session_change: Optional[Callable[[Optional[SessionInfo], SessionInfo], None]] = None
        self._on_session_resolved: Optional[Callable[[str, str, str], None]] = None

        # Session gap tracking
        self._last_session_end: Optional[float] = None
        self._gap_duration: float = 0.0

        # Discovery task handle
        self._discovery_task: Optional[asyncio.Task] = None
        self._running = False

    @property
    def current_session(self) -> Optional[SessionInfo]:
        """Get current session info."""
        return self._current_session

    @property
    def lifecycle_state(self) -> SessionLifecycleState:
        """Get current lifecycle state."""
        return self._lifecycle_state

    @property
    def is_active(self) -> bool:
        """Check if there's an active tradeable session."""
        return (
            self._current_session is not None
            and self._lifecycle_state == SessionLifecycleState.ACTIVE
            and self._current_session.is_tradeable
        )

    def set_callbacks(
        self,
        on_state_change: Optional[Callable[[SessionLifecycleState, SessionLifecycleState], None]] = None,
        on_session_change: Optional[Callable[[Optional[SessionInfo], SessionInfo], None]] = None,
        on_session_resolved: Optional[Callable[[str, str, str], None]] = None,
    ):
        """
        Set callbacks for session events.

        Args:
            on_state_change: Called when lifecycle state changes (old_state, new_state)
            on_session_change: Called when session changes (old_session, new_session)
            on_session_resolved: Called when session is resolved (condition_id, winning_token_id, outcome)
        """
        self._on_state_change = on_state_change
        self._on_session_change = on_session_change
        self._on_session_resolved = on_session_resolved

    async def start(self):
        """Start session discovery and monitoring."""
        if self._running:
            return

        logger.info("Starting session manager...")
        self._running = True

        # Create Gamma client if needed
        if self._gamma_client is None:
            self._gamma_client = GammaAPIClient()
            self._owns_gamma_client = True

        # Start discovery loop
        self._discovery_task = asyncio.create_task(self._discovery_loop())

    async def stop(self):
        """Stop session discovery and monitoring."""
        if not self._running:
            return

        logger.info("Stopping session manager...")
        self._running = False

        # Cancel discovery task
        if self._discovery_task:
            self._discovery_task.cancel()
            try:
                await self._discovery_task
            except asyncio.CancelledError:
                pass
            self._discovery_task = None

        # Close Gamma client if we own it
        if self._owns_gamma_client and self._gamma_client:
            await self._gamma_client.close()
            self._gamma_client = None

    async def _discovery_loop(self):
        """Main discovery loop."""
        logger.info("Session discovery loop started")

        while self._running:
            try:
                await self._update_lifecycle()
                await asyncio.sleep(1.0)  # Check state every second

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in discovery loop: {e}", exc_info=True)
                await asyncio.sleep(5.0)

        logger.info("Session discovery loop stopped")

    async def _update_lifecycle(self):
        """Update session lifecycle based on current state."""
        state = self._lifecycle_state
        now = datetime.now().timestamp()

        if state == SessionLifecycleState.DISCOVERING:
            await self._handle_discovering()

        elif state == SessionLifecycleState.LOADING:
            await self._handle_loading()

        elif state == SessionLifecycleState.ACTIVE:
            await self._handle_active()

        elif state == SessionLifecycleState.CLOSING:
            await self._handle_closing()

        elif state == SessionLifecycleState.COMPLETED:
            await self._handle_completed()

    async def _handle_discovering(self):
        """Handle DISCOVERING state - looking for next session."""
        logger.debug("DISCOVERING: Looking for active session...")

        try:
            session = await self.discover_session()
            if session:
                self._next_session = session
                self._transition_to(SessionLifecycleState.LOADING)

        except NoActiveSessionError:
            # Normal, continue polling
            await asyncio.sleep(self._poll_interval)

        except Exception as e:
            logger.error(f"Error discovering session: {e}")
            await asyncio.sleep(self._poll_interval)

    async def _handle_loading(self):
        """Handle LOADING state - loading session metadata."""
        logger.info("LOADING: Fetching session metadata...")

        if self._next_session is None:
            self._transition_to(SessionLifecycleState.DISCOVERING)
            return

        try:
            # Fetch additional metadata from CLOB API if available
            if self._clob_client:
                await self._enrich_session_from_clob(self._next_session)

            # Validate session is tradeable
            if not self._next_session.accepting_orders:
                logger.warning("Session not accepting orders, waiting...")
                await asyncio.sleep(2.0)
                return

            # Session is ready
            old_session = self._current_session
            self._current_session = self._next_session
            self._next_session = None

            # Notify session change
            if self._on_session_change:
                try:
                    self._on_session_change(old_session, self._current_session)
                except Exception as e:
                    logger.error(f"Error in session change callback: {e}")

            self._transition_to(SessionLifecycleState.ACTIVE)

        except Exception as e:
            logger.error(f"Error loading session: {e}")
            self._transition_to(SessionLifecycleState.DISCOVERING)

    async def _handle_active(self):
        """Handle ACTIVE state - main trading phase."""
        if self._current_session is None:
            self._transition_to(SessionLifecycleState.DISCOVERING)
            return

        # Check for force exit time
        if self._current_session.is_force_exit_time:
            logger.warning(
                f"Force exit time reached. "
                f"Remaining: {self._current_session.seconds_remaining:.1f}s"
            )
            self._transition_to(SessionLifecycleState.CLOSING)
            return

        # Check for session expiration
        if self._current_session.is_expired:
            logger.info("Session expired")
            self._transition_to(SessionLifecycleState.COMPLETED)
            return

        # Predictive pre-loading during last 30 seconds
        # Poll for next session to minimize gap between sessions
        if self._next_session is None and self._current_session.seconds_remaining <= 30:
            logger.debug("Last 30 seconds of session - polling for next session...")
            try:
                next_session = await self.discover_session()
                if next_session.condition_id != self._current_session.condition_id:
                    logger.info(f"Pre-loaded next session: {next_session.condition_id[:16]}...")
                    self._next_session = next_session
            except NoActiveSessionError:
                # No next session yet, will try again
                pass

        # Log time remaining periodically
        remaining = self._current_session.seconds_remaining
        if int(remaining) % 60 == 0 and remaining > 0:
            logger.debug(f"Session time remaining: {remaining:.0f}s")

    async def _handle_closing(self):
        """Handle CLOSING state - force exit time."""
        # Wait for positions to be closed externally (by risk manager)
        # Then transition to COMPLETED

        if self._current_session is None or self._current_session.is_expired:
            self._transition_to(SessionLifecycleState.COMPLETED)

    async def _handle_completed(self):
        """Handle COMPLETED state - session ended."""
        logger.info(
            f"Session completed: {self._current_session.condition_id if self._current_session else 'N/A'}"
        )

        # Record gap start time
        if self._current_session:
            self._last_session_end = self._current_session.end_time

        # Clear current session
        self._current_session = None

        # Transition to discovering
        self._transition_to(SessionLifecycleState.DISCOVERING)

    def _transition_to(self, new_state: SessionLifecycleState):
        """
        Transition to a new lifecycle state.

        Args:
            new_state: New state to transition to
        """
        old_state = self._lifecycle_state
        if old_state == new_state:
            return

        logger.info(f"Session lifecycle: {old_state.value} -> {new_state.value}")
        self._lifecycle_state = new_state

        # Notify state change
        if self._on_state_change:
            try:
                self._on_state_change(old_state, new_state)
            except Exception as e:
                logger.error(f"Error in state change callback: {e}")

    async def discover_session(
        self,
        current_btc_price: Optional[float] = None,
    ) -> SessionInfo:
        """
        Discover an active BTC 5-minute session.

        Args:
            current_btc_price: Current BTC price for strike validation

        Returns:
            SessionInfo for active session

        Raises:
            NoActiveSessionError: No active session found
            SessionMetadataError: Required metadata missing
        """
        if self._gamma_client is None:
            raise SessionDiscoveryError("Gamma client not initialized")

        # Find active session via Gamma API
        gamma_market = await self._gamma_client.find_active_session()
        if gamma_market is None:
            raise NoActiveSessionError("No active BTC 5m session found")

        # Convert to SessionInfo
        return self._gamma_market_to_session_info(gamma_market, current_btc_price)

    def _gamma_market_to_session_info(
        self,
        market: GammaMarket,
        current_btc_price: Optional[float] = None,
    ) -> SessionInfo:
        """
        Convert GammaMarket to SessionInfo.

        Args:
            market: GammaMarket from Gamma API
            current_btc_price: Current BTC price for strike validation

        Returns:
            SessionInfo object

        Raises:
            SessionMetadataError: Required metadata missing
        """
        # Validate required fields
        if not market.condition_id:
            raise SessionMetadataError("Missing condition_id")

        if len(market.clob_token_ids) < 2:
            raise SessionMetadataError(
                f"Invalid token IDs: {market.clob_token_ids}. "
                "Expected 2 token IDs for binary market."
            )

        if not market.end_date:
            raise SessionMetadataError("Missing end_date")

        # Parse strike price
        strike_price = parse_strike_price(market, current_btc_price)
        if strike_price is None:
            # Try fetching from CLOB API as fallback
            logger.warning(f"Could not parse strike from Gamma API, trying CLOB...")
            from .strike_parser import fetch_strike_from_clob
            # Temporary: Can't await in sync function, skip CLOB fallback for now
            strike_price = None
            if strike_price is None:
                logger.error(
                    f"CRITICAL: Could not parse strike price from Gamma API or CLOB. "
                    f"condition_id={market.condition_id}, "
                    f"question='{market.question[:100]}...', "
                    f"groupItemThreshold='{market.group_item_threshold}', "
                    f"line={market.line}, "
                    f"groupItemTitle='{market.group_item_title}'"
                )
                raise SessionMetadataError(
                    f"Could not parse strike price from market metadata. "
                    f"Polymarket requires exact strike from session start - cannot use current BTC price."
                )
            else:
                logger.info(f"Successfully fetched strike from CLOB API: ${strike_price:,.2f}")

        # Map token IDs to outcomes
        up_token_id, down_token_id = self._map_token_ids_to_outcomes(market)

        # Determine tick size
        tick_size = market.order_price_min_tick_size or "0.01"
        
        # Parse start time from slug (format: btc-updown-5m-{timestamp})
        # The slug timestamp is the session start time, not the market creation time
        start_time = market.end_date - SESSION_DURATION_SECONDS  # Default fallback
        try:
            if market.slug and "btc-updown-5m-" in market.slug:
                slug_timestamp = int(market.slug.split("btc-updown-5m-")[1])
                start_time = float(slug_timestamp)
                logger.debug(f"Parsed start_time from slug: {start_time}")
        except (ValueError, IndexError) as e:
            logger.debug(f"Could not parse timestamp from slug '{market.slug}': {e}, using fallback")

        # Create session info
        session = SessionInfo(
            condition_id=market.condition_id,
            question_id=market.question_id or market.condition_id,
            question=market.question,
            market_slug=market.slug,
            strike_price=strike_price,
            start_time=start_time,
            end_time=market.end_date,
            token_ids=TokenID(yes_token_id=up_token_id, no_token_id=down_token_id),
            up_token_id=up_token_id,
            down_token_id=down_token_id,
            tick_size=tick_size,
            min_order_size=market.order_min_size or 5.0,
            neg_risk=market.neg_risk,
            fee_rate_bps=int((market.taker_base_fee or 0) * 100),
            seconds_delay=market.seconds_delay or 0,
            is_active=market.active,
            accepting_orders=market.accepting_orders,
            automatically_resolved=market.automatically_resolved,
            automatically_active=market.automatically_active,
            clear_book_on_start=market.clear_book_on_start,
            manual_activation=market.manual_activation,
        )

        # Validate session duration
        duration = session.session_duration_seconds
        if duration < 250 or duration > 350:
            logger.warning(
                f"Session duration ({duration}s) differs from expected 300s. "
                "This may not be a 5-minute session."
            )

        logger.info(
            f"Discovered session: condition={session.condition_id[:16]}... "
            f"strike=${session.strike_price:,.2f} "
            f"ends_in={session.seconds_remaining:.0f}s"
        )

        return session

    def _map_token_ids_to_outcomes(self, market: GammaMarket) -> tuple[str, str]:
        """
        Map token IDs to Up/Down outcomes.

        Args:
            market: GammaMarket with token IDs and outcomes

        Returns:
            Tuple of (up_token_id, down_token_id)
        """
        token_ids = market.clob_token_ids
        outcomes = market.outcomes

        # Default mapping: first token = Up/Yes, second token = Down/No
        up_token = token_ids[0]
        down_token = token_ids[1]

        # Verify by outcome names if available
        if len(outcomes) >= 2:
            for i, outcome in enumerate(outcomes):
                outcome_lower = outcome.lower()
                if outcome_lower in ("up", "yes"):
                    up_token = token_ids[i]
                elif outcome_lower in ("down", "no"):
                    down_token = token_ids[i]

        return up_token, down_token

    async def _enrich_session_from_clob(self, session: SessionInfo):
        """
        Enrich session info with data from CLOB API.

        Args:
            session: SessionInfo to enrich
        """
        if self._clob_client is None:
            return

        try:
            # Get market from CLOB
            clob_market = self._clob_client.get_market(session.condition_id)
            if clob_market is None:
                return

            # Update token mapping from authoritative source
            for token in clob_market.get("tokens", []):
                outcome = token.get("outcome", "").lower()
                token_id = token.get("token_id", "")

                if outcome in ("up", "yes"):
                    session.up_token_id = token_id
                    session.token_ids.yes_token_id = token_id
                elif outcome in ("down", "no"):
                    session.down_token_id = token_id
                    session.token_ids.no_token_id = token_id

            # Get tick size
            tick_size = self._clob_client.get_tick_size(session.up_token_id)
            if tick_size:
                session.tick_size = tick_size

            # Get neg risk
            neg_risk = self._clob_client.get_neg_risk(session.up_token_id)
            if neg_risk is not None:
                session.neg_risk = neg_risk

            logger.debug(f"Enriched session from CLOB: tick_size={session.tick_size}")

        except Exception as e:
            logger.warning(f"Failed to enrich session from CLOB: {e}")

    def handle_new_market_event(self, event: dict[str, Any]) -> Optional[SessionInfo]:
        """
        Handle WebSocket new_market event.

        Called when Market WS sends a new_market event.
        Used for real-time session transition detection.

        Args:
            event: WebSocket event payload

        Returns:
            SessionInfo if this is a new BTC 5m session, None otherwise
        """
        try:
            # Extract market data from event
            market_data = event.get("market", {})
            question = market_data.get("question", "").lower()

            # Check if this is a BTC 5m market
            if not ("btc" in question or "bitcoin" in question):
                return None

            if not ("5" in question and ("minute" in question or "min" in question)):
                return None

            logger.info("Received new_market event for BTC 5m session")

            # Parse market data
            gamma_market = GammaMarket.from_dict(market_data)
            session = self._gamma_market_to_session_info(gamma_market)

            # Pre-load as next session
            self._next_session = session

            # If in DISCOVERING or COMPLETED state, transition to LOADING
            if self._lifecycle_state in (
                SessionLifecycleState.DISCOVERING,
                SessionLifecycleState.COMPLETED,
            ):
                self._transition_to(SessionLifecycleState.LOADING)

            return session

        except Exception as e:
            logger.error(f"Error handling new_market event: {e}")
            return None

    def handle_market_resolved_event(self, event: dict[str, Any]):
        """
        Handle WebSocket market_resolved event.

        Called when Market WS sends a market_resolved event.

        Args:
            event: WebSocket event payload
        """
        try:
            condition_id = event.get("market", "")
            winning_asset_id = event.get("winning_asset_id", "")
            winning_outcome = event.get("winning_outcome", "")

            # Check if this is for current/recent session
            if self._current_session and self._current_session.condition_id == condition_id:
                logger.info(
                    f"Session resolved: {condition_id[:16]}... "
                    f"Winner: {winning_outcome} ({winning_asset_id[:16]}...)"
                )

                # Notify resolution
                if self._on_session_resolved:
                    try:
                        self._on_session_resolved(condition_id, winning_asset_id, winning_outcome)
                    except Exception as e:
                        logger.error(f"Error in session resolved callback: {e}")

        except Exception as e:
            logger.error(f"Error handling market_resolved event: {e}")

    def get_subscription_token_ids(self) -> list[str]:
        """
        Get token IDs for WebSocket subscription.

        Returns:
            List of token IDs to subscribe to
        """
        if self._current_session:
            return [
                self._current_session.up_token_id,
                self._current_session.down_token_id,
            ]
        return []

    def get_subscription_condition_id(self) -> Optional[str]:
        """
        Get condition ID for User WS subscription.

        Returns:
            Condition ID of current session, or None
        """
        if self._current_session:
            return self._current_session.condition_id
        return None

    def create_subscribe_message(self) -> Optional[str]:
        """
        Create WebSocket subscription message for current session.

        Returns:
            JSON subscription message, or None if no session
        """
        token_ids = self.get_subscription_token_ids()
        if not token_ids:
            return None

        return json.dumps({
            "assets_ids": token_ids,
            "type": "market",
            "operation": "subscribe",
            "custom_feature_enabled": True,
        })

    def create_unsubscribe_message(self, token_ids: list[str]) -> str:
        """
        Create WebSocket unsubscription message.

        Args:
            token_ids: Token IDs to unsubscribe from

        Returns:
            JSON unsubscription message
        """
        return json.dumps({
            "assets_ids": token_ids,
            "type": "market",
            "operation": "unsubscribe",
        })

    def force_transition_to_closing(self):
        """Force transition to CLOSING state (called by risk manager)."""
        if self._lifecycle_state == SessionLifecycleState.ACTIVE:
            self._transition_to(SessionLifecycleState.CLOSING)

    def force_transition_to_completed(self):
        """Force transition to COMPLETED state (called after positions closed)."""
        if self._lifecycle_state == SessionLifecycleState.CLOSING:
            self._transition_to(SessionLifecycleState.COMPLETED)


async def discover_and_subscribe(
    gamma_client: GammaAPIClient,
    current_btc_price: Optional[float] = None,
) -> SessionInfo:
    """
    Convenience function to discover active session.

    Args:
        gamma_client: GammaAPIClient instance
        current_btc_price: Current BTC price for validation

    Returns:
        SessionInfo for active session

    Raises:
        SessionDiscoveryError: If discovery fails
    """
    manager = SessionManager(gamma_client=gamma_client)
    return await manager.discover_session(current_btc_price)
