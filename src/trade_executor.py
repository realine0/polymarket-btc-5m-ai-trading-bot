"""
Trade Execution Engine for the Polymarket BTC 5M Trading Bot.

This module handles:
- Pre-trade validation checks
- Order parameter calculation
- DEMO mode execution (simulated fills)
- LIVE mode execution (real SDK orders)
- Position monitoring
- Force exit procedures
- Order cancellation

Implementation based on PART 6 specification.
"""

import asyncio
import logging
import math
from datetime import datetime, timedelta
from typing import Optional, Union, Any
from uuid import uuid4

from .models import (
    Position,
    ClosedPosition,
    TradeDecision,
    SessionInfo,
    OrderBookLevel,
)
from .constants import (
    DEFAULT_SLIPPAGE_TOLERANCE,
    FORCE_EXIT_SECONDS_BEFORE_END,
)


logger = logging.getLogger(__name__)


class BotConfig:
    """Bot configuration. Placeholder - should be defined elsewhere."""
    starting_balance: float = 100.0
    max_position_pct: float = 0.10
    max_session_loss_pct: float = 0.05
    max_hourly_loss_pct: float = 0.15
    force_exit_seconds_before_end: int = 20
    preferred_order_type: str = "FOK"
    slippage_tolerance: float = 0.02


class MarketDataSnapshot:
    """Market data snapshot. Placeholder - should be defined in models."""
    up_asks: list[OrderBookLevel] = []
    down_asks: list[OrderBookLevel] = []
    up_bids: list[OrderBookLevel] = []
    down_bids: list[OrderBookLevel] = []
    up_best_bid: Optional[float] = None
    down_best_bid: Optional[float] = None
    up_best_ask: Optional[float] = None
    down_best_ask: Optional[float] = None
    up_spread: Optional[float] = None
    down_spread: Optional[float] = None
    chainlink_price: Optional[float] = None
    is_data_stale: bool = False
    is_data_critical_stale: bool = False


def estimate_fee(price: float, shares: float) -> float:
    """
    Calculate crypto market fee using Polymarket formula.
    
    Formula: fee = C * p * 0.25 * (p * (1-p))^2
    where C = shares, p = price
    
    Args:
        price: Token price (0.00 to 1.00)
        shares: Number of shares
        
    Returns:
        Fee amount in USDC, rounded to 4 decimals
    """
    if price <= 0 or price >= 1:
        return 0.0
    fee = shares * price * 0.25 * (price * (1 - price)) ** 2
    return round(fee, 4)


def align_to_tick(price: float, tick_size: str, side: str = "BUY") -> float:
    """
    Align price to valid tick increment.
    
    For BUY: round UP to nearest tick (pay slightly more, ensure fill)
    For SELL: round DOWN to nearest tick (accept slightly less, ensure fill)
    
    Args:
        price: Raw price to align
        tick_size: Tick size as string (e.g., "0.01")
        side: "BUY" or "SELL"
        
    Returns:
        Aligned price
    """
    tick = float(tick_size)
    decimals = len(tick_size.split('.')[-1]) if '.' in tick_size else 0
    
    if side == "BUY":
        aligned = math.ceil(price / tick) * tick
    else:
        aligned = math.floor(price / tick) * tick
    
    return round(aligned, decimals)


