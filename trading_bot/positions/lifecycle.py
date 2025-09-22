"""
Position Lifecycle Management (Level 3)

This module handles the complete lifecycle of delta-neutral positions:
- Opening positions with optimal sizing
- Closing positions (graceful and emergency)
- Getting current position status

Leverages Level 2 atomic operations for all exchange interactions.
"""

import time
from typing import Optional, List
from src.utils.logger import get_logger
from src.atomic import helpers, orders, transfers
from src.models.atomic_models import (
    PositionState, PositionOperationResult, OrderParams,
    DeltaMetrics, TransferPlan, OrderResult, TransferResult, PositionSizingResult
)

logger = get_logger(__name__)


def get_position_status(asset: str, delta_threshold_pct: float = 0.1) -> PositionState:
    """
    Get current position state for an asset.

    Args:
        asset: Trading asset (e.g., "HYPE")
        delta_threshold_pct: Delta neutrality threshold percentage (default 0.1%)

    Returns:
        PositionState with current position details
    """
    try:
        # Get current positions
        spot_position = helpers.get_spot_position(asset)
        perp_position = helpers.get_perp_position(asset)
        current_price = helpers.get_current_price(asset)

        # Calculate position values
        spot_value_usd = abs(spot_position) * current_price
        perp_value_usd = abs(perp_position.size) * current_price

        # Calculate delta metrics
        delta_abs = abs(spot_value_usd - perp_value_usd)
        delta_pct = (delta_abs / max(spot_value_usd, perp_value_usd, 1)) * 100 if (spot_value_usd > 0 or perp_value_usd > 0) else 0

        # Determine if delta neutral (within configured threshold)
        is_delta_neutral = delta_pct <= delta_threshold_pct

        return PositionState(
            asset=asset,
            spot_size=spot_position,
            perp_size=perp_position.size,
            spot_entry_price=0.0,  # Would need to get from state persistence
            perp_entry_price=perp_position.entry_price if perp_position.size != 0 else 0.0,
            spot_value_usd=spot_value_usd,
            perp_value_usd=perp_value_usd,
            delta_pct=delta_pct,
            delta_abs=delta_abs,
            is_delta_neutral=is_delta_neutral,
            opened_at=0,  # Would need to get from state persistence
            last_rebalance_at=0
        )

    except Exception as e:
        logger.error(f"Failed to get position status for {asset}: {e}")
        return PositionState(
            asset=asset,
            spot_size=0.0,
            perp_size=0.0,
            is_delta_neutral=True  # No position = neutral
        )


