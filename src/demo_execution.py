"""
Demo (Paper Trading) Execution Engine for Polymarket BTC 5M Trading Bot.

This module implements PART 8 of the project specification:
- VirtualBalanceManager: tracks virtual USDC balance
- FillSimulator: simulates fills against real order book
- DemoExecutionEngine: complete demo execution pipeline

Demo mode uses real market data with simulated fills - no actual money at risk.
"""

import logging
import math
from datetime import datetime
from typing import Optional, Tuple
from uuid import uuid4

from .models import (
    Position,
    ClosedPosition,
    TradeDecision,
    SessionInfo,
    OrderBookLevel,
    SimulatedFill,
    FillLevel,
    BalanceHistoryEntry,
)


logger = logging.getLogger(__name__)


# ==============================================================================
# Virtual Balance Manager
# ==============================================================================

class VirtualBalanceManager:
    """
    Tracks virtual USDC balance for demo mode.
    Mimics real balance behavior including reservations.
    
    Implementation: VIRTUAL_BALANCE_001 from PART 8 spec
    """
    
    def __init__(self, starting_balance: float):
        self.starting_balance = starting_balance
        self.current_balance = starting_balance
        self.reserved_balance = 0.0  # Reserved for open orders/positions
        self.total_fees_paid = 0.0
        self.total_deposits = starting_balance
        self.total_withdrawals = 0.0
        
        # History for reporting
        self.balance_history: list[BalanceHistoryEntry] = [
            BalanceHistoryEntry(
                timestamp=datetime.utcnow(),
                balance=starting_balance,
                reason="initial_deposit"
            )
        ]
    
    @property
    def available_balance(self) -> float:
        """Balance available for new trades (not reserved)."""
        return self.current_balance - self.reserved_balance
    
    def reserve(self, amount: float, reason: str) -> bool:
        """
        Reserve balance for a pending order/position.
        
        Returns True if reservation successful, False if insufficient balance.
        """
        if amount > self.available_balance:
            logger.warning(
                f"Cannot reserve ${amount:.2f} — only ${self.available_balance:.2f} available"
            )
            return False
        
        self.reserved_balance += amount
        logger.debug(
            f"Reserved ${amount:.2f} for {reason}. "
            f"Available: ${self.available_balance:.2f}"
        )
        return True
    
    def release_reservation(self, amount: float, reason: str) -> None:
        """Release previously reserved balance."""
        self.reserved_balance = max(0, self.reserved_balance - amount)
        logger.debug(
            f"Released ${amount:.2f} reservation ({reason}). "
            f"Available: ${self.available_balance:.2f}"
        )
    
    def debit(self, amount: float, reason: str) -> None:
        """
        Deduct from balance (buying tokens).
        Should be called AFTER reservation is released.
        """
        self.current_balance -= amount
        self.balance_history.append(
            BalanceHistoryEntry(
                timestamp=datetime.utcnow(),
                balance=self.current_balance,
                reason=f"debit: {reason}"
            )
        )
        logger.info(
            f"Debited ${amount:.2f} ({reason}). "
            f"Balance: ${self.current_balance:.2f}"
        )
    
    def credit(self, amount: float, reason: str) -> None:
        """
        Add to balance (selling tokens, receiving proceeds).
        """
        self.current_balance += amount
        self.balance_history.append(
            BalanceHistoryEntry(
                timestamp=datetime.utcnow(),
                balance=self.current_balance,
                reason=f"credit: {reason}"
            )
        )
        logger.info(
            f"Credited ${amount:.2f} ({reason}). "
            f"Balance: ${self.current_balance:.2f}"
        )
    
    def record_fee(self, fee: float) -> None:
        """Track fees separately for reporting."""
        self.total_fees_paid += fee
    
    def get_summary(self) -> dict:
        """Get current balance summary for reporting."""
        return {
            "starting_balance": self.starting_balance,
            "current_balance": self.current_balance,
            "available_balance": self.available_balance,
            "reserved_balance": self.reserved_balance,
            "total_pnl": self.current_balance - self.starting_balance,
            "total_pnl_pct": (
                (self.current_balance - self.starting_balance) / self.starting_balance
                if self.starting_balance > 0 else 0
            ),
            "total_fees_paid": self.total_fees_paid,
            "balance_history_count": len(self.balance_history)
        }