class TradeExecutor:
    """
    Trade Execution Engine.
    
    Handles both DEMO (simulated) and LIVE (real SDK) order execution.
    Manages position lifecycle, monitoring, and safety exits.
    """
    
    def __init__(self, mode: str, client: Optional[Any], config: BotConfig):
        """
        Initialize trade executor.
        
        Args:
            mode: "demo" or "live"
            client: ClobClient instance (LIVE mode) or None (DEMO mode)
            config: Bot configuration
        """
        self.mode = mode
        self.client = client
        self.config = config
        self.current_position: Optional[Position] = None
        self.closed_positions: list[ClosedPosition] = []
        self.virtual_balance: float = config.starting_balance
        self._position_monitor_task: Optional[asyncio.Task] = None
        
    @property
    def available_balance(self) -> float:
        """Get available balance (virtual for DEMO, real for LIVE)."""
        if self.mode == "demo":
            return self.virtual_balance
        else:
            return self._fetch_real_balance()
    
    def _fetch_real_balance(self) -> float:
        """Fetch real balance from API (LIVE mode)."""
        if not self.client:
            return 0.0
        try:
            balance = self.client.get_balance_allowance(
                params={"asset_type": "COLLATERAL"}
            )
            return float(balance.get("available", 0))
        except Exception as e:
            logger.error(f"Failed to fetch balance: {e}")
            return 0.0
    
    def _pre_trade_checks_buy(
        self,
        decision: TradeDecision,
        session: SessionInfo,
        snapshot: MarketDataSnapshot
    ) -> bool:
        """
        Run all pre-trade checks before executing a BUY order.
        
        Returns True if all checks pass, False otherwise.
        """
        # PRE_TRADE_001: Position State Check
        if self.current_position and self.current_position.is_open:
            logger.warning("Cannot BUY — position already open")
            return False
        
        # PRE_TRADE_002: Timing Check
        time_remaining = session.time_remaining
        if time_remaining < 30:
            logger.warning("Cannot open new position — less than 30s remaining")
            return False
        if time_remaining < 60:
            logger.warning("Opening position with <60s remaining — risky")
        
        # PRE_TRADE_003: Data Quality Check
        if snapshot.is_data_stale:
            logger.warning("Cannot BUY — price data is stale")
            return False
        if snapshot.chainlink_price is None:
            logger.warning("Cannot BUY — no Chainlink price available")
            return False
        
        # Check if target token has order book
        direction = decision.direction
        if direction == "UP":
            if not snapshot.up_best_ask:
                logger.warning("Cannot BUY — no order book for UP token")
                return False
        else:
            if not snapshot.down_best_ask:
                logger.warning("Cannot BUY — no order book for DOWN token")
                return False
        
        # PRE_TRADE_004: Balance Check
        calculated_cost = self._calculate_order_cost(decision, session, snapshot)
        if calculated_cost is None:
            return False
        
        available = self.available_balance
        if available < calculated_cost:
            logger.warning(
                f"Insufficient balance: need ${calculated_cost:.2f}, "
                f"have ${available:.2f}"
            )
            return False
        
        # PRE_TRADE_005: Market Accepting Orders Check
        if not session.accepting_orders:
            logger.warning("Market not accepting orders")
            return False
        
        # PRE_TRADE_006: Spread Sanity Check
        target_spread = (
            snapshot.up_spread if direction == "UP" else snapshot.down_spread
        )
        if target_spread is None or target_spread > 0.15:
            logger.warning(f"Spread too wide for safe entry: {target_spread}")
            return False
        
        return True
    
    def _calculate_order_cost(
        self,
        decision: TradeDecision,
        session: SessionInfo,
        snapshot: MarketDataSnapshot
    ) -> Optional[float]:
        """Calculate estimated order cost."""
        if decision.size_pct is None:
            return None
        
        available = self.available_balance
        dollar_amount = available * decision.size_pct
        
        # Get token ask price
        if decision.direction == "UP":
            token_ask = snapshot.up_best_ask
        else:
            token_ask = snapshot.down_best_ask
        
        if not token_ask:
            return None
        
        raw_shares = dollar_amount / token_ask
        shares = math.floor(raw_shares)
        
        if shares < session.min_order_size:
            logger.warning(
                f"Calculated size ({shares}) below minimum "
                f"({session.min_order_size})"
            )
            return None
        
        return shares * token_ask
    
    def _calculate_order_params(
        self,
        decision: TradeDecision,
        session: SessionInfo,
        snapshot: MarketDataSnapshot
    ) -> Optional[dict]:
        """
        Calculate order parameters (size, price, fees).
        
        Returns dict with: shares, limit_price, estimated_cost, entry_fee
        Or None if calculation fails.
        """
        # ORDER_CALC_001: Calculate Order Size
        available = self.available_balance
        dollar_amount = available * (decision.size_pct or 0)
        
        # Get token prices
        if decision.direction == "UP":
            token_ask = snapshot.up_best_ask
            token_bid = snapshot.up_best_bid
        else:
            token_ask = snapshot.down_best_ask
            token_bid = snapshot.down_best_bid
        
        if not token_ask:
            logger.error("No ask price available for target token")
            return None
        
        # Calculate shares
        raw_shares = dollar_amount / token_ask
        shares = math.floor(raw_shares)
        
        if shares < session.min_order_size:
            logger.warning(
                f"Calculated size ({shares}) below minimum "
                f"({session.min_order_size})"
            )
            return None
        
        # ORDER_CALC_002: Calculate Order Price
        slippage = self.config.slippage_tolerance
        limit_price = token_ask + slippage
        limit_price = align_to_tick(limit_price, session.tick_size, "BUY")
        
        # ORDER_CALC_003: Tick Size Alignment (already done above)
        
        # ORDER_CALC_004: Fee Estimation
        entry_fee = estimate_fee(limit_price, shares)
        estimated_cost = shares * limit_price
        
        return {
            "shares": shares,
            "limit_price": limit_price,
            "estimated_cost": estimated_cost,
            "entry_fee": entry_fee,
        }
    
    def _simulate_buy(
        self,
        decision: TradeDecision,
        session: SessionInfo,
        snapshot: MarketDataSnapshot
    ) -> Optional[Position]:
        """
        DEMO_EXEC_001: Simulate BUY Order.
        
        Simulates fill against real order book data.
        """
        direction = decision.direction
        params = self._calculate_order_params(decision, session, snapshot)
        if not params:
            return None
        
        shares = params["shares"]
        limit_price = params["limit_price"]
        order_type = decision.order_type
        
        # Step 1 — Get real order book
        if direction == "UP":
            asks = snapshot.up_asks
            token_id = session.up_token_id
        else:
            asks = snapshot.down_asks
            token_id = session.down_token_id
        
        # Step 2 — Simulate fill against real asks
        filled_shares = 0
        total_cost = 0.0
        fill_levels = []
        
        for level in asks:
            if level.price > limit_price:
                break  # Price exceeds our limit
            
            available = min(level.size, shares - filled_shares)
            filled_shares += available
            total_cost += available * level.price
            fill_levels.append((level.price, available))
            
            if filled_shares >= shares:
                break
        
        # Step 3 — Apply order type rules
        if order_type == "FOK":
            if filled_shares < shares:
                logger.info(
                    f"DEMO FOK failed: only {filled_shares}/{shares} available"
                )
                return None
        elif order_type == "FAK":
            if filled_shares == 0:
                logger.info("DEMO FAK failed: no fills available")
                return None
        
        # Step 4 — Calculate average fill price
        avg_fill_price = total_cost / filled_shares if filled_shares > 0 else 0
        
        # Step 5 — Calculate fee
        fee = estimate_fee(avg_fill_price, filled_shares)
        
        # Step 6 — Create position
        max_hold_until = None
        if decision.max_hold_seconds:
            max_hold_until = datetime.utcnow() + timedelta(
                seconds=decision.max_hold_seconds
            )
        
        position = Position(
            direction=direction,
            token_id=token_id,
            condition_id=session.condition_id,
            entry_price=avg_fill_price,
            entry_size=filled_shares,
            entry_cost=total_cost,
            entry_fee=fee,
            entry_time=datetime.utcnow(),
            entry_order_id=f"DEMO-{uuid4()}",
            current_price=avg_fill_price,
            unrealized_pnl=0.0,
            take_profit_price=decision.take_profit_price,
            stop_loss_price=decision.stop_loss_price,
            max_hold_until=max_hold_until,
            is_open=True,
        )
        
        # Step 7 — Update virtual balance
        self.virtual_balance -= (total_cost + fee)
        
        # Step 8 — Log
        logger.info(
            f"DEMO BUY {direction}: {filled_shares} shares @ "
            f"avg ${avg_fill_price:.4f}, fee ${fee:.4f}"
        )
        
        return position
    
    def _simulate_sell(
        self,
        position: Position,
        reason: str,
        session: SessionInfo,
        snapshot: MarketDataSnapshot
    ) -> Optional[ClosedPosition]:
        """
        DEMO_EXEC_002: Simulate SELL Order.
        
        Simulates fill against real order book bids.
        """
        # Step 1 — Get real order book
        if position.direction == "UP":
            bids = snapshot.up_bids
        else:
            bids = snapshot.down_bids
        
        # Step 2 — Simulate fill against real bids
        filled_shares = 0
        total_revenue = 0.0
        shares_to_sell = position.entry_size
        
        for level in bids:
            available = min(level.size, shares_to_sell - filled_shares)
            filled_shares += available
            total_revenue += available * level.price
            
            if filled_shares >= shares_to_sell:
                break
        
        # Step 3 — Handle insufficient liquidity
        if filled_shares < shares_to_sell:
            if reason == "force_exit":
                logger.warning(
                    f"DEMO force exit partial fill: "
                    f"{filled_shares}/{shares_to_sell}"
                )
                stuck_shares = shares_to_sell - filled_shares
                stuck_loss = stuck_shares * position.entry_price
                logger.critical(f"Stuck shares loss: ${stuck_loss:.2f}")
            else:
                logger.warning(f"DEMO sell partial fill: {filled_shares}/{shares_to_sell}")
        
        if filled_shares == 0:
            logger.error("DEMO sell failed: no bids available")
            return None
        
        # Step 4 — Calculate average fill price
        avg_exit_price = total_revenue / filled_shares
        
        # Step 5 — Calculate fee
        exit_fee = estimate_fee(avg_exit_price, filled_shares)
        
        # Step 6 — Calculate net P&L
        gross_revenue = total_revenue
        total_cost = position.entry_cost + position.entry_fee + exit_fee
        net_pnl = gross_revenue - total_cost
        net_pnl_pct = net_pnl / position.entry_cost if position.entry_cost > 0 else 0
        
        # Step 7 — Create closed position record
        closed = ClosedPosition(
            direction=position.direction,
            entry_price=position.entry_price,
            entry_size=position.entry_size,
            entry_cost=position.entry_cost,
            entry_fee=position.entry_fee,
            entry_time=position.entry_time,
            exit_price=avg_exit_price,
            exit_size=filled_shares,
            exit_revenue=gross_revenue,
            exit_fee=exit_fee,
            exit_time=datetime.utcnow(),
            exit_reason=reason,
            net_pnl=net_pnl,
            net_pnl_pct=net_pnl_pct,
            hold_duration_seconds=(
                datetime.utcnow() - position.entry_time
            ).total_seconds(),
            was_demo=True,
            condition_id=position.condition_id,
            token_id=position.token_id,
        )
        
        # Step 8 — Update virtual balance
        self.virtual_balance += (gross_revenue - exit_fee)
        
        # Step 9 — Clear position
        position.is_open = False
        
        # Step 10 — Log
        logger.info(f"DEMO SELL {position.direction}: {filled_shares} shares @ avg ${avg_exit_price:.4f}")
        logger.info(f"  Entry: ${position.entry_price:.4f} → Exit: ${avg_exit_price:.4f}")
        logger.info(f"  Net P&L: ${net_pnl:.2f} ({net_pnl_pct:.2%})")
        logger.info(f"  Reason: {reason}")
        
        return closed
    
    def _execute_live_buy(
        self,
        decision: TradeDecision,
        session: SessionInfo,
        snapshot: MarketDataSnapshot
    ) -> Optional[Position]:
        """
        LIVE_EXEC_001: BUY Order — SDK Call.
        
        Places real order via Polymarket SDK.
        """
        if not self.client:
            logger.error("No SDK client available for LIVE mode")
            return None
        
        params = self._calculate_order_params(decision, session, snapshot)
        if not params:
            return None
        
        shares = params["shares"]
        limit_price = params["limit_price"]
        order_type = decision.order_type
        
        # Step 1 — Select token
        token_id = (
            session.up_token_id if decision.direction == "UP"
            else session.down_token_id
        )
        
        # Step 2 — Build order parameters
        dollar_amount = shares * limit_price
        
        order_options = {
            "tickSize": session.tick_size,
            "negRisk": session.neg_risk,
        }
        
        # Step 3 — Send order via SDK
        try:
            response = self.client.create_and_post_market_order(
                order_args={
                    "tokenID": token_id,
                    "price": limit_price,
                    "amount": dollar_amount,
                },
                options=order_options,
                orderType=order_type,
            )
        except Exception as e:
            logger.error(f"LIVE BUY failed with exception: {e}")
            return None
        
        # Step 4 — Process response
        if not response.get("success"):
            error = response.get("errorMsg", "Unknown error")
            logger.error(f"LIVE BUY failed: {error}")
            return None
        
        order_id = response.get("orderID")
        status = response.get("status")
        
        logger.info(f"LIVE BUY {order_type} order placed: {order_id}, status={status}")
        
        # Step 5 — Create preliminary position
        max_hold_until = None
        if decision.max_hold_seconds:
            max_hold_until = datetime.utcnow() + timedelta(
                seconds=decision.max_hold_seconds
            )
        
        position = Position(
            direction=decision.direction,
            token_id=token_id,
            condition_id=session.condition_id,
            entry_price=limit_price,
            entry_size=shares,
            entry_cost=shares * limit_price,
            entry_fee=estimate_fee(limit_price, shares),
            entry_time=datetime.utcnow(),
            entry_order_id=order_id,
            current_price=limit_price,
            unrealized_pnl=0.0,
            take_profit_price=decision.take_profit_price,
            stop_loss_price=decision.stop_loss_price,
            max_hold_until=max_hold_until,
            is_open=True,
            _pending_confirmation=True,
        )
        
        return position
    
    def _execute_live_sell(
        self,
        position: Position,
        reason: str,
        session: SessionInfo,
        snapshot: MarketDataSnapshot
    ) -> bool:
        """
        LIVE_EXEC_002: SELL Order — SDK Call.
        
        Places real sell order via SDK.
        Returns True if order submitted successfully.
        """
        if not self.client:
            logger.error("No SDK client available for LIVE mode")
            return False
        
        # Step 2 — Calculate sell limit price
        if position.direction == "UP":
            best_bid = snapshot.up_best_bid or 0.01
        else:
            best_bid = snapshot.down_best_bid or 0.01
        
        if reason == "force_exit":
            sell_limit_price = align_to_tick(
                best_bid * 0.90, session.tick_size, "SELL"
            )
            order_type = "FOK"
        elif reason == "stop_loss":
            sell_limit_price = align_to_tick(
                best_bid * 0.95, session.tick_size, "SELL"
            )
            order_type = "FOK"
        else:
            sell_limit_price = align_to_tick(
                best_bid - 0.01, session.tick_size, "SELL"
            )
            order_type = "FOK"
        
        # Ensure at least 1 tick
        sell_limit_price = max(sell_limit_price, float(session.tick_size))
        
        # Step 1 — Build sell order
        order_options = {
            "tickSize": session.tick_size,
            "negRisk": session.neg_risk,
        }
        
        # Step 3 — Send order
        try:
            response = self.client.create_and_post_market_order(
                order_args={
                    "tokenID": position.token_id,
                    "price": sell_limit_price,
                    "size": position.entry_size,
                },
                options=order_options,
                orderType=order_type,
            )
        except Exception as e:
            logger.error(f"LIVE SELL failed with exception: {e}")
            
            if reason == "force_exit":
                logger.critical("Force exit sell failed — attempting retry")
                return self._retry_force_exit_sell(
                    position, session, snapshot, best_bid
                )
            return False
        
        # Step 4 — Handle response
        if not response.get("success"):
            error = response.get("errorMsg", "Unknown error")
            logger.error(f"LIVE SELL failed: {error}")
            
            if reason == "force_exit":
                logger.critical("Force exit sell failed — attempting retry")
                return self._retry_force_exit_sell(
                    position, session, snapshot, best_bid
                )
            return False
        
        order_id = response.get("orderID")
        logger.info(f"LIVE SELL submitted: {order_id}, reason={reason}")
        
        return True
    
    def _retry_force_exit_sell(
        self,
        position: Position,
        session: SessionInfo,
        snapshot: MarketDataSnapshot,
        best_bid: float
    ) -> bool:
        """Retry force exit with more aggressive pricing."""
        retry_price = align_to_tick(best_bid * 0.80, session.tick_size, "SELL")
        retry_price = max(retry_price, float(session.tick_size))
        
        try:
            response = self.client.create_and_post_market_order(
                order_args={
                    "tokenID": position.token_id,
                    "price": retry_price,
                    "size": position.entry_size,
                },
                options={
                    "tickSize": session.tick_size,
                    "negRisk": session.neg_risk,
                },
                orderType="FAK",  # Accept partial fill
            )
            
            if response.get("success"):
                logger.warning(f"Force exit retry succeeded at ${retry_price:.4f}")
                return True
            else:
                logger.critical("FORCE EXIT RETRY FAILED — manual intervention needed")
                return False
        except Exception as e:
            logger.critical(f"Force exit retry exception: {e}")
            return False
    
    async def execute_decision(
        self,
        decision: TradeDecision,
        session: SessionInfo,
        snapshot: MarketDataSnapshot
    ) -> Optional[Union[Position, ClosedPosition]]:
        """
        Main entry point. Takes validated AI decision and executes it.
        
        Args:
            decision: Trade decision from AI
            session: Current session info
            snapshot: Market data snapshot
            
        Returns:
            Position (for BUY), ClosedPosition (for SELL), or None
        """
        if decision.action == "HOLD":
            return None
        
        if decision.action == "BUY":
            if not self._pre_trade_checks_buy(decision, session, snapshot):
                return None
            
            if self.mode == "demo":
                position = self._simulate_buy(decision, session, snapshot)
            else:
                position = self._execute_live_buy(decision, session, snapshot)
            
            if position:
                self.current_position = position
                # Start position monitoring
                self._position_monitor_task = asyncio.create_task(
                    self.position_monitor_loop(session, snapshot)
                )
            
            return position
        
        if decision.action == "SELL":
            if self.current_position is None:
                logger.warning("SELL decision but no position open")
                return None
            
            return await self._execute_sell_internal(
                self.current_position, "ai_sell", session, snapshot
            )
        
        return None
    
    async def _execute_sell_internal(
        self,
        position: Position,
        reason: str,
        session: SessionInfo,
        snapshot: MarketDataSnapshot
    ) -> Optional[ClosedPosition]:
        """Internal sell execution."""
        if self.mode == "demo":
            closed = self._simulate_sell(position, reason, session, snapshot)
        else:
            success = self._execute_live_sell(position, reason, session, snapshot)
            if not success:
                return None
            # In LIVE mode, wait for User WS confirmation to create ClosedPosition
            # For now, create a preliminary closed position
            # (In full implementation, this would be updated by WS handler)
            closed = self._create_preliminary_closed_position(position, reason)
        
        if closed:
            self.current_position = None
            self.closed_positions.append(closed)
            
            # Cancel position monitor task
            if self._position_monitor_task:
                self._position_monitor_task.cancel()
                self._position_monitor_task = None
        
        return closed
    
    def _create_preliminary_closed_position(
        self,
        position: Position,
        reason: str
    ) -> ClosedPosition:
        """Create preliminary closed position for LIVE mode (updated by WS later)."""
        exit_price = position.current_price
        exit_fee = estimate_fee(exit_price, position.entry_size)
        gross_revenue = exit_price * position.entry_size
        net_pnl = gross_revenue - position.entry_cost - position.entry_fee - exit_fee
        net_pnl_pct = net_pnl / position.entry_cost if position.entry_cost > 0 else 0
        
        return ClosedPosition(
            direction=position.direction,
            entry_price=position.entry_price,
            entry_size=position.entry_size,
            entry_cost=position.entry_cost,
            entry_fee=position.entry_fee,
            entry_time=position.entry_time,
            exit_price=exit_price,
            exit_size=position.entry_size,
            exit_revenue=gross_revenue,
            exit_fee=exit_fee,
            exit_time=datetime.utcnow(),
            exit_reason=reason,
            net_pnl=net_pnl,
            net_pnl_pct=net_pnl_pct,
            hold_duration_seconds=(
                datetime.utcnow() - position.entry_time
            ).total_seconds(),
            was_demo=False,
            condition_id=position.condition_id,
            token_id=position.token_id,
        )
    
    async def position_monitor_loop(
        self,
        session: SessionInfo,
        snapshot: MarketDataSnapshot
    ) -> None:
        """
        POSITION_MONITOR_001: Monitor Loop.
        
        Runs every 1 second while position is open.
        Checks exit conditions in priority order.
        """
        if not self.current_position:
            return
        
        position = self.current_position
        logger.info(f"Starting position monitor for {position.direction}")
        
        try:
            while position.is_open:
                await asyncio.sleep(1)
                
                # Update current price from order book
                if position.direction == "UP":
                    current_bid = snapshot.up_best_bid
                else:
                    current_bid = snapshot.down_best_bid
                
                if current_bid is None:
                    logger.warning("No bid available for position monitoring")
                    continue
                
                position.update_current_price(current_bid)
                
                # === EXIT CHECK PRIORITY ORDER ===
                
                # Priority 1: Force exit (HIGHEST)
                if session.is_force_exit_time:
                    logger.warning(
                        f"FORCE EXIT triggered — {session.time_remaining:.0f}s remaining"
                    )
                    await self._execute_sell_internal(
                        position, "force_exit", session, snapshot
                    )
                    break
                
                # Priority 2: Data critically stale
                if snapshot.is_data_critical_stale:
                    logger.warning("Data critically stale — exiting position for safety")
                    await self._execute_sell_internal(
                        position, "stale_data_exit", session, snapshot
                    )
                    break
                
                # Priority 3: Stop loss
                if (
                    position.stop_loss_price
                    and current_bid <= position.stop_loss_price
                ):
                    logger.info(
                        f"STOP LOSS hit: current ${current_bid:.4f} <= "
                        f"stop ${position.stop_loss_price:.4f}"
                    )
                    await self._execute_sell_internal(
                        position, "stop_loss", session, snapshot
                    )
                    break
                
                # Priority 4: Take profit
                if (
                    position.take_profit_price
                    and current_bid >= position.take_profit_price
                ):
                    logger.info(
                        f"TAKE PROFIT hit: current ${current_bid:.4f} >= "
                        f"target ${position.take_profit_price:.4f}"
                    )
                    await self._execute_sell_internal(
                        position, "take_profit", session, snapshot
                    )
                    break
                
                # Priority 5: Max hold time
                if (
                    position.max_hold_until
                    and datetime.utcnow() >= position.max_hold_until
                ):
                    logger.info(
                        f"MAX HOLD TIME reached: "
                        f"{position.hold_duration_seconds:.0f}s"
                    )
                    await self._execute_sell_internal(
                        position, "max_hold", session, snapshot
                    )
                    break
                
                # Log periodic status
                if int(position.hold_duration_seconds) % 10 == 0:
                    logger.info(
                        f"Position {position.direction}: "
                        f"entry ${position.entry_price:.4f} → "
                        f"current ${current_bid:.4f}, "
                        f"P&L ${position.unrealized_pnl:.2f} "
                        f"({position.unrealized_pnl_pct:.1%}), "
                        f"held {position.hold_duration_seconds:.0f}s"
                    )
        except asyncio.CancelledError:
            logger.info("Position monitor cancelled")
        except Exception as e:
            logger.error(f"Position monitor error: {e}")
    
    async def force_exit_position(
        self,
        session: SessionInfo,
        snapshot: MarketDataSnapshot
    ) -> Optional[ClosedPosition]:
        """
        FORCE_EXIT_001: Full Procedure.
        
        Emergency exit procedure. Called when time_remaining <= 20s.
        Must succeed — failure means potential total loss.
        """
        if self.current_position is None:
            return None
        
        position = self.current_position
        
        logger.critical("=== FORCE EXIT INITIATED ===")
        logger.info(f"Time remaining: {session.time_remaining:.0f}s")
        logger.info(f"Position: {position.direction} {position.entry_size} shares")
        
        attempt = 0
        max_attempts = 5
        price_multipliers = [0.95, 0.90, 0.80, 0.60, 0.01]
        
        while position.is_open and attempt < max_attempts:
            attempt += 1
            
            # Calculate increasingly aggressive exit price
            if position.direction == "UP":
                best_bid = snapshot.up_best_bid or 0.01
            else:
                best_bid = snapshot.down_best_bid or 0.01
            
            exit_price = align_to_tick(
                best_bid * price_multipliers[attempt - 1],
                session.tick_size,
                "SELL"
            )
            exit_price = max(exit_price, float(session.tick_size))
            
            logger.info(f"Force exit attempt {attempt}/{max_attempts} @ ${exit_price:.4f}")
            
            # Alternate between FOK and FAK
            order_type = "FOK" if attempt <= 2 else "FAK"
            
            if self.mode == "demo":
                closed = self._simulate_sell(position, "force_exit", session, snapshot)
                if closed:
                    position.is_open = False
                    logger.info("DEMO force exit successful")
                    self.current_position = None
                    self.closed_positions.append(closed)
                    return closed
            else:
                # Create temporary decision for live execution
                decision = TradeDecision(
                    action="SELL",
                    order_type=order_type,
                )
                success = self._execute_live_sell(
                    position, "force_exit", session, snapshot
                )
                if success:
                    logger.info(f"LIVE force exit order submitted")
                    await asyncio.sleep(1)
                    # Check if position was closed (would be done via WS in full impl)
                    position.is_open = False
                    closed = self._create_preliminary_closed_position(
                        position, "force_exit"
                    )
                    self.current_position = None
                    self.closed_positions.append(closed)
                    return closed
            
            if attempt < max_attempts:
                await asyncio.sleep(0.5)
        
        if position.is_open:
            logger.critical("=== FORCE EXIT FAILED AFTER ALL ATTEMPTS ===")
            logger.critical(f"Position still open: {position.entry_size} shares")
            logger.critical("Manual intervention required!")
            
            if self.mode == "live" and self.client:
                try:
                    self.client.cancel_market_orders(market=session.condition_id)
                    logger.info("Cancelled all orders for this market")
                except Exception as e:
                    logger.critical(f"Cancel all failed: {e}")
        else:
            # Position appears closed, verify in LIVE mode
            if self.mode == "live":
                verified = await self.verify_position_closed(session)
                if not verified:
                    logger.critical("Position closed but tokens still held!")
        
        return None
    
    async def cancel_all_session_orders(self, session: SessionInfo) -> None:
        """
        ORDER_CANCEL_001: Cancel All Open Orders for Session.

        Called during CLOSING state and before force exit.
        """
        if self.mode == "demo":
            logger.info("DEMO: No real orders to cancel")
            return

        if not self.client:
            logger.error("No client available for order cancellation")
            return

        try:
            response = self.client.cancel_market_orders(market=session.condition_id)
            logger.info(f"Cancelled all orders for market {session.condition_id}")
        except Exception as e:
            logger.error(f"Failed to cancel market orders: {e}")

            # Fallback: cancel all orders globally
            try:
                response = self.client.cancel_all()
                logger.info("Cancelled ALL open orders (global cancel)")
            except Exception as e2:
                logger.critical(f"Global cancel also failed: {e2}")

    async def cancel_order(self, order_id: str) -> bool:
        """
        ORDER_CANCEL_002: Cancel Specific Order.

        Args:
            order_id: ID of the order to cancel

        Returns:
            True if cancellation succeeded, False otherwise
        """
        if self.mode == "demo":
            logger.info(f"DEMO: Simulated cancel of order {order_id}")
            return True

        if not self.client:
            logger.error("No client available for order cancellation")
            return False

        try:
            response = self.client.cancel(order_id)
            logger.info(f"Cancelled order {order_id}")
            return True
        except Exception as e:
            logger.error(f"Failed to cancel order {order_id}: {e}")
            return False

    async def verify_position_closed(self, session: SessionInfo) -> bool:
        """
        FORCE_EXIT_002: Post-Exit Verification (LIVE mode).

        Verifies that all conditional tokens have been sold after force exit.
        Called after force exit attempts to confirm position is truly closed.

        Args:
            session: Current session info

        Returns:
            True if no tokens are held, False if still holding tokens
        """
        if self.mode == "demo":
            # In demo mode, we trust our internal state
            return self.current_position is None or not self.current_position.is_open

        if not self.client:
            logger.error("No client available for balance verification")
            return False

        # Wait for settlement
        await asyncio.sleep(2)

        tokens_held = False

        # Check both token types
        for token_id in [session.up_token_id, session.down_token_id]:
            try:
                balance = self.client.get_balance_allowance(
                    params={"asset_type": "CONDITIONAL", "token_id": token_id}
                )
                token_balance = float(balance.get("balance", 0))

                if token_balance > 0:
                    logger.critical(f"Still holding {token_balance} of token {token_id}!")
                    tokens_held = True
                else:
                    logger.info(f"Verified zero balance for token {token_id}")
            except Exception as e:
                logger.error(f"Failed to check balance for token {token_id}: {e}")
                # Assume worst case
                tokens_held = True

        if tokens_held:
            logger.critical("TOKENS STILL HELD AT SESSION END")
            logger.critical("Outcome depends on resolution — possible total loss")

        return not tokens_held
    
    def get_session_pnl(self) -> float:
        """Sum of all closed position P&Ls in current session."""
        return sum(cp.net_pnl for cp in self.closed_positions)
    
    def reset_for_new_session(self) -> None:
        """Called when transitioning to a new session."""
        self.closed_positions = []
        self.current_position = None
        if self._position_monitor_task:
            self._position_monitor_task.cancel()
            self._position_monitor_task = None
