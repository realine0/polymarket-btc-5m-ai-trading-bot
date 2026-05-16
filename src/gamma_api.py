"""
Gamma API client for Polymarket session discovery.

This module handles communication with the Gamma API to find BTC 5-minute
session markets and extract their metadata.
"""

import logging
import asyncio
from typing import Optional, Any
from datetime import datetime, timedelta
import dataclasses

import httpx

from .constants import (
    GAMMA_API_HOST,
    SESSION_DISCOVERY_POLL_INTERVAL,
    API_RETRY_INITIAL_DELAY,
    API_RETRY_MAX_DELAY,
    API_RETRY_MAX_ATTEMPTS,
)


logger = logging.getLogger("polymarket_btc_bot.gamma_api")


@dataclasses.dataclass
class GammaMarket:
    """Market data from Gamma API."""
    condition_id: str
    question_id: str
    question: str
    slug: str
    clob_token_ids: list[str]
    outcomes: list[str]
    start_date: Optional[float]
    end_date: float
    order_price_min_tick_size: Optional[str]
    order_min_size: Optional[float]
    maker_base_fee: Optional[float]
    taker_base_fee: Optional[float]
    seconds_delay: Optional[int]
    accepting_orders: bool
    active: bool
    closed: bool
    enable_order_book: bool
    neg_risk: bool
    automatically_resolved: bool
    automatically_active: bool
    clear_book_on_start: bool
    manual_activation: bool
    outcome_prices: Optional[list[str]]
    best_bid: Optional[float]
    best_ask: Optional[float]
    spread: Optional[float]
    last_trade_price: Optional[float]
    # Fields for strike price parsing
    group_item_threshold: Optional[str]
    line: Optional[float]
    group_item_title: Optional[str]
    description: Optional[str]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GammaMarket":
        """Create GammaMarket from API response dict."""
        return cls(
            condition_id=data.get("conditionId", ""),
            question_id=data.get("questionID", ""),
            question=data.get("question", ""),
            slug=data.get("slug", ""),
            clob_token_ids=_parse_clob_token_ids(data.get("clobTokenIds")),
            outcomes=_parse_outcomes(data.get("outcomes")),
            start_date=_parse_iso_timestamp(data.get("startDate") or data.get("startDateIso")),
            end_date=_parse_iso_timestamp(data.get("endDate") or data.get("endDateIso")),
            order_price_min_tick_size=data.get("orderPriceMinTickSize"),
            order_min_size=data.get("orderMinSize"),
            maker_base_fee=data.get("makerBaseFee"),
            taker_base_fee=data.get("takerBaseFee"),
            seconds_delay=data.get("secondsDelay"),
            accepting_orders=data.get("acceptingOrders", False),
            active=data.get("active", False),
            closed=data.get("closed", False),
            enable_order_book=data.get("enableOrderBook", False),
            neg_risk=data.get("negRisk", False),
            automatically_resolved=data.get("automaticallyResolved", False),
            automatically_active=data.get("automaticallyActive", False),
            clear_book_on_start=data.get("clearBookOnStart", False),
            manual_activation=data.get("manualActivation", False),
            outcome_prices=_parse_json_list(data.get("outcomePrices")),
            best_bid=data.get("bestBid"),
            best_ask=data.get("bestAsk"),
            spread=data.get("spread"),
            last_trade_price=data.get("lastTradePrice"),
            group_item_threshold=data.get("groupItemThreshold"),
            line=data.get("line"),
            group_item_title=data.get("groupItemTitle"),
            description=data.get("description"),
        )


def _parse_clob_token_ids(value: Any) -> list[str]:
    """Parse clobTokenIds field (JSON string or list)."""
    import json
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return parsed
        except (json.JSONDecodeError, TypeError):
            pass
    return []


def _parse_outcomes(value: Any) -> list[str]:
    """Parse outcomes field (JSON string or list)."""
    import json
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return parsed
        except (json.JSONDecodeError, TypeError):
            pass
    return []


def _parse_json_list(value: Any) -> Optional[list[str]]:
    """Parse JSON list string."""
    import json
    if value is None:
        return None
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return parsed
        except (json.JSONDecodeError, TypeError):
            pass
    return None