def open_delta_neutral_position(
    asset: str,
    target_usd: float,
    leverage: Optional[int] = None,
    delta_threshold_pct: float = 0.1,
    min_order_usd: float = 10.0,
    telegram=None
) -> PositionOperationResult:
    """
    Open a delta-neutral position with proper business logic validation.
    
    Business Logic:
    1. Validate position doesn't already exist
    2. Calculate spot and perp sizes 
    3. Plan and execute wallet transfers
    4. Delegate to order execution layer for strategic placement
    
    Order Execution (handled by atomic/orders.py):
    - Strategic pricing: spot@ask, perp@bid
    - Active monitoring with fill thresholds
    - Graduated fallback handling
    
    Args:
        asset: Trading asset (e.g., "HYPE")
        target_usd: Target position size in USD
        leverage: Leverage multiplier (uses API max if None)
        delta_threshold_pct: Delta neutrality threshold (default 0.1%)
        min_order_usd: Minimum order size validation
        telegram: Optional Telegram notifier
        
    Returns:
        PositionOperationResult with operation details
    """
    start_time = time.time() * 1000
    
    try:
        # Use configured leverage if not provided
        if leverage is None:
            from src.utils.config import ConfigManager
            config = ConfigManager(asset)
            leverage = config.get_value('trading.leverage', 3)
            logger.debug(f"Using configured leverage={leverage}x from settings for {asset}")
            
        logger.info(f"\ud83c\udf3f Ultra-simple DN entry: {asset} ${target_usd:.2f} @ {leverage}x leverage")

        # Check if we already have a position (ignore tiny positions < 0.1 tokens)
        current_state = get_position_status(asset)
        if abs(current_state.spot_size) >= 0.1 or abs(current_state.perp_size) >= 0.1:
            return PositionOperationResult(
                success=False,
                error=f"Position already exists: spot={current_state.spot_size:.4f}, perp={current_state.perp_size:.4f}"
            )

        # Get current price and calculate sizes
        current_price = helpers.get_current_price(asset)
        spot_size = target_usd / current_price
        perp_size = spot_size  # Equal sizes for delta neutral

        # Validate minimum order sizes
        if target_usd < min_order_usd:
            return PositionOperationResult(
                success=False,
                error=f"Position size ${target_usd:.2f} below ${min_order_usd} minimum"
            )

        # Check balances and plan transfers if needed
        spot_balance = helpers.get_spot_available_balance("USDC")
        perp_balance = helpers.get_perp_balance()

        required_transfers = []
        spot_cost = target_usd
        perp_margin_required = target_usd / leverage  # Leverage-based margin requirement

        # Plan transfers if needed
        if spot_balance < spot_cost:
            needed = spot_cost - spot_balance
            if perp_balance >= needed:
                required_transfers.append(TransferPlan(
                    from_wallet="perp",
                    to_wallet="spot",
                    amount=needed,
                    asset="USDC",
                    priority=1,
                    reason=f"Fund spot purchase of ${spot_cost:.2f}"
                ))
            else:
                return PositionOperationResult(
                    success=False,
                    error=f"Insufficient funds: need ${spot_cost:.2f} for spot, have ${spot_balance:.2f}"
                )

        if perp_balance < perp_margin_required:
            needed = perp_margin_required - perp_balance
            remaining_spot = spot_balance - spot_cost if spot_balance >= spot_cost else 0
            if remaining_spot >= needed:
                required_transfers.append(TransferPlan(
                    from_wallet="spot",
                    to_wallet="perp",
                    amount=needed,
                    asset="USDC",
                    priority=2,
                    reason=f"Fund perp margin of ${perp_margin_required:.2f}"
                ))
            else:
                return PositionOperationResult(
                    success=False,
                    error=f"Insufficient funds: need ${perp_margin_required:.2f} for perp margin, have ${perp_balance:.2f}"
                )

        # Execute transfers if needed
        executed_transfers = []
        if required_transfers:
            logger.info(f"Executing {len(required_transfers)} required transfers")
            transfer_results = transfers.execute_transfer_sequence(required_transfers)
            executed_transfers = transfer_results

            # Check if all transfers succeeded
            failed_transfers = [t for t in transfer_results if not t.success]
            if failed_transfers:
                return PositionOperationResult(
                    success=False,
                    transfers_executed=executed_transfers,
                    error=f"Transfer failures: {[t.error for t in failed_transfers]}"
                )

        # Create order parameters (pricing handled by order execution layer)
        spot_order = OrderParams(
            asset=asset,
            side="buy",
            size=spot_size,
            price=None  # Strategic pricing handled by order execution layer
        )

        perp_order = OrderParams(
            asset=asset,
            side="sell",  # Short perp for delta neutral
            size=perp_size,
            price=None,  # Strategic pricing handled by order execution layer
            leverage=leverage
        )

        # Execute coordinated orders (strategic pricing and monitoring handled by order execution layer)
        logger.info(f"Executing coordinated orders: spot buy {spot_size:.4f}, perp sell {perp_size:.4f} @ strategic prices")
        coord_result = orders.create_coordinated_orders(spot_order, perp_order)

        if not coord_result.success:
            return PositionOperationResult(
                success=False,
                transfers_executed=executed_transfers,
                error=f"Coordinated order failure: {coord_result.error}"
            )

        # Get final position state
        final_state = get_position_status(asset, delta_threshold_pct)

        # Calculate delta metrics
        delta_metrics = DeltaMetrics(
            asset=asset,
            spot_value_usd=final_state.spot_value_usd,
            perp_value_usd=final_state.perp_value_usd,
            delta_abs=final_state.delta_abs,
            delta_pct=final_state.delta_pct,
            is_neutral=final_state.is_delta_neutral,
            threshold_pct=delta_threshold_pct,
            requires_correction=final_state.delta_pct > delta_threshold_pct
        )

        operation_time = (time.time() * 1000) - start_time

        logger.info(f"Successfully opened delta-neutral position: {asset} delta={final_state.delta_pct:.2f}%")

        # Consolidate excess funds to perp wallet for capital efficiency
        try:
            from .fund_management import consolidate_funds_to_perp
            consolidate_funds_to_perp(asset, telegram=telegram)
        except Exception as e:
            logger.warning(f"Fund consolidation failed: {e}")

        return PositionOperationResult(
            success=True,
            position_state=final_state,
            orders_executed=[coord_result.spot_result, coord_result.perp_result],
            transfers_executed=executed_transfers,
            delta_achieved=delta_metrics,
            operation_time_ms=operation_time
        )

    except Exception as e:
        operation_time = (time.time() * 1000) - start_time
        logger.error(f"Failed to open delta-neutral position for {asset}: {e}")
        return PositionOperationResult(
            success=False,
            operation_time_ms=operation_time,
            error=str(e)
        )


