"""
PART 4: Real-Time Data Collection (WebSockets)

This module manages three concurrent WebSocket connections:
- WS-1: RTDS price stream (Chainlink + Binance BTC prices)
- WS-2: Market Channel (order book, session events)
- WS-3: User Channel (order/trade confirmations, LIVE mode only)

Also includes REST API fallback for order book data when WebSocket fails.

All data flows into a unified MarketDataSnapshot object.
"""

import asyncio
import json
import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, List, Callable, Dict, Any
import websockets
import httpx

from .models import SessionInfo, OrderBookLevel
from .constants import (
    ENDPOINT_RTDS_WS, ENDPOINT_MARKET_WS, ENDPOINT_USER_WS,
    WS_RTDS_HEARTBEAT_INTERVAL, WS_CLOB_HEARTBEAT_INTERVAL,
    WS_RECONNECT_INITIAL_DELAY, WS_RECONNECT_MAX_DELAY,
    WS_RECONNECT_MAX_ATTEMPTS, DATA_STALE_WARNING_SECONDS,
    DATA_STALE_CRITICAL_SECONDS
)


@dataclass
class MarketDataSnapshot:
    """Unified market data state updated by all WebSocket connections."""
    
    # BTC Price Data
    chainlink_price: Optional[float] = None
    chainlink_timestamp: Optional[int] = None
    chainlink_last_update: Optional[datetime] = None
    
    binance_price: Optional[float] = None
    binance_timestamp: Optional[int] = None
    binance_last_update: Optional[datetime] = None
    
    # Price History for momentum calculation
    chainlink_price_history: deque = field(default_factory=lambda: deque(maxlen=120))
    binance_price_history: deque = field(default_factory=lambda: deque(maxlen=120))
    
    # Up Token Order Book
    up_best_bid: Optional[float] = None
    up_best_ask: Optional[float] = None
    up_spread: Optional[float] = None
    up_bids: List[OrderBookLevel] = field(default_factory=list)
    up_asks: List[OrderBookLevel] = field(default_factory=list)
    up_last_trade_price: Optional[float] = None
    up_last_trade_side: Optional[str] = None
    up_last_trade_size: Optional[float] = None
    up_last_trade_time: Optional[int] = None
    
    # Down Token Order Book
    down_best_bid: Optional[float] = None
    down_best_ask: Optional[float] = None
    down_spread: Optional[float] = None
    down_bids: List[OrderBookLevel] = field(default_factory=list)
    down_asks: List[OrderBookLevel] = field(default_factory=list)
    down_last_trade_price: Optional[float] = None
    down_last_trade_side: Optional[str] = None
    down_last_trade_size: Optional[float] = None
    down_last_trade_time: Optional[int] = None
    
    # Session Info (populated by Session Manager)
    strike_price: Optional[float] = None
    session_end_time: Optional[datetime] = None
    time_remaining_seconds: Optional[float] = None
    tick_size: Optional[str] = None
    
    # Resolution
    resolution_winner: Optional[str] = None
    resolution_winning_token: Optional[str] = None
    
    # Data Quality
    last_any_update: Optional[datetime] = None
    
    # Current session token IDs
    up_token_id: Optional[str] = None
    down_token_id: Optional[str] = None
    condition_id: Optional[str] = None
    
    @property
    def btc_price(self) -> Optional[float]:
        """Primary BTC price — Chainlink (resolution source)"""
        return self.chainlink_price
    
    @property
    def btc_price_leading(self) -> Optional[float]:
        """Leading BTC price — Binance (faster updates)"""
        return self.binance_price
    
    @property
    def price_delta_from_strike(self) -> Optional[float]:
        """How far BTC is from strike. Positive = above, negative = below"""
        if self.chainlink_price and self.strike_price:
            return self.chainlink_price - self.strike_price
        return None
    
    @property
    def binance_chainlink_delta(self) -> Optional[float]:
        """Difference between Binance and Chainlink prices."""
        if self.binance_price and self.chainlink_price:
            return self.binance_price - self.chainlink_price
        return None
    
    @property
    def is_data_stale(self) -> bool:
        """True if no price update in last 10 seconds"""
        if self.chainlink_last_update is None:
            return True
        return (datetime.utcnow() - self.chainlink_last_update).total_seconds() > DATA_STALE_WARNING_SECONDS
    
    @property
    def is_data_critical_stale(self) -> bool:
        """True if no price update in last 30 seconds"""
        if self.chainlink_last_update is None:
            return True
        return (datetime.utcnow() - self.chainlink_last_update).total_seconds() > DATA_STALE_CRITICAL_SECONDS
    
    @property
    def price_momentum_30s(self) -> Optional[float]:
        """Price change over last 30 seconds (using Chainlink)."""
        history = self.chainlink_price_history
        if len(history) < 2:
            return None
        now_ms = int(datetime.utcnow().timestamp() * 1000)
        cutoff_ms = now_ms - 30000
        recent = [(t, p) for t, p in history if t >= cutoff_ms]
        if len(recent) < 2:
            return None
        oldest_price = recent[0][1]
        newest_price = recent[-1][1]
        time_span_s = (recent[-1][0] - recent[0][0]) / 1000
        if time_span_s == 0:
            return None
        return (newest_price - oldest_price) / time_span_s
    
    @property
    def price_momentum_10s(self) -> Optional[float]:
        """Price change over last 10 seconds. Faster signal."""
        history = self.chainlink_price_history
        if len(history) < 2:
            return None
        now_ms = int(datetime.utcnow().timestamp() * 1000)
        cutoff_ms = now_ms - 10000
        recent = [(t, p) for t, p in history if t >= cutoff_ms]
        if len(recent) < 2:
            return None
        oldest_price = recent[0][1]
        newest_price = recent[-1][1]
        time_span_s = (recent[-1][0] - recent[0][0]) / 1000
        if time_span_s == 0:
            return None
        return (newest_price - oldest_price) / time_span_s
    
    @property
    def up_token_midpoint(self) -> Optional[float]:
        if self.up_best_bid and self.up_best_ask:
            return (self.up_best_bid + self.up_best_ask) / 2
        return None
    
    @property
    def down_token_midpoint(self) -> Optional[float]:
        if self.down_best_bid and self.down_best_ask:
            return (self.down_best_bid + self.down_best_ask) / 2
        return None
    
    @property
    def up_book_depth_bid(self) -> float:
        """Total bid liquidity for Up token"""
        return sum(level.size for level in self.up_bids)
    
    @property
    def up_book_depth_ask(self) -> float:
        """Total ask liquidity for Up token"""
        return sum(level.size for level in self.up_asks)
    
    @property
    def down_book_depth_bid(self) -> float:
        return sum(level.size for level in self.down_bids)
    
    @property
    def down_book_depth_ask(self) -> float:
        return sum(level.size for level in self.down_asks)