# ==============================================================================
# Fill Simulator
# ==============================================================================

class FillSimulator:
    """
    Simulates order fills using real-time order book data.
    Provides realistic fill prices, slippage, and partial fill handling.
    
    Implementation: FILL_SIMULATOR_001 from PART 8 spec
    """
    
    def simulate_buy(
        self,
        token_id: str,
        direction: str,
        desired_shares: float,
        limit_price: float,
        order_type: str,
        snapshot,  # MarketDataSnapshot with up_asks, down_asks, up_best_ask, down_best_ask
    ) -> Optional[SimulatedFill]:
        """
        Simulate a BUY order against the real ask side of the order book.
        
        Args:
            token_id: Token ID being bought
            direction: "UP" or "DOWN"
            desired_shares: Number of shares to buy
            limit_price: Maximum price willing to pay
            order_type: "FOK" or "FAK"
            snapshot: MarketDataSnapshot with order book data
        
        Returns:
            SimulatedFill if order would fill, None if rejected
        """
        # Get real order book asks from snapshot
        if direction == "UP":
            asks = snapshot.up_asks if hasattr(snapshot, 'up_asks') else []
            best_ask = snapshot.up_best_ask
        else:
            asks = snapshot.down_asks if hasattr(snapshot, 'down_asks') else []
            best_ask = snapshot.down_best_ask
        
        if not asks:
            logger.debug(f"DEMO: No asks available for {direction} token — BUY rejected")
            return None
        
        # Walk through ask levels, simulating fills
        filled_shares = 0.0
        total_cost = 0.0
        fill_levels = []
        
        for level in asks:
            if level.price > limit_price:
                break  # Exceeded our price limit
            
            available_at_level = level.size
            needed = desired_shares - filled_shares
            fill_at_level = min(available_at_level, needed)
            
            filled_shares += fill_at_level
            total_cost += fill_at_level * level.price
            fill_levels.append(FillLevel(
                price=level.price,
                size=fill_at_level,
                cumulative_shares=filled_shares
            ))
            
            if filled_shares >= desired_shares:
                break
        
        # Apply order type rules
        if order_type == "FOK":
            if filled_shares < desired_shares:
                logger.debug(
                    f"DEMO: FOK BUY rejected — only {filled_shares:.2f}/{desired_shares:.2f} "
                    f"shares available within limit"
                )
                return None
        elif order_type == "FAK":
            if filled_shares == 0:
                logger.debug(f"DEMO: FAK BUY rejected — no fills available within limit")
                return None
        
        if filled_shares == 0:
            return None
        
        # Calculate results
        avg_fill_price = total_cost / filled_shares
        slippage = avg_fill_price - best_ask  # vs best ask
        fee = self._calculate_fee(avg_fill_price, filled_shares)
        
        fill = SimulatedFill(
            direction=direction,
            side="BUY",
            requested_shares=desired_shares,
            filled_shares=filled_shares,
            avg_fill_price=avg_fill_price,
            total_cost=total_cost,
            fee=fee,
            slippage=slippage,
            fill_levels=fill_levels,
            best_price_at_time=best_ask,
            limit_price=limit_price,
            order_type=order_type,
            timestamp=datetime.utcnow(),
            was_partial=(filled_shares < desired_shares)
        )
        
        logger.info(
            f"DEMO BUY {direction}: {filled_shares:.2f} shares @ avg ${avg_fill_price:.4f} "
            f"(best ask was ${best_ask:.4f}, slippage ${slippage:.4f}, fee ${fee:.4f})"
        )
        
        return fill
    
    def simulate_sell(
        self,
        token_id: str,
        direction: str,
        shares_to_sell: float,
        limit_price: float,
        order_type: str,
        snapshot,  # MarketDataSnapshot with up_bids, down_bids, up_best_bid, down_best_bid
    ) -> Optional[SimulatedFill]:
        """
        Simulate a SELL order against the real bid side of the order book.
        
        Args:
            token_id: Token ID being sold
            direction: "UP" or "DOWN"
            shares_to_sell: Number of shares to sell
            limit_price: Minimum price willing to accept
            order_type: "FOK" or "FAK"
            snapshot: MarketDataSnapshot with order book data
        
        Returns:
            SimulatedFill if order would fill, None if rejected
        """
        # Get real order book bids from snapshot
        if direction == "UP":
            bids = snapshot.up_bids if hasattr(snapshot, 'up_bids') else []
            best_bid = snapshot.up_best_bid
        else:
            bids = snapshot.down_bids if hasattr(snapshot, 'down_bids') else []
            best_bid = snapshot.down_best_bid
        
        if not bids:
            logger.debug(f"DEMO: No bids available for {direction} token — SELL rejected")
            return None
        
        # Walk through bid levels
        filled_shares = 0.0
        total_revenue = 0.0
        fill_levels = []
        
        for level in bids:
            if level.price < limit_price:
                break  # Below our minimum acceptable price
            
            available_at_level = level.size
            needed = shares_to_sell - filled_shares
            fill_at_level = min(available_at_level, needed)
            
            filled_shares += fill_at_level
            total_revenue += fill_at_level * level.price
            fill_levels.append(FillLevel(
                price=level.price,
                size=fill_at_level,
                cumulative_shares=filled_shares
            ))
            
            if filled_shares >= shares_to_sell:
                break
        
        # Apply order type rules
        if order_type == "FOK":
            if filled_shares < shares_to_sell:
                logger.debug(
                    f"DEMO: FOK SELL rejected — only {filled_shares:.2f}/{shares_to_sell:.2f} "
                    f"shares fillable"
                )
                return None
        elif order_type == "FAK":
            if filled_shares == 0:
                logger.debug(f"DEMO: FAK SELL rejected — no bids available")
                return None
        
        if filled_shares == 0:
            return None
        
        avg_fill_price = total_revenue / filled_shares
        slippage = best_bid - avg_fill_price  # vs best bid
        fee = self._calculate_fee(avg_fill_price, filled_shares)
        
        fill = SimulatedFill(
            direction=direction,
            side="SELL",
            requested_shares=shares_to_sell,
            filled_shares=filled_shares,
            avg_fill_price=avg_fill_price,
            total_cost=total_revenue,  # revenue for sells
            fee=fee,
            slippage=slippage,
            fill_levels=fill_levels,
            best_price_at_time=best_bid,
            limit_price=limit_price,
            order_type=order_type,
            timestamp=datetime.utcnow(),
            was_partial=(filled_shares < shares_to_sell)
        )
        
        logger.info(
            f"DEMO SELL {direction}: {filled_shares:.2f} shares @ avg ${avg_fill_price:.4f} "
            f"(best bid was ${best_bid:.4f}, slippage ${slippage:.4f}, fee ${fee:.4f})"
        )
        
        return fill
    
    def _calculate_fee(self, price: float, shares: float) -> float:
        """
        Polymarket crypto fee: C * p * 0.25 * (p * (1-p))^2
        
        Args:
            price: Token price
            shares: Number of shares
        
        Returns:
            Fee amount in USDC, rounded to 4 decimals
        """
        if price <= 0 or price >= 1:
            return 0.0
        fee = shares * price * 0.25 * (price * (1 - price)) ** 2
        return round(fee, 4)