def close_position(asset: str, method: str = "limit", timeout_seconds: int = 300, slippage_pct: float = 0.5, emergency_slippage_multiplier: float = 2.0) -> PositionOperationResult:
    """
    Close a delta-neutral position.

    Args:
        asset: Trading asset (e.g., "HYPE")
        method: Closing method ("limit" for normal, "market" for emergency)
        timeout_seconds: Maximum time to wait for limit order fills
        slippage_pct: Slippage percentage for limit orders

    Returns:
        PositionOperationResult with operation details
    """
    start_time = time.time() * 1000

    try:
        logger.info(f"Closing position: {asset} method={method}")

        # Get current position
        current_state = get_position_status(asset)
        if current_state.spot_size == 0 and current_state.perp_size == 0:
            return PositionOperationResult(
                success=True,
                position_state=current_state,
                error="No position to close"
            )

        executed_orders = []

        if method == "market":
            # Emergency market closing
            logger.warning(f"Emergency market close for {asset}")

            # Enhanced spot position detection and closing
            emergency_slippage = slippage_pct * emergency_slippage_multiplier
            spot_balance = helpers.get_spot_position(asset)  # Direct balance check
            effective_spot_size = max(abs(current_state.spot_size), abs(spot_balance))
            
            if effective_spot_size > 0:
                logger.critical(f"Closing spot position: {effective_spot_size:.6f} {asset}")
                spot_result = orders.create_spot_market_order(asset, "sell", effective_spot_size, slippage_pct=emergency_slippage)
                executed_orders.append(spot_result)
                if not spot_result.success:
                    logger.error(f"❌ Failed to close spot position: {spot_result.error}")
                else:
                    logger.critical(f"✅ Spot position close order submitted")
            else:
                logger.info(f"No spot position to close for {asset}")

            # Close perp position if exists
            if current_state.perp_size != 0:
                close_side = "buy" if current_state.perp_size < 0 else "sell"
                logger.critical(f"Closing perp position: {close_side} {abs(current_state.perp_size):.6f} {asset}")
                perp_result = orders.create_perp_market_order(asset, close_side, abs(current_state.perp_size), slippage_pct=emergency_slippage)
                executed_orders.append(perp_result)
                if not perp_result.success:
                    logger.error(f"❌ Failed to close perp position: {perp_result.error}")
                else:
                    logger.critical(f"✅ Perp position close order submitted")
            else:
                logger.info(f"No perp position to close for {asset}")

        else:
            # Normal limit order closing
            current_price = helpers.get_current_price(asset)

            # Close spot position with limit order
            if current_state.spot_size != 0:
                if current_state.spot_size > 0:
                    # Sell spot at slight discount to ensure fill
                    sell_price = current_price * (1 - slippage_pct / 100)  # Below market for quick fill
                    spot_result = orders.create_spot_order(asset, "sell", current_state.spot_size, sell_price)
                    executed_orders.append(spot_result)
                    if not spot_result.success:
                        logger.error(f"Failed to place spot close order: {spot_result.error}")

            # Close perp position with limit order
            if current_state.perp_size != 0:
                close_side = "buy" if current_state.perp_size < 0 else "sell"
                # Use slight premium/discount to ensure fill
                if close_side == "buy":
                    close_price = current_price * (1 + slippage_pct / 100)  # Premium for buying
                else:
                    close_price = current_price * (1 - slippage_pct / 100)  # Discount for selling
                perp_result = orders.create_perp_order(asset, close_side, abs(current_state.perp_size), close_price)
                executed_orders.append(perp_result)
                if not perp_result.success:
                    logger.error(f"Failed to place perp close order: {perp_result.error}")

        # Get final position state with enhanced validation
        final_state = get_position_status(asset)
        operation_time = (time.time() * 1000) - start_time

        # Comprehensive closure validation
        position_closed = (final_state.spot_size == 0 and final_state.perp_size == 0)
        
        # Analyze order execution results
        successful_orders = sum(1 for order in executed_orders if order.success)
        failed_orders = len(executed_orders) - successful_orders
        
        # Detailed reporting
        if position_closed:
            logger.info(f"✅ Successfully closed position: {asset} ({successful_orders}/{len(executed_orders)} orders succeeded)")
        else:
            # Detailed failure analysis
            remaining_details = []
            if final_state.spot_size != 0:
                remaining_details.append(f"spot={final_state.spot_size:.6f}")
            if final_state.perp_size != 0:
                remaining_details.append(f"perp={final_state.perp_size:.6f}")
            
            remaining_msg = ", ".join(remaining_details)
            logger.error(f"❌ Position partially closed: {asset} - remaining: {remaining_msg}")
            
            if failed_orders > 0:
                logger.error(f"❌ {failed_orders}/{len(executed_orders)} orders failed")

        # Enhanced error reporting
        error_msg = None
        if not position_closed:
            error_details = []
            if remaining_details:  # Use the list we created above
                error_details.append(f"Remaining positions: {', '.join(remaining_details)}")
            else:
                error_details.append("Positions remain")
            if failed_orders > 0:
                error_details.append(f"{failed_orders} order failures")
            error_msg = "; ".join(error_details)

        return PositionOperationResult(
            success=position_closed,
            position_state=final_state,
            orders_executed=executed_orders,
            operation_time_ms=operation_time,
            error=error_msg
        )

    except Exception as e:
        operation_time = (time.time() * 1000) - start_time
        logger.error(f"Failed to close position for {asset}: {e}")
        return PositionOperationResult(
            success=False,
            operation_time_ms=operation_time,
            error=str(e)
        )