def _parse_iso_timestamp(value: Any) -> Optional[float]:
    """Parse ISO timestamp to Unix timestamp."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt.timestamp()
        except (ValueError, AttributeError):
            pass
    return None


class GammaAPIClient:
    """
    Client for Polymarket Gamma API.

    Handles session discovery and market metadata extraction.
    """

    def __init__(
        self,
        host: str = GAMMA_API_HOST,
        timeout: float = 10.0,
        max_retries: int = API_RETRY_MAX_ATTEMPTS,
    ):
        """
        Initialize Gamma API client.

        Args:
            host: Gamma API base URL
            timeout: Request timeout in seconds
            max_retries: Maximum retry attempts for failed requests
        """
        self.host = host.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self._client: Optional[httpx.AsyncClient] = None

    async def __aenter__(self):
        """Async context manager entry."""
        self._client = httpx.AsyncClient(
            base_url=self.host,
            timeout=self.timeout,
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit."""
        if self._client:
            await self._client.aclose()

    def _ensure_client(self) -> httpx.AsyncClient:
        """Ensure HTTP client exists."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.host,
                timeout=self.timeout,
            )
        return self._client

    async def _request_with_retry(
        self,
        method: str,
        path: str,
        params: Optional[dict] = None,
    ) -> dict[str, Any]:
        """
        Make HTTP request with exponential backoff retry.

        Args:
            method: HTTP method
            path: API path
            params: Query parameters

        Returns:
            Response JSON as dict

        Raises:
            httpx.HTTPError: If all retries exhausted
        """
        client = self._ensure_client()
        url = f"{self.host}{path}"

        for attempt in range(self.max_retries):
            try:
                response = await client.request(method, url, params=params)
                response.raise_for_status()
                return response.json()

            except httpx.HTTPStatusError as e:
                # Check for retryable status codes
                if e.response.status_code in {429, 500, 502, 503, 504}:
                    if attempt < self.max_retries - 1:
                        delay = min(
                            API_RETRY_INITIAL_DELAY * (2 ** attempt),
                            API_RETRY_MAX_DELAY
                        )
                        logger.warning(
                            f"Gamma API request failed (status {e.response.status_code}), "
                            f"retrying in {delay}s (attempt {attempt + 1}/{self.max_retries})"
                        )
                        await asyncio.sleep(delay)
                        continue

                # Non-retryable or final attempt
                raise

            except httpx.RequestError as e:
                if attempt < self.max_retries - 1:
                    delay = min(
                        API_RETRY_INITIAL_DELAY * (2 ** attempt),
                        API_RETRY_MAX_DELAY
                    )
                    logger.warning(
                        f"Gamma API request error: {e}, "
                        f"retrying in {delay}s (attempt {attempt + 1}/{self.max_retries})"
                    )
                    await asyncio.sleep(delay)
                    continue

                raise

        raise httpx.HTTPError("Max retries exceeded")

    async def search_events(
        self,
        query: str,
        events_status: str = "active",
        limit_per_type: int = 10,
    ) -> dict[str, Any]:
        """
        Search for events by keyword.

        Args:
            query: Search query (e.g., "Bitcoin 5-minute")
            events_status: Filter by event status (active, closed, etc.)
            limit_per_type: Maximum results per type

        Returns:
            Search results dict
        """
        params = {
            "q": query,
            "events_status": events_status,
            "limit_per_type": limit_per_type,
        }
        return await self._request_with_retry("GET", "/public-search", params)

    async def list_events(
        self,
        tag: Optional[str] = None,
        active: bool = True,
        closed: bool = False,
        limit: int = 50,
    ) -> dict[str, Any]:
        """
        List events with optional filters.

        Args:
            tag: Tag filter (e.g., "crypto")
            active: Filter active events
            closed: Filter closed events
            limit: Maximum results

        Returns:
            Events list dict
        """
        params = {}
        if tag:
            params["tag"] = tag
        if active is not None:
            params["active"] = str(active).lower()
        if closed is not None:
            params["closed"] = str(closed).lower()
        if limit:
            params["limit"] = limit

        return await self._request_with_retry("GET", "/events", params)

    async def get_event_by_id(self, event_id: str) -> dict[str, Any]:
        """
        Get event details by ID.

        Args:
            event_id: Event ID

        Returns:
            Event details dict
        """
        return await self._request_with_retry("GET", f"/events/{event_id}")

    async def get_event_by_slug(self, slug: str) -> dict[str, Any]:
        """
        Get event details by slug.

        Args:
            slug: Event slug

        Returns:
            Event details dict
        """
        params = {"slug": slug}
        result = await self._request_with_retry("GET", "/events", params)
        # Result is a list, return first element if exists
        if isinstance(result, list) and len(result) > 0:
            return result[0]
        return result

    async def find_btc_5m_series(self) -> Optional[dict[str, Any]]:
        """
        Find the BTC 5-minute series.

        Searches for Bitcoin 5-minute events using multiple approaches.

        Returns:
            Event dict if found, None otherwise
        """
        logger.info("Searching for BTC 5-minute series...")

        # Approach A: Search by keyword
        try:
            result = await self.search_events("Bitcoin 5-minute")
            events = result.get("events", [])
            for event in events:
                if self._is_btc_5m_event(event):
                    logger.info(f"Found BTC 5m series via search: {event.get('slug')}")
                    return event
        except Exception as e:
            logger.warning(f"Search approach failed: {e}")

        # Approach B: List crypto events
        try:
            result = await self.list_events(tag="crypto", active=True)
            events = result.get("data", result.get("events", [])) if isinstance(result, dict) else result
            for event in events:
                if self._is_btc_5m_event(event):
                    logger.info(f"Found BTC 5m series via crypto tag: {event.get('slug')}")
                    return event
        except Exception as e:
            logger.warning(f"Crypto list approach failed: {e}")

        # Approach C: Try common slugs
        common_slugs = [
            "btc-5-minute-up-down",
            "bitcoin-5-minute-up-down",
            "btc-5min",
        ]
        for slug in common_slugs:
            try:
                event = await self.get_event_by_slug(slug)
                if event and self._is_btc_5m_event(event):
                    logger.info(f"Found BTC 5m series via slug: {slug}")
                    return event
            except Exception:
                continue

        logger.error("Could not find BTC 5-minute series")
        return None

    def _is_btc_5m_event(self, event: dict[str, Any]) -> bool:
        """
        Check if an event is the BTC 5-minute series.

        Args:
            event: Event dict from Gamma API

        Returns:
            True if this is the BTC 5m event
        """
        title = event.get("title", "").lower()
        description = event.get("description", "").lower()
        slug = event.get("slug", "").lower()

        # Must contain Bitcoin/BTC and 5/5min/5-minute
        has_btc = (
            "bitcoin" in title or "btc" in title or
            "bitcoin" in description or "btc" in description or
            "bitcoin" in slug or "btc" in slug
        )
        has_5min = (
            "5 minute" in title or "5-minute" in title or "5min" in title or
            "5 minute" in description or "5-minute" in description or "5min" in description or
            "5 minute" in slug or "5-minute" in slug or "5min" in slug
        )

        return has_btc and has_5min

    async def find_active_session_by_timestamp(self) -> Optional[GammaMarket]:
        """
        Find active BTC 5m session using timestamp-based slug strategy.
        
        Strategy:
        1. Round current time to 300-second blocks
        2. Create slug: btc-updown-5m-{rounded_timestamp}
        3. Query Gamma API with this slug
        4. Check ±1 blocks if current block has no session
        5. Return active session with strike_price set from current Chainlink price
        
        Returns:
            GammaMarket if active session found, None otherwise
        """
        import time
        now = int(time.time())
        
        # Round to 300-second blocks
        block_start = (now // 300) * 300
        block_end = block_start + 300
        
        # Try current block, then previous, then next
        for offset in [0, -300, 300]:
            test_timestamp = block_start + offset
            slug = f"btc-updown-5m-{test_timestamp}"
            
            logger.debug(f"Trying slug: {slug}")
            
            try:
                result = await self.get_event_by_slug(slug)
                
                if not result or isinstance(result, dict) and not result.get("id"):
                    logger.debug(f"No event found for slug: {slug}")
                    continue
                
                # Get event details
                event_id = result.get("id")
                if event_id:
                    event = await self.get_event_by_id(event_id)
                else:
                    event = result
                
                # Check markets in this event
                markets = event.get("markets", [])
                import time as time_module
                current_time = time_module.time()
                
                for market_data in markets:
                    market = GammaMarket.from_dict(market_data)
                    
                    logger.debug(f"Checking market: {market.condition_id[:16]}...")
                    logger.debug(f"  active={market.active}, closed={market.closed}, accepting_orders={market.accepting_orders}")
                    logger.debug(f"  end_date={market.end_date} ({datetime.fromtimestamp(market.end_date).isoformat() if market.end_date else 'None'})")
                    logger.debug(f"  current_time={current_time} ({datetime.fromtimestamp(current_time).isoformat()})")
                    
                    # Check if active and accepting orders
                    if not market.active or market.closed or not market.accepting_orders:
                        logger.debug(f"  Skipped: active/closed/accepting_orders check")
                        continue

                    # Check if session hasn't already ended
                    # Note: API returns incorrect startDate (market creation time),
                    # so we only validate endDate which is correctly set to session end
                    if market.end_date < current_time:
                        logger.debug(f"  Skipped: expired session")
                        continue
                    
                    logger.info(f"Found active session: {slug}")
                    logger.info(f"  Condition ID: {market.condition_id}")
                    logger.info(f"  End time: {datetime.fromtimestamp(market.end_date).isoformat()}")
                    
                    # Strike price will be set from Chainlink price when session starts
                    return market
                
                logger.debug(f"Event found but no active accepting orders: {slug}")
                
            except Exception as e:
                logger.debug(f"Error fetching slug {slug}: {e}")
                continue
        
        logger.info("No active BTC 5m session found in current/adjacent blocks")
        return None

    async def find_active_session(self, event: Optional[dict] = None, use_timestamp_strategy: bool = True) -> Optional[GammaMarket]:
        """
        Find the currently active BTC 5m session market.

        Args:
            event: Event dict (if None, will find BTC 5m series first)
            use_timestamp_strategy: Use timestamp-based slug strategy (default: True)

        Returns:
            GammaMarket if active session found, None otherwise
        """
        # Try timestamp-based strategy first (faster and more reliable)
        if use_timestamp_strategy:
            result = await self.find_active_session_by_timestamp()
            if result:
                return result
            # If timestamp strategy fails, fall back to legacy search
            logger.info("Timestamp strategy found no session, trying legacy search...")
        
        # Legacy approach: search by series
        if event is None:
            event = await self.find_btc_5m_series()
            if event is None:
                return None

        # Get event with markets
        event_id = event.get("id")
        if event_id:
            try:
                event = await self.get_event_by_id(event_id)
            except Exception as e:
                logger.warning(f"Failed to fetch event details: {e}")

        # Iterate through markets
        markets = event.get("markets", [])
        now = datetime.now().timestamp()

        active_markets = []
        for market_data in markets:
            try:
                market = GammaMarket.from_dict(market_data)

                # Check if market is active and accepting orders
                if not market.active or market.closed:
                    continue

                if not market.accepting_orders:
                    continue

                if not market.enable_order_book:
                    continue

                # Check end_date is in future
                if market.end_date and market.end_date <= now:
                    continue

                # Check question contains BTC/Bitcoin
                question_lower = market.question.lower()
                if not ("btc" in question_lower or "bitcoin" in question_lower):
                    continue

                active_markets.append(market)

            except Exception as e:
                logger.debug(f"Error parsing market: {e}")
                continue

        if not active_markets:
            logger.info("No active BTC 5m session found")
            return None

        # Return market with nearest end_date (current session)
        active_markets.sort(key=lambda m: m.end_date or float("inf"))
        current_session = active_markets[0]

        logger.info(
            f"Found active session: {current_session.question} "
            f"(ends in {int((current_session.end_date or 0) - now)}s)"
        )

        return current_session

    async def poll_for_active_session(
        self,
        interval: float = SESSION_DISCOVERY_POLL_INTERVAL,
        timeout: Optional[float] = None,
    ) -> Optional[GammaMarket]:
        """
        Poll for active session until found or timeout.

        Args:
            interval: Polling interval in seconds
            timeout: Maximum time to poll (None = infinite)

        Returns:
            GammaMarket if found, None if timeout
        """
        start_time = datetime.now().timestamp()

        while True:
            session = await self.find_active_session()
            if session:
                return session

            # Check timeout
            if timeout:
                elapsed = datetime.now().timestamp() - start_time
                if elapsed >= timeout:
                    logger.warning(f"Polling timeout after {elapsed:.1f}s")
                    return None

            logger.info(f"No active session found, polling again in {interval}s...")
            await asyncio.sleep(interval)

    async def close(self):
        """Close the HTTP client."""
        if self._client:
            await self._client.aclose()
            self._client = None