# ==============================================================================
# Demo Execution Engine
# ==============================================================================

class DemoExecutionEngine:
    """
    Demo mode execution engine. Uses real market data with simulated fills.
    Drop-in replacement for LiveExecutionEngine.
    
    Implementation: DEMO_ENGINE_001 from PART 8 spec
    """
    
    def __init__(self, config):
        """
        Initialize demo execution engine.
        
        Args:
            config: BotConfig instance with starting_balance
        """
        self.config = config
        self.balance_manager = VirtualBalanceManager(config.starting_balance)
        self.fill_simulator = FillSimulator()
        self.current_position: Optional[Position] = None
        self.closed_positions: list[ClosedPosition] = []
        self.session_closed_positions: list[ClosedPosition] = []
        self.all_simulated_fills: list[SimulatedFill] = []
        
        logger.info(
            f"Demo Execution Engine initialized with ${config.starting_balance:.2f} "
            f"starting balance"
        )
    
    @property
    def available_balance(self) -> float:
        """Get available balance for new trades."""
        return self.balance_manager.available_balance
    
    @property
    def has_position(self) -> bool:
        """Check if there's an open position."""
        return self.current_position is not None and self.current_position.is_open
    
    def align_to_tick(self, price: float, tick_size, side: str) -> float:
        """
        Align price to valid tick increment.
        
        For BUY: round UP to nearest tick
        For SELL: round DOWN to nearest tick
        
        Args:
            price: Price to align
            tick_size: Tick size (can be str or float)
            side: "BUY" or "SELL"
        
        Returns:
            Aligned price
        """
        # Handle both float and string tick_size
        if isinstance(tick_size, float):
            tick_size_str = str(tick_size)
        else:
            tick_size_str = tick_size
        
        tick = float(tick_size_str)
        decimals = len(tick_size_str.split('.')[-1]) if '.' in tick_size_str else 0
        
        if side == "BUY":
            aligned = math.ceil(price / tick) * tick
        else:
            aligned = math.floor(price / tick) * tick
        
        return round(aligned, decimals)
    
    async def execute_buy(
        self,
        decision: TradeDecision,
        session: SessionInfo,
        snapshot,  # MarketDataSnapshot
    ) -> Optional[Position]:
        """
        Execute a BUY decision in demo mode.
        
        Args:
            decision: Trade decision from AI
            session: Current session info
            snapshot: Market data snapshot with order books
        
        Returns:
            Position if successful, None otherwise
        """
        # Calculate order parameters
        if decision.direction == "UP":
            token_id = session.up_token_id
            best_ask = snapshot.up_best_ask
        else:
            token_id = session.down_token_id
            best_ask = snapshot.down_best_ask
        
        if best_ask is None:
            logger.warning("DEMO BUY failed: no ask price available")
            return None
        
        # Calculate share count
        dollar_amount = self.available_balance * decision.size_pct
        desired_shares = math.floor(dollar_amount / best_ask)
        
        if desired_shares < session.min_order_size:
            logger.warning(
                f"DEMO BUY failed: {desired_shares} shares below minimum "
                f"{session.min_order_size}"
            )
            return None
        
        # Calculate limit price with slippage tolerance
        slippage_tolerance = getattr(self.config, 'slippage_tolerance', 0.02)
        limit_price = best_ask + slippage_tolerance
        limit_price = self.align_to_tick(limit_price, session.tick_size, "BUY")
        
        # Simulate fill - pass entire snapshot as per spec
        fill = self.fill_simulator.simulate_buy(
            token_id=token_id,
            direction=decision.direction,
            desired_shares=desired_shares,
            limit_price=limit_price,
            order_type=decision.order_type,
            snapshot=snapshot,
        )
        
        if fill is None:
            logger.info("DEMO BUY: fill simulation returned no fill")
            return None
        
        self.all_simulated_fills.append(fill)
        
        # Update virtual balance
        total_debit = fill.total_cost + fill.fee
        self.balance_manager.debit(
            total_debit,
            f"BUY {fill.direction} {fill.filled_shares} shares"
        )
        self.balance_manager.record_fee(fill.fee)
        
        # Create position
        from datetime import timedelta
        max_hold_until = None
        if decision.max_hold_seconds:
            max_hold_until = datetime.utcnow() + timedelta(
                seconds=decision.max_hold_seconds
            )
        
        self.current_position = Position(
            direction=decision.direction,
            token_id=token_id,
            condition_id=session.condition_id,
            entry_price=fill.avg_fill_price,
            entry_size=fill.filled_shares,
            entry_cost=fill.total_cost,
            entry_fee=fill.fee,
            entry_time=fill.timestamp,
            entry_order_id=f"DEMO-{uuid4().hex[:12]}",
            current_price=fill.avg_fill_price,
            unrealized_pnl=0.0,
            take_profit_price=decision.take_profit_price,
            stop_loss_price=decision.stop_loss_price,
            max_hold_until=max_hold_until,
            is_open=True
        )
        
        logger.info(
            f"DEMO POSITION OPENED: {decision.direction} "
            f"{fill.filled_shares} shares @ ${fill.avg_fill_price:.4f} "
            f"(cost ${total_debit:.2f}, fee ${fill.fee:.4f})"
        )
        
        return self.current_position
    
    async def execute_sell(
        self,
        reason: str,
        session: SessionInfo,
        snapshot,  # MarketDataSnapshot
    ) -> Optional[ClosedPosition]:
        """
        Execute a SELL (close position) in demo mode.
        
        Args:
            reason: Exit reason ("take_profit", "stop_loss", "force_exit", etc.)
            session: Current session info
            snapshot: Market data snapshot with order books
        
        Returns:
            ClosedPosition if successful, None otherwise
        """
        if self.current_position is None:
            logger.warning("DEMO SELL called but no position open")
            return None
        
        position = self.current_position
        
        # Get current bid side for limit price calculation
        if position.direction == "UP":
            best_bid = snapshot.up_best_bid
        else:
            best_bid = snapshot.down_best_bid
        
        if best_bid is None:
            logger.warning("DEMO SELL: no bid price available")
            if reason == "force_exit":
                # In force exit, simulate worst-case scenario
                best_bid = 0.01
                logger.critical("DEMO force exit with no bids — simulating at $0.01")
            else:
                return None
        
        # Calculate sell limit price
        if reason == "force_exit":
            limit_price = self.align_to_tick(best_bid * 0.80, session.tick_size, "SELL")
        elif reason == "stop_loss":
            limit_price = self.align_to_tick(best_bid * 0.90, session.tick_size, "SELL")
        else:
            limit_price = self.align_to_tick(best_bid - 0.01, session.tick_size, "SELL")
        
        limit_price = max(limit_price, float(session.tick_size))
        
        # Choose order type based on urgency
        order_type = "FOK" if reason in ["force_exit", "stop_loss"] else "FOK"
        
        # Simulate fill - pass entire snapshot as per spec
        fill = self.fill_simulator.simulate_sell(
            token_id=position.token_id,
            direction=position.direction,
            shares_to_sell=position.entry_size,
            limit_price=limit_price,
            order_type=order_type,
            snapshot=snapshot,
        )
        
        if fill is None:
            if reason == "force_exit":
                # Force exit MUST succeed in demo — simulate at worst price
                logger.warning(
                    "DEMO force exit FOK failed — simulating FAK at minimum price"
                )
                fill = self.fill_simulator.simulate_sell(
                    token_id=position.token_id,
                    direction=position.direction,
                    shares_to_sell=position.entry_size,
                    limit_price=float(session.tick_size),
                    order_type="FAK",
                    snapshot=snapshot,
                )
                
                if fill is None:
                    # Even FAK failed — simulate complete loss
                    logger.critical("DEMO: No bids at all — simulating complete position loss")
                    fill = SimulatedFill(
                        direction=position.direction,
                        side="SELL",
                        requested_shares=position.entry_size,
                        filled_shares=position.entry_size,
                        avg_fill_price=0.01,
                        total_cost=position.entry_size * 0.01,
                        fee=0.0,
                        slippage=0.0,
                        fill_levels=[],
                        best_price_at_time=0.01,
                        limit_price=0.01,
                        order_type="SIMULATED_LOSS",
                        timestamp=datetime.utcnow(),
                        was_partial=False
                    )
            else:
                logger.info(f"DEMO SELL failed: no fill for {reason}")
                return None
        
        self.all_simulated_fills.append(fill)
        
        # Calculate P&L
        gross_revenue = fill.total_cost  # For SELL, total_cost = revenue
        exit_fee = fill.fee
        
        # Handle partial fills
        if fill.filled_shares < position.entry_size:
            # Proportional entry cost for the filled portion
            fill_ratio = fill.filled_shares / position.entry_size
            proportional_entry_cost = position.entry_cost * fill_ratio
            proportional_entry_fee = position.entry_fee * fill_ratio
            
            # Remaining shares are lost (in force_exit scenario)
            remaining_shares = position.entry_size - fill.filled_shares
            remaining_loss = (
                position.entry_cost * (1 - fill_ratio) +
                position.entry_fee * (1 - fill_ratio)
            )
            
            logger.warning(
                f"DEMO partial fill: {fill.filled_shares}/{position.entry_size} shares, "
                f"remaining loss: ${remaining_loss:.2f}"
            )
        else:
            proportional_entry_cost = position.entry_cost
            proportional_entry_fee = position.entry_fee
            remaining_loss = 0
        
        net_pnl = (
            gross_revenue - proportional_entry_cost - proportional_entry_fee -
            exit_fee - remaining_loss
        )
        net_pnl_pct = net_pnl / position.entry_cost if position.entry_cost > 0 else 0
        
        # Create closed position record
        closed = ClosedPosition(
            direction=position.direction,
            entry_price=position.entry_price,
            entry_size=position.entry_size,
            entry_cost=position.entry_cost,
            entry_fee=position.entry_fee,
            entry_time=position.entry_time,
            exit_price=fill.avg_fill_price,
            exit_size=fill.filled_shares,
            exit_revenue=gross_revenue,
            exit_fee=exit_fee,
            exit_time=fill.timestamp,
            exit_reason=reason,
            net_pnl=net_pnl,
            net_pnl_pct=net_pnl_pct,
            hold_duration_seconds=(fill.timestamp - position.entry_time).total_seconds(),
            was_demo=True,
            condition_id=position.condition_id,
            token_id=position.token_id,
        )
        
        # Update virtual balance
        self.balance_manager.credit(
            gross_revenue - exit_fee,
            f"SELL {position.direction} {fill.filled_shares} shares"
        )
        self.balance_manager.record_fee(exit_fee)
        
        # Clear position
        self.current_position.is_open = False
        self.current_position = None
        
        # Record closed position
        self.closed_positions.append(closed)
        self.session_closed_positions.append(closed)
        
        logger.info(
            f"DEMO POSITION CLOSED: {position.direction} "
            f"{fill.filled_shares} shares @ ${fill.avg_fill_price:.4f} "
            f"| Entry: ${position.entry_price:.4f} → Exit: ${fill.avg_fill_price:.4f} "
            f"| Net P&L: ${net_pnl:.4f} ({net_pnl_pct:.2%}) "
            f"| Reason: {reason}"
        )
        
        return closed
    
    def reset_for_new_session(self) -> None:
        """Reset session-specific tracking for new session."""
        self.session_closed_positions = []
        self.current_position = None
        logger.debug("Demo engine reset for new session")
    
    @property
    def session_pnl(self) -> float:
        """Calculate cumulative P&L for current session."""
        return sum(cp.net_pnl for cp in self.session_closed_positions)
    
    @property
    def total_pnl(self) -> float:
        """Calculate total P&L across all sessions."""
        return sum(cp.net_pnl for cp in self.closed_positions)
    
    def get_balance_summary(self) -> dict:
        """Get balance summary from balance manager."""
        return self.balance_manager.get_summary()