def calculate_optimal_position_size(asset: str, max_leverage: Optional[int] = None) -> PositionSizingResult:
    """
    Calculate optimal position size based on account equity for proper liquidation distance.

    FIXED: Now uses account equity instead of available balance to ensure correct
    position sizing that achieves target liquidation distance.

    Args:
        asset: Trading asset (e.g., "HYPE")
        max_leverage: Maximum leverage to use for perp position

    Returns:
        PositionSizingResult with sizing recommendations
    """
    try:
        # Use configured leverage if not provided
        if max_leverage is None:
            from src.utils.config import ConfigManager
            config = ConfigManager(asset)
            max_leverage = config.get_value('trading.leverage', 3)
            logger.debug(f"Using configured leverage={max_leverage}x from settings for {asset}")

        logger.debug(f"Calculating optimal position size for {asset} with {max_leverage}x leverage")

        # Get account equity (includes unrealized PnL and position values)
        # This ensures we calculate based on total capital, not just free balance
        account_equity = helpers.get_account_equity()

        # Also get available balances for transfer calculations
        spot_balance = helpers.get_spot_available_balance("USDC")
        perp_balance = helpers.get_perp_balance()
        current_price = helpers.get_current_price(asset)

        # CRITICAL FIX: Use account equity for position sizing, not available balance
        # This ensures we achieve the target liquidation distance
        total_capital_for_sizing = account_equity

        # For delta-neutral arbitrage with leverage L:
        # - Spot position needs: $X in cash (100% of position value)
        # - Perp position needs: $X/L in margin (position value / leverage)
        # - Total capital needed: $X + $X/L = $X * (1 + 1/L)
        # Therefore: Optimal position size X = Account Equity / (1 + 1/L)

        # Calculate optimal position using account equity
        capital_multiplier = 1.0 + (1.0 / max_leverage)  # e.g., 1.2 for 5x leverage
        optimal_position_usd = total_capital_for_sizing / capital_multiplier

        logger.info(f"Position sizing: account_equity=${account_equity:.2f}, "
                   f"leverage={max_leverage}x, multiplier={capital_multiplier:.3f}, "
                   f"target_position=${optimal_position_usd:.2f}")

        # Calculate exact capital requirements for this position
        spot_allocation_usd = optimal_position_usd  # Need 100% for spot
        perp_allocation_usd = optimal_position_usd / max_leverage  # Need 1/leverage for perp

        # Check if we have sufficient available balance (for opening new positions)
        total_available_usd = spot_balance + perp_balance

        # If available balance is less than required, adjust position size
        # This can happen when we already have positions open
        if total_available_usd < (spot_allocation_usd + perp_allocation_usd):
            # Scale down to what's actually available
            actual_capital_multiplier = 1.0 + (1.0 / max_leverage)
            adjusted_position_usd = total_available_usd / actual_capital_multiplier
            logger.warning(f"Insufficient available balance. Adjusting position from ${optimal_position_usd:.2f} to ${adjusted_position_usd:.2f}")
            optimal_position_usd = adjusted_position_usd
            spot_allocation_usd = optimal_position_usd
            perp_allocation_usd = optimal_position_usd / max_leverage
            size_limited_by = "available_balance"
        else:
            size_limited_by = "account_equity"

        # Calculate required transfers to achieve optimal allocation
        required_transfers = []

        current_spot_balance = spot_balance
        current_perp_balance = perp_balance
        needed_spot = spot_allocation_usd
        needed_perp = perp_allocation_usd

        # Calculate transfer needed for optimal allocation
        spot_shortfall = needed_spot - current_spot_balance
        perp_shortfall = needed_perp - current_perp_balance

        if spot_shortfall > 0:
            # Need more in spot, transfer from perp
            # Can transfer up to (perp_balance - needed_perp) from perp
            available_in_perp = current_perp_balance - needed_perp
            transfer_amount = min(spot_shortfall, available_in_perp) if available_in_perp > 0 else 0

            if transfer_amount > 1.0:  # Only transfer if meaningful amount (>$1)
                required_transfers.append(TransferPlan(
                    from_wallet="perp",
                    to_wallet="spot",
                    amount=transfer_amount,
                    asset="USDC",
                    priority=1,
                    reason=f"Optimize allocation: need ${needed_spot:.2f} in spot"
                ))

        elif perp_shortfall > 0:
            # Need more in perp, transfer from spot
            # Can transfer up to (spot_balance - needed_spot) from spot
            available_in_spot = current_spot_balance - needed_spot
            transfer_amount = min(perp_shortfall, available_in_spot) if available_in_spot > 0 else 0

            if transfer_amount > 1.0:  # Only transfer if meaningful amount (>$1)
                required_transfers.append(TransferPlan(
                    from_wallet="spot",
                    to_wallet="perp",
                    amount=transfer_amount,
                    asset="USDC",
                    priority=1,
                    reason=f"Optimize allocation: need ${needed_perp:.2f} in perp"
                ))

        # Convert USD position to token amount
        max_position_tokens = optimal_position_usd / current_price

        # Log the position calculation details
        utilization_pct = (optimal_position_usd * capital_multiplier / account_equity * 100) if account_equity > 0 else 0
        logger.debug(f"Optimal position for {asset}: ${optimal_position_usd:.2f} ({max_position_tokens:.4f} tokens) "
                    f"using {utilization_pct:.1f}% of ${account_equity:.2f} equity, "
                    f"limited by {size_limited_by}")

        return PositionSizingResult(
            asset=asset,
            total_available_usd=total_available_usd,
            recommended_position_usd=optimal_position_usd,
            spot_allocation_usd=spot_allocation_usd,
            perp_allocation_usd=perp_allocation_usd,
            required_transfers=required_transfers,
            max_position_size=max_position_tokens,
            size_limited_by=size_limited_by
        )

    except Exception as e:
        logger.error(f"Failed to calculate optimal position size for {asset}: {e}")
        return PositionSizingResult(
            asset=asset,
            total_available_usd=0.0,
            recommended_position_usd=0.0,
            spot_allocation_usd=0.0,
            perp_allocation_usd=0.0,
            required_transfers=[],
            max_position_size=0.0,
            size_limited_by="error"
        )