class DataCollector:
    """Manages all WebSocket connections and aggregates data into MarketDataSnapshot."""
    
    def __init__(self, config):
        self.config = config
        self.log = logging.getLogger("data_collector")
        self.snapshot = MarketDataSnapshot()
        
        # WebSocket tasks
        self.rtds_task: Optional[asyncio.Task] = None
        self.market_ws_task: Optional[asyncio.Task] = None
        self.user_ws_task: Optional[asyncio.Task] = None
        
        # REST polling task (fallback for order book)
        self.rest_poll_task: Optional[asyncio.Task] = None
        self.rest_poll_interval = 2.0  # Poll every 2 seconds
        
        # Connection state
        self.rtds_connected = False
        self.market_ws_connected = False
        self.user_ws_connected = False
        
        # Active WebSocket connections (for sending messages)
        self.market_ws = None
        
        # For session-specific subscriptions
        self.current_session: Optional[SessionInfo] = None
        
        # Callbacks for session events
        self.on_new_market: Optional[Callable] = None
        self.on_market_resolved: Optional[Callable] = None
    
    async def start(self) -> List[asyncio.Task]:
        """Start all WebSocket connections. Returns list of background tasks."""
        self.log.info("Starting data collector...")
        tasks = []
        
        # Start RTDS price stream (always needed)
        self.rtds_task = asyncio.create_task(self._rtds_connection_manager())
        tasks.append(self.rtds_task)
        
        # Start Market Channel (delayed until session discovered)
        # We'll start it in subscribe_to_session when we have a session
        self.market_ws_task = asyncio.create_task(self._market_ws_connection_manager(initial_wait=True))
        tasks.append(self.market_ws_task)
        
        # Start REST polling for order book (fallback/backup)
        self.rest_poll_task = asyncio.create_task(self._rest_orderbook_poller())
        tasks.append(self.rest_poll_task)
        
        # Start User Channel (LIVE mode only)
        if self.config.mode == "live":
            self.user_ws_task = asyncio.create_task(self._user_ws_connection_manager())
            tasks.append(self.user_ws_task)
        
        self.log.info(f"Data collector started ({len(tasks)} connections)")
        return tasks
    
    async def stop(self):
        """Stop all WebSocket connections."""
        self.log.info("Stopping data collector...")
        
        if self.rtds_task:
            self.rtds_task.cancel()
        if self.market_ws_task:
            self.market_ws_task.cancel()
        if self.rest_poll_task:
            self.rest_poll_task.cancel()
        if self.user_ws_task:
            self.user_ws_task.cancel()
        
        # Wait for cancellations
        tasks = [t for t in [self.rtds_task, self.market_ws_task, self.rest_poll_task, self.user_ws_task] if t]
        await asyncio.gather(*tasks, return_exceptions=True)
        
        self.log.info("Data collector stopped")
    
    async def subscribe_to_session(self, session: SessionInfo):
        """Update WebSocket subscriptions for a new session."""
        self.log.info(f"Subscribing to session: {session.condition_id[:16]}...")
        self.current_session = session
        
        # Update snapshot with session data
        self.snapshot.up_token_id = session.up_token_id
        self.snapshot.down_token_id = session.down_token_id
        self.snapshot.condition_id = session.condition_id
        self.snapshot.strike_price = session.strike_price
        self.snapshot.session_end_time = session.end_time
        self.snapshot.tick_size = session.tick_size
        
        # Send subscription message to Market WS if connected
        # MUST send one subscription message per token, not an array
        if self.market_ws_connected and self.market_ws:
            try:
                # Subscribe to UP token
                up_subscription = {
                    "type": "market",
                    "assets_id": session.up_token_id
                }
                await self.market_ws.send(json.dumps(up_subscription))
                
                # Subscribe to DOWN token separately
                down_subscription = {
                    "type": "market",
                    "assets_id": session.down_token_id
                }
                await self.market_ws.send(json.dumps(down_subscription))
                
                self.log.info(f"Market WS subscribed to tokens: {session.up_token_id[:8]}... {session.down_token_id[:8]}...")
            except Exception as e:
                self.log.error(f"Failed to send subscription to Market WS: {e}")
    
    async def unsubscribe_from_session(self, session: SessionInfo):
        """Clean up after session ends."""
        self.log.info(f"Unsubscribing from session: {session.condition_id[:16]}...")
        self.current_session = None
        
        # Clear session-specific data
        self.snapshot.up_best_bid = None
        self.snapshot.up_best_ask = None
        self.snapshot.down_best_bid = None
        self.snapshot.down_best_ask = None
    
    # === RTDS WebSocket (WS-1) ===
    
    async def _rtds_connection_manager(self):
        """Manage RTDS WebSocket connection with auto-reconnect."""
        retry_delay = WS_RECONNECT_INITIAL_DELAY
        consecutive_failures = 0
        
        while True:
            try:
                async with websockets.connect(ENDPOINT_RTDS_WS) as ws:
                    retry_delay = WS_RECONNECT_INITIAL_DELAY
                    consecutive_failures = 0
                    self.rtds_connected = True
                    self.log.info("RTDS connected")
                    
                    # Subscribe to both Chainlink and Binance
                    await self._rtds_subscribe(ws)
                    
                    # Run heartbeat and message handler concurrently
                    heartbeat_task = asyncio.create_task(self._rtds_heartbeat(ws))
                    
                    try:
                        async for message in ws:
                            if message == "PONG":
                                continue
                            await self._rtds_handle_message(message)
                    except websockets.ConnectionClosed as e:
                        self.log.warning(f"RTDS connection closed: {e}")
                    finally:
                        heartbeat_task.cancel()
                        self.rtds_connected = False
            
            except Exception as e:
                consecutive_failures += 1
                self.rtds_connected = False
                self.log.error(f"RTDS connection error ({consecutive_failures}): {e}")
                
                if consecutive_failures >= WS_RECONNECT_MAX_ATTEMPTS:
                    self.log.critical("RTDS max reconnection attempts reached")
                    break
                
                self.log.info(f"RTDS reconnecting in {retry_delay}s...")
                await asyncio.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, WS_RECONNECT_MAX_DELAY)
    
    async def _rtds_subscribe(self, ws):
        """Subscribe to Chainlink and Binance BTC price feeds."""
        # Original working format - do not change!
        subscription = {
            "action": "subscribe",
            "subscriptions": [
                {
                    "topic": "crypto_prices_chainlink",
                    "type": "*",
                    "filters": "[{\"symbol\":\"btc/usd\"}]"
                },
                {
                    "topic": "crypto_prices",
                    "type": "update",
                    "filters": "[\"btcusdt\"]"
                }
            ]
        }
        await ws.send(json.dumps(subscription))
        self.log.info("RTDS subscribed to Chainlink + Binance BTC")
    
    async def _rtds_heartbeat(self, ws):
        """Send PING every 5 seconds."""
        while True:
            try:
                await ws.send("PING")
                await asyncio.sleep(WS_RTDS_HEARTBEAT_INTERVAL)
            except websockets.ConnectionClosed:
                break
    
    async def _rtds_handle_message(self, message: str):
        """Process RTDS price updates."""
        # Skip empty messages
        if not message or message.strip() == "":
            return
            
        # DEBUG: Log every incoming raw message
        self.log.debug(f"RTDS raw message: {message[:500]}")
        
        try:
            data = json.loads(message)
            topic = data.get("topic")
            payload = data.get("payload", {})
            
            if topic == "crypto_prices_chainlink":
                if payload.get("symbol") == "btc/usd":
                    price = float(payload["value"])
                    timestamp_ms = int(payload["timestamp"])
                    
                    self.snapshot.chainlink_price = price
                    self.snapshot.chainlink_timestamp = timestamp_ms
                    self.snapshot.chainlink_last_update = datetime.utcnow()
                    self.snapshot.last_any_update = datetime.utcnow()
                    
                    # Add to history
                    self.snapshot.chainlink_price_history.append((timestamp_ms, price))
                    
                    if self.config.logging.log_price_stream:
                        self.log.debug(f"Chainlink BTC: ${price:,.2f}")
            
            elif topic == "crypto_prices":
                if payload.get("symbol") == "btcusdt":
                    price = float(payload["value"])
                    timestamp_ms = int(payload["timestamp"])
                    
                    self.snapshot.binance_price = price
                    self.snapshot.binance_timestamp = timestamp_ms
                    self.snapshot.binance_last_update = datetime.utcnow()
                    self.snapshot.last_any_update = datetime.utcnow()
                    
                    # Add to history
                    self.snapshot.binance_price_history.append((timestamp_ms, price))
                    
                    if self.config.logging.log_price_stream:
                        self.log.debug(f"Binance BTC: ${price:,.2f}")
        
        except Exception as e:
            self.log.error(f"Error processing RTDS message: {e}")
    
    # === Market Channel WebSocket (WS-2) ===
    
    async def _market_ws_connection_manager(self, initial_wait: bool = False):
        """Manage Market Channel WebSocket with auto-reconnect."""
        retry_delay = WS_RECONNECT_INITIAL_DELAY
        consecutive_failures = 0
        wait_for_session = initial_wait
        
        while True:
            # Wait for session before connecting if requested
            if wait_for_session and not self.current_session:
                await asyncio.sleep(1)
                continue
            wait_for_session = False  # Only wait once
            
            try:
                async with websockets.connect(ENDPOINT_MARKET_WS) as ws:
                    # Store reference for sending subscriptions
                    self.market_ws = ws
                    retry_delay = WS_RECONNECT_INITIAL_DELAY
                    consecutive_failures = 0
                    self.market_ws_connected = True
                    self.log.info("Market WS connected")
                    
                    # Subscribe immediately to tokens (or send PING if no session)
                    await self._market_ws_subscribe(ws)
                    
                    # Run heartbeat and message handler concurrently
                    heartbeat_task = asyncio.create_task(self._market_ws_heartbeat(ws))
                    
                    try:
                        async for message in ws:
                            if message == "PONG":
                                continue
                            await self._market_ws_handle_message(message)
                    except websockets.ConnectionClosed as e:
                        self.log.warning(f"Market WS connection closed: {e}")
                    finally:
                        heartbeat_task.cancel()
                        self.market_ws_connected = False
                        self.market_ws = None
            
            except Exception as e:
                consecutive_failures += 1
                self.market_ws_connected = False
                self.log.error(f"Market WS connection error ({consecutive_failures}): {e}")
                
                if consecutive_failures >= WS_RECONNECT_MAX_ATTEMPTS:
                    self.log.critical("Market WS max reconnection attempts reached")
                    break
            
            # Always wait before reconnecting (even for clean disconnects)
            # This prevents rapid reconnection loops when server doesn't want us
            self.log.info(f"Market WS reconnecting in {retry_delay}s...")
            await asyncio.sleep(retry_delay)
            retry_delay = min(retry_delay * 2, WS_RECONNECT_MAX_DELAY)
    
    async def _market_ws_subscribe(self, ws):
        """Subscribe to current session's tokens."""
        if not self.current_session:
            # This shouldn't happen now since we wait for session
            self.log.warning("Market WS subscribe called without session")
            return
        
        # Subscribe to each token separately (one message per token)
        # Format: {"type": "market", "assets_id": "<token_id>"}
        up_subscription = {
            "type": "market",
            "assets_id": self.current_session.up_token_id
        }
        await ws.send(json.dumps(up_subscription))
        self.log.info(f"Market WS subscribed to UP token: {self.current_session.up_token_id[:16]}...")
        
        down_subscription = {
            "type": "market",
            "assets_id": self.current_session.down_token_id
        }
        await ws.send(json.dumps(down_subscription))
        self.log.info(f"Market WS subscribed to DOWN token: {self.current_session.down_token_id[:16]}...")
    
    async def _market_ws_heartbeat(self, ws):
        """Send PING every 10 seconds."""
        while True:
            try:
                await ws.send("PING")
                await asyncio.sleep(WS_CLOB_HEARTBEAT_INTERVAL)
            except websockets.ConnectionClosed:
                break
    
    async def _market_ws_handle_message(self, message: str):
        """Process Market Channel events."""
        # Skip empty messages
        if not message or message.strip() == "":
            return
            
        # DEBUG: Log every incoming raw message (truncated)
        self.log.debug(f"Market WS raw message: {message[:500]}")
        
        try:
            # Parse JSON - could be a single object or array of objects
            parsed = json.loads(message)
            
            # If it's an array, process each message in the array
            if isinstance(parsed, list):
                for data in parsed:
                    await self._process_market_event(data)
            else:
                # Single object
                await self._process_market_event(parsed)
        
        except json.JSONDecodeError as e:
            self.log.error(f"Market WS JSON decode error: {e} | Message: {message[:100]}")
        except Exception as e:
            self.log.error(f"Error processing Market WS message: {e}", exc_info=True)
    
    async def _process_market_event(self, data: Dict[str, Any]):
        """Process a single market event."""
        event_type = data.get("event_type")
        
        if event_type == "book":
            await self._handle_book(data)
        elif event_type == "price_change":
            await self._handle_price_change(data)
        elif event_type == "best_bid_ask":
            await self._handle_best_bid_ask(data)
        elif event_type == "last_trade_price":
            await self._handle_last_trade_price(data)
        elif event_type == "tick_size_change":
            await self._handle_tick_size_change(data)
        elif event_type == "new_market":
            await self._handle_new_market(data)
        elif event_type == "market_resolved":
            await self._handle_market_resolved(data)
        else:
            # Unknown event type or missing event_type, log for debugging
            if event_type is not None:
                self.log.debug(f"Unknown Market WS event type: {event_type}")
            else:
                # No event_type field - might be initial snapshot
                # Check if it has book-like structure
                if "asset_id" in data and ("bids" in data or "asks" in data):
                    # Treat as book event
                    data["event_type"] = "book"
                    await self._handle_book(data)
                else:
                    self.log.debug(f"Market WS message without event_type: {list(data.keys())}")
    
    async def _handle_book(self, data: Dict[str, Any]):
        """Handle full order book snapshot."""
        asset_id = data.get("asset_id")
        bids_data = data.get("bids", [])
        asks_data = data.get("asks", [])
        
        # Debug logging
        self.log.debug(f"Book event for asset_id: {asset_id[:20] if asset_id else 'None'}...")
        self.log.debug(f"  Snapshot up_token_id: {self.snapshot.up_token_id[:20] if self.snapshot.up_token_id else 'None'}...")
        self.log.debug(f"  Snapshot down_token_id: {self.snapshot.down_token_id[:20] if self.snapshot.down_token_id else 'None'}...")
        
        # Parse order levels
        bids = [OrderBookLevel(price=float(b["price"]), size=float(b["size"])) for b in bids_data]
        asks = [OrderBookLevel(price=float(a["price"]), size=float(a["size"])) for a in asks_data]
        
        # Sort
        bids.sort(key=lambda x: x.price, reverse=True)
        asks.sort(key=lambda x: x.price)
        
        # Update snapshot
        if asset_id == self.snapshot.up_token_id:
            self.snapshot.up_bids = bids
            self.snapshot.up_asks = asks
            self.snapshot.up_best_bid = bids[0].price if bids else None
            self.snapshot.up_best_ask = asks[0].price if asks else None
            if self.snapshot.up_best_bid and self.snapshot.up_best_ask:
                self.snapshot.up_spread = self.snapshot.up_best_ask - self.snapshot.up_best_bid
            self.log.info(f"UP token book updated: bid={self.snapshot.up_best_bid}, ask={self.snapshot.up_best_ask}")
        elif asset_id == self.snapshot.down_token_id:
            self.snapshot.down_bids = bids
            self.snapshot.down_asks = asks
            self.snapshot.down_best_bid = bids[0].price if bids else None
            self.snapshot.down_best_ask = asks[0].price if asks else None
            if self.snapshot.down_best_bid and self.snapshot.down_best_ask:
                self.snapshot.down_spread = self.snapshot.down_best_ask - self.snapshot.down_best_bid
            self.log.info(f"DOWN token book updated: bid={self.snapshot.down_best_bid}, ask={self.snapshot.down_best_ask}")
        else:
            # Asset ID not matching our session tokens - might be for another market
            self.log.debug(f"Book event for unknown asset_id: {asset_id[:20]}...")
        
        self.snapshot.last_any_update = datetime.utcnow()
        
        if self.config.logging.log_orderbook_updates:
            self.log.debug(f"Book update: {asset_id[:8]}... {len(bids)} bids, {len(asks)} asks")
    
    async def _handle_price_change(self, data: Dict[str, Any]):
        """Handle order book level update."""
        price_changes = data.get("price_changes", [])
        
        for change in price_changes:
            asset_id = change.get("asset_id")
            best_bid = change.get("best_bid")
            best_ask = change.get("best_ask")
            
            if best_bid:
                best_bid = float(best_bid)
            if best_ask:
                best_ask = float(best_ask)
            
            # Update best prices directly from event
            if asset_id == self.snapshot.up_token_id:
                if best_bid is not None:
                    self.snapshot.up_best_bid = best_bid
                if best_ask is not None:
                    self.snapshot.up_best_ask = best_ask
                if self.snapshot.up_best_bid and self.snapshot.up_best_ask:
                    self.snapshot.up_spread = self.snapshot.up_best_ask - self.snapshot.up_best_bid
            
            elif asset_id == self.snapshot.down_token_id:
                if best_bid is not None:
                    self.snapshot.down_best_bid = best_bid
                if best_ask is not None:
                    self.snapshot.down_best_ask = best_ask
                if self.snapshot.down_best_bid and self.snapshot.down_best_ask:
                    self.snapshot.down_spread = self.snapshot.down_best_ask - self.snapshot.down_best_bid
        
        self.snapshot.last_any_update = datetime.utcnow()
    
    async def _handle_best_bid_ask(self, data: Dict[str, Any]):
        """Handle top-of-book update."""
        asset_id = data.get("asset_id")
        best_bid = float(data.get("best_bid", 0))
        best_ask = float(data.get("best_ask", 0))
        spread = float(data.get("spread", 0))
        
        if asset_id == self.snapshot.up_token_id:
            self.snapshot.up_best_bid = best_bid
            self.snapshot.up_best_ask = best_ask
            self.snapshot.up_spread = spread
        elif asset_id == self.snapshot.down_token_id:
            self.snapshot.down_best_bid = best_bid
            self.snapshot.down_best_ask = best_ask
            self.snapshot.down_spread = spread
        
        self.snapshot.last_any_update = datetime.utcnow()
    
    async def _handle_last_trade_price(self, data: Dict[str, Any]):
        """Handle trade execution event."""
        asset_id = data.get("asset_id")
        price = float(data.get("price", 0))
        side = data.get("side")
        size = float(data.get("size", 0))
        timestamp = int(data.get("timestamp", 0))
        
        if asset_id == self.snapshot.up_token_id:
            self.snapshot.up_last_trade_price = price
            self.snapshot.up_last_trade_side = side
            self.snapshot.up_last_trade_size = size
            self.snapshot.up_last_trade_time = timestamp
        elif asset_id == self.snapshot.down_token_id:
            self.snapshot.down_last_trade_price = price
            self.snapshot.down_last_trade_side = side
            self.snapshot.down_last_trade_size = size
            self.snapshot.down_last_trade_time = timestamp
        
        self.snapshot.last_any_update = datetime.utcnow()
    
    async def _handle_tick_size_change(self, data: Dict[str, Any]):
        """Handle tick size change event."""
        old_tick = data.get("old_tick_size")
        new_tick = data.get("new_tick_size")
        
        self.snapshot.tick_size = new_tick
        self.log.warning(f"TICK SIZE CHANGED: {old_tick} → {new_tick}")
        self.snapshot.last_any_update = datetime.utcnow()
    
    async def _handle_new_market(self, data: Dict[str, Any]):
        """Handle new market creation event."""
        if self.on_new_market:
            await self.on_new_market(data)
        self.snapshot.last_any_update = datetime.utcnow()
    
    async def _handle_market_resolved(self, data: Dict[str, Any]):
        """Handle market resolution event."""
        market = data.get("market")
        winning_asset_id = data.get("winning_asset_id")
        winning_outcome = data.get("winning_outcome")
        
        if market == self.snapshot.condition_id:
            self.snapshot.resolution_winner = winning_outcome
            self.snapshot.resolution_winning_token = winning_asset_id
            self.log.info(f"Market resolved: {winning_outcome} wins")
        
        if self.on_market_resolved:
            await self.on_market_resolved(data)
        
        self.snapshot.last_any_update = datetime.utcnow()
    
    # === REST API Fallback for Order Book ===
    
    async def _rest_orderbook_poller(self):
        """Poll REST API for order book data every 2 seconds (fallback)."""
        self.log.info("REST order book poller started")
        
        async with httpx.AsyncClient(timeout=5.0) as client:
            while True:
                try:
                    # Only poll if we have an active session
                    if self.current_session:
                        await self._fetch_orderbook_rest(client)
                    
                    await asyncio.sleep(self.rest_poll_interval)
                
                except asyncio.CancelledError:
                    self.log.info("REST order book poller stopped")
                    break
                except Exception as e:
                    self.log.error(f"REST order book poll error: {e}")
                    await asyncio.sleep(self.rest_poll_interval)
    
    async def _fetch_orderbook_rest(self, client: httpx.AsyncClient):
        """Fetch order book data from REST API for both tokens."""
        if not self.current_session:
            return
        
        # Fetch UP token order book
        await self._fetch_single_orderbook(
            client,
            self.current_session.up_token_id,
            "up"
        )
        
        # Fetch DOWN token order book
        await self._fetch_single_orderbook(
            client,
            self.current_session.down_token_id,
            "down"
        )
    
    async def _fetch_single_orderbook(
        self,
        client: httpx.AsyncClient,
        token_id: str,
        token_side: str
    ):
        """Fetch order book for a single token from REST API."""
        try:
            url = f"https://clob.polymarket.com/book?token_id={token_id}"
            response = await client.get(url)
            
            if response.status_code != 200:
                self.log.warning(f"REST book request failed: {response.status_code} for {token_side}")
                return
            
            data = response.json()
            
            # Parse bids
            bids_data = data.get("bids", [])
            bids = [
                OrderBookLevel(price=float(b["price"]), size=float(b["size"]))
                for b in bids_data
            ]
            bids.sort(key=lambda x: x.price, reverse=True)
            
            # Parse asks
            asks_data = data.get("asks", [])
            asks = [
                OrderBookLevel(price=float(a["price"]), size=float(a["size"]))
                for a in asks_data
            ]
            asks.sort(key=lambda x: x.price)
            
            # Update snapshot based on token side
            if token_side == "up":
                self.snapshot.up_bids = bids
                self.snapshot.up_asks = asks
                self.snapshot.up_best_bid = bids[0].price if bids else None
                self.snapshot.up_best_ask = asks[0].price if asks else None
                if self.snapshot.up_best_bid and self.snapshot.up_best_ask:
                    self.snapshot.up_spread = self.snapshot.up_best_ask - self.snapshot.up_best_bid
            else:  # down
                self.snapshot.down_bids = bids
                self.snapshot.down_asks = asks
                self.snapshot.down_best_bid = bids[0].price if bids else None
                self.snapshot.down_best_ask = asks[0].price if asks else None
                if self.snapshot.down_best_bid and self.snapshot.down_best_ask:
                    self.snapshot.down_spread = self.snapshot.down_best_ask - self.snapshot.down_best_bid
            
            self.snapshot.last_any_update = datetime.utcnow()
            
            if self.config.logging.log_orderbook_updates:
                self.log.debug(f"REST book update {token_side.upper()}: bid={self.snapshot.up_best_bid if token_side == 'up' else self.snapshot.down_best_bid}, ask={self.snapshot.up_best_ask if token_side == 'up' else self.snapshot.down_best_ask}")
        
        except httpx.TimeoutException:
            self.log.warning(f"REST book request timeout for {token_side} token")
        except Exception as e:
            self.log.error(f"REST book fetch error for {token_side}: {e}")
    
    # === User Channel WebSocket (WS-3, LIVE mode only) ===
    
    async def _user_ws_connection_manager(self):
        """Manage User Channel WebSocket with auto-reconnect."""
        retry_delay = WS_RECONNECT_INITIAL_DELAY
        consecutive_failures = 0
        
        while True:
            try:
                async with websockets.connect(ENDPOINT_USER_WS) as ws:
                    retry_delay = WS_RECONNECT_INITIAL_DELAY
                    consecutive_failures = 0
                    self.user_ws_connected = True
                    self.log.info("User WS connected")
                    
                    # Subscribe with auth
                    if self.current_session:
                        await self._user_ws_subscribe(ws)
                    
                    # Run heartbeat and message handler
                    heartbeat_task = asyncio.create_task(self._user_ws_heartbeat(ws))
                    
                    try:
                        async for message in ws:
                            if message == "PONG":
                                continue
                            await self._user_ws_handle_message(message)
                    except websockets.ConnectionClosed as e:
                        self.log.warning(f"User WS connection closed: {e}")
                    finally:
                        heartbeat_task.cancel()
                        self.user_ws_connected = False
            
            except Exception as e:
                consecutive_failures += 1
                self.user_ws_connected = False
                self.log.error(f"User WS connection error ({consecutive_failures}): {e}")
                
                if consecutive_failures >= WS_RECONNECT_MAX_ATTEMPTS:
                    self.log.critical("User WS max reconnection attempts reached")
                    break
                
                self.log.info(f"User WS reconnecting in {retry_delay}s...")
                await asyncio.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, WS_RECONNECT_MAX_DELAY)
    
    async def _user_ws_subscribe(self, ws):
        """Subscribe to User Channel with auth."""
        if not self.current_session:
            return
        
        subscription = {
            "auth": {
                "apiKey": self.config.secrets.api_key,
                "secret": self.config.secrets.api_secret,
                "passphrase": self.config.secrets.api_passphrase
            },
            "markets": [self.current_session.condition_id],
            "type": "user"
        }
        await ws.send(json.dumps(subscription))
        self.log.info("User WS subscribed with auth")
    
    async def _user_ws_heartbeat(self, ws):
        """Send PING every 10 seconds."""
        while True:
            try:
                await ws.send("PING")
                await asyncio.sleep(WS_CLOB_HEARTBEAT_INTERVAL)
            except websockets.ConnectionClosed:
                break
    
    async def _user_ws_handle_message(self, message: str):
        """Process User Channel events."""
        try:
            data = json.loads(message)
            event_type = data.get("event_type")
            msg_type = data.get("type")
            
            if event_type == "trade":
                await self._handle_trade_event(data)
            elif event_type == "order":
                await self._handle_order_event(data)
        
        except Exception as e:
            self.log.error(f"Error processing User WS message: {e}")
    
    async def _handle_trade_event(self, data: Dict[str, Any]):
        """Handle trade lifecycle update."""
        trade_id = data.get("id")
        status = data.get("status")
        side = data.get("side")
        size = data.get("size")
        price = data.get("price")
        
        if status == "MATCHED":
            self.log.info(f"Trade matched: {side} {size} @ {price}")
        elif status == "CONFIRMED":
            self.log.info(f"Trade confirmed: {trade_id[:16]}...")
        elif status == "FAILED":
            self.log.error(f"Trade FAILED: {trade_id[:16]}...")
        elif status == "RETRYING":
            self.log.warning(f"Trade retrying: {trade_id[:16]}...")
    
    async def _handle_order_event(self, data: Dict[str, Any]):
        """Handle order lifecycle update."""
        order_id = data.get("id")
        msg_type = data.get("type")
        
        if msg_type == "PLACEMENT":
            self.log.info(f"Order placed: {order_id[:16]}...")
        elif msg_type == "UPDATE":
            size_matched = data.get("size_matched", 0)
            original_size = data.get("original_size", 0)
            self.log.info(f"Order updated: {size_matched}/{original_size} filled")
        elif msg_type == "CANCELLATION":
            self.log.info(f"Order cancelled: {order_id[:16]}...")
