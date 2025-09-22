"""Level 2 Atomic Operations: Order Management.

Provides atomic operations for order placement, monitoring, and cancellation.
Includes both limit orders, market orders, and coordinated delta-neutral operations.
"""

import time
from typing import List, Optional
from src.models.atomic_models import (
    OrderResult, OrderParams, CoordinatedResult, OrderStatus, OrderInfo
)
from src.atomic.helpers import _get_exchange, validate_order_params
from src.utils.logger import get_logger

logger = get_logger(__name__)


# === VALIDATION HELPERS ===

def _validate_basic_order_params(asset: str, side: str, size: float, price: Optional[float] = None) -> Optional[str]:
    """Validate basic order parameters. Returns error message if invalid, None if valid."""
    if not asset or not asset.strip():
        return "Asset cannot be empty"

    if side.lower() not in ['buy', 'sell']:
        return f"Invalid side: {side}. Must be 'buy' or 'sell'"

    if size <= 0:
        return f"Invalid size: {size}. Must be positive"

    if price is not None and price <= 0:
        return f"Invalid price: {price}. Must be positive"

    return None


# === LIMIT ORDER OPERATIONS ===

def create_spot_order(asset: str, side: str, size: float, price: float) -> OrderResult:
    """Create spot limit order with validation and precision correction."""
    try:
        # Basic parameter validation
        error = _validate_basic_order_params(asset, side, size, price)
        if error:
            return OrderResult(success=False, error=error)

        # Advanced validation (precision, minimum size, etc.)
        validation = validate_order_params(asset, side, size, price)
        if not validation.valid:
            return OrderResult(success=False, error=validation.error_message)

        # Use corrected values
        final_price = validation.corrected_price or price
        final_size = validation.corrected_size or size

        # Place order
        exchange = _get_exchange()
        result = exchange.place_spot_order(asset, side, final_size, final_price)

        if result.get('success'):
            return OrderResult(
                success=True,
                order_id=result.get('order_id'),
                status=result.get('status', 'placed')
            )
        else:
            return OrderResult(success=False, error=result.get('error', 'Unknown error'))

    except Exception as e:
        logger.error(f"Failed to create spot order for {asset}: {e}")
        return OrderResult(success=False, error=str(e))


def create_perp_order(asset: str, side: str, size: float, price: float, leverage: Optional[int] = None) -> OrderResult:
    """Create perpetual limit order with validation and precision correction."""
    try:
        # Use configured leverage if not provided
        if leverage is None:
            from src.utils.config import ConfigManager
            config_manager = ConfigManager(asset)
            leverage = config_manager.get_value('trading.leverage', 3)

        # Basic parameter validation
        error = _validate_basic_order_params(asset, side, size, price)
        if error:
            return OrderResult(success=False, error=error)

        # Advanced validation (precision, minimum size, etc.)
        validation = validate_order_params(asset, side, size, price)
        if not validation.valid:
            return OrderResult(success=False, error=validation.error_message)

        # Use corrected values
        final_price = validation.corrected_price or price
        final_size = validation.corrected_size or size

        # Place order
        exchange = _get_exchange()
        result = exchange.place_perp_order(asset, side, final_size, final_price, leverage)

        if result.get('success'):
            return OrderResult(
                success=True,
                order_id=result.get('order_id'),
                status=result.get('status', 'placed')
            )
        else:
            return OrderResult(success=False, error=result.get('error', 'Unknown error'))

    except Exception as e:
        logger.error(f"Failed to create perp order for {asset}: {e}")
        return OrderResult(success=False, error=str(e))


# === MARKET ORDER OPERATIONS ===

def create_spot_market_order(asset: str, side: str, size: float, slippage_pct: float = 0.5) -> OrderResult:
    """Create spot market order using close position method for immediate execution."""
    try:
        # Basic parameter validation (no price for market orders)
        error = _validate_basic_order_params(asset, side, size)
        if error:
            return OrderResult(success=False, error=error)
        exchange = _get_exchange()

        # Market orders use the close position methods which are optimized for immediate execution
        if side.lower() == 'sell':
            # Use close_spot_position_market for selling
            result = exchange.close_spot_position_market(asset, size, slippage_pct)
        else:
            # For market buy, use limit order very close to market price
            current_price = exchange.get_current_price(asset)
            market_price = current_price * (1 + slippage_pct / 100)  # Above market for quick fill

            # Validate and place
            validation = validate_order_params(asset, side, size, market_price)
            if not validation.valid:
                return OrderResult(success=False, error=validation.error_message)

            final_price = validation.corrected_price or market_price
            final_size = validation.corrected_size or size

            result = exchange.place_spot_order(asset, side, final_size, final_price)

        if result.get('success'):
            return OrderResult(
                success=True,
                order_id=result.get('order_id'),
                filled_size=result.get('closed_size', 0),  # For market sells
                status='filled' if result.get('order_id') is None else 'placed'
            )
        else:
            return OrderResult(success=False, error=result.get('error', 'Unknown error'))

    except Exception as e:
        logger.error(f"Failed to create spot market order for {asset}: {e}")
        return OrderResult(success=False, error=str(e))


def create_perp_market_order(asset: str, side: str, size: float, slippage_pct: float = 0.5, leverage: Optional[int] = None) -> OrderResult:
    """Create perpetual market order using close position method for immediate execution."""
    try:
        # Use configured leverage if not provided
        if leverage is None:
            from src.utils.config import ConfigManager
            config_manager = ConfigManager(asset)
            leverage = config_manager.get_value('trading.leverage', 3)

        # Basic parameter validation (no price for market orders)
        error = _validate_basic_order_params(asset, side, size)
        if error:
            return OrderResult(success=False, error=error)

        exchange = _get_exchange()

        # Set leverage before placing order
        logger.info(f"Setting leverage to {leverage}x for {asset} market order")
        leverage_result = exchange.exchange.update_leverage(leverage, asset)
        logger.debug(f"Leverage update result: {leverage_result}")

        # For market orders, we can either close existing position or create aggressive limit order
        # Check if we have a position to close first
        current_position = exchange.get_perp_position(asset)
        position_size = abs(current_position.get('size', 0))

        if position_size > 0 and side.lower() == ('sell' if current_position.get('size', 0) > 0 else 'buy'):
            # Closing existing position - use market close
            close_size = min(size, position_size)
            result = exchange.close_perp_position_market(asset, close_size)

            if result.get('success'):
                return OrderResult(
                    success=True,
                    order_id=result.get('order_id'),
                    filled_size=result.get('closed_size', 0),
                    status='filled' if result.get('order_id') is None else 'placed'
                )

        # Opening new position or partial close - use aggressive limit order
        current_price = exchange.get_current_price(asset)
        if side.lower() == 'buy':
            market_price = current_price * (1 + slippage_pct / 100)  # Premium for buying
        else:
            market_price = current_price * (1 - slippage_pct / 100)  # Discount for selling

        # Validate and place
        validation = validate_order_params(asset, side, size, market_price)
        if not validation.valid:
            return OrderResult(success=False, error=validation.error_message)

        final_price = validation.corrected_price or market_price
        final_size = validation.corrected_size or size

        result = exchange.place_perp_order(asset, side, final_size, final_price)

        if result.get('success'):
            return OrderResult(
                success=True,
                order_id=result.get('order_id'),
                status=result.get('status', 'placed')
            )
        else:
            return OrderResult(success=False, error=result.get('error', 'Unknown error'))

    except Exception as e:
        logger.error(f"Failed to create perp market order for {asset}: {e}")
        return OrderResult(success=False, error=str(e))


# === COORDINATED OPERATIONS ===

def create_coordinated_orders(spot_order: OrderParams, perp_order: OrderParams) -> CoordinatedResult:
    """Ultra-simple coordinated orders with strategic pricing and monitoring."""
    import time
    from src.utils.config import ConfigManager
    
    start_time = time.time()

    try:
        asset = spot_order.asset
        config_manager = ConfigManager(asset)
        
        # Validate both orders first
        if spot_order.asset != perp_order.asset:
            return CoordinatedResult(
                success=False,
                spot_result=OrderResult(success=False),
                perp_result=OrderResult(success=False),
                coordination_time_ms=0,
                error="Asset mismatch between spot and perp orders"
            )
        
        # Get ultra-simple parameters from config
        timeout_seconds = config_manager.get_value('orders.initial_timeout_seconds', 5)
        fill_threshold_pct = config_manager.get_value('orders.fill_threshold_pct', 90) / 100.0
        fallback_slippage_pct = config_manager.get_value('orders.fallback_slippage_pct', 0.25)
        
        # Get exchange and orderbook for strategic pricing
        exchange = _get_exchange()
        orderbook = exchange.get_orderbook(asset)
        
        if not orderbook.get("bids") or not orderbook.get("asks"):
            return CoordinatedResult(
                success=False,
                spot_result=OrderResult(success=False, error="Empty orderbook"),
                perp_result=OrderResult(success=False, error="Empty orderbook"),
                coordination_time_ms=(time.time() - start_time) * 1000,
                error="Empty orderbook for strategic pricing"
            )
        
        best_bid = orderbook["bids"][0][0]
        best_ask = orderbook["asks"][0][0]
        
        # STEP 1: Strategic pricing - spot@ask, perp@bid for immediate fills
        # Override the limit order prices with strategic ones
        strategic_spot_price = best_ask if spot_order.side == "buy" else best_bid
        strategic_perp_price = best_bid if perp_order.side == "sell" else best_ask
        
        logger.info(f"🎯 Ultra-simple coordination: spot@{strategic_spot_price:.4f}, perp@{strategic_perp_price:.4f}")
        
        # STEP 2: Place both orders simultaneously
        spot_result = create_spot_order(asset, spot_order.side, spot_order.size, strategic_spot_price)
        perp_result = create_perp_order(asset, perp_order.side, perp_order.size, strategic_perp_price, perp_order.leverage)
        
        if not spot_result.success or not perp_result.success:
            return CoordinatedResult(
                success=False,
                spot_result=spot_result,
                perp_result=perp_result,
                coordination_time_ms=(time.time() - start_time) * 1000,
                error=f"Order placement failed: spot={spot_result.error or 'ok'}, perp={perp_result.error or 'ok'}"
            )
        
        # STEP 3: Monitor orders for timeout period
        logger.info(f"⏱️ Monitoring orders for {timeout_seconds}s...")
        time.sleep(timeout_seconds)
        
        # CRITICAL FIX: Handle special "filled_immediately" case
        if spot_result.order_id == "filled_immediately":
            spot_fill_ratio = 1.0  # 100% filled
            logger.debug("Spot order filled immediately - 100% fill ratio")
        elif spot_result.order_id:
            spot_status = exchange.get_order_status(spot_result.order_id)
            spot_fill_ratio = spot_status.get("fill_ratio", 0)
            logger.debug(f"Spot order {spot_result.order_id}: fill_ratio={spot_fill_ratio:.1%}")
        else:
            spot_fill_ratio = 0.0  # No order_id = order not placed
            logger.debug("No spot order_id - order not placed")
            
        if perp_result.order_id == "filled_immediately":
            perp_fill_ratio = 1.0  # 100% filled
            logger.debug("Perp order filled immediately - 100% fill ratio")
        elif perp_result.order_id:
            perp_status = exchange.get_order_status(perp_result.order_id)
            perp_fill_ratio = perp_status.get("fill_ratio", 0)
            logger.debug(f"Perp order {perp_result.order_id}: fill_ratio={perp_fill_ratio:.1%}")
        else:
            perp_fill_ratio = 0.0  # No order_id = order not placed
            logger.debug("No perp order_id - order not placed")
        
        logger.info(f"📈 Fill status: spot={spot_fill_ratio:.1%}, perp={perp_fill_ratio:.1%}")
        
        # STEP 4: Check if both filled adequately (≥90%)
        if spot_fill_ratio >= fill_threshold_pct and perp_fill_ratio >= fill_threshold_pct:
            logger.info(f"✅ Both legs filled ≥{fill_threshold_pct:.0%} - coordinated success!")
            return CoordinatedResult(
                success=True,
                spot_result=spot_result,
                perp_result=perp_result,
                coordination_time_ms=(time.time() - start_time) * 1000,
                both_filled=True,
                message="Ultra-simple coordination succeeded"
            )
        
        # STEP 5: Handle missing legs - cancel unfilled orders and return partial success
        # The business logic layer can handle emergency actions if needed
        if spot_fill_ratio < fill_threshold_pct and spot_result.order_id and spot_result.order_id != "filled_immediately":
            try:
                exchange.cancel_order(spot_result.order_id)
                logger.info("Cancelled unfilled spot order")
            except:
                pass
                
        if perp_fill_ratio < fill_threshold_pct and perp_result.order_id and perp_result.order_id != "filled_immediately":
            try:
                exchange.cancel_order(perp_result.order_id)
                logger.info("Cancelled unfilled perp order")
            except:
                pass
        
        coordination_time = (time.time() - start_time) * 1000
        success = (spot_fill_ratio >= fill_threshold_pct and perp_fill_ratio >= fill_threshold_pct)
        
        return CoordinatedResult(
            success=success,
            spot_result=spot_result,
            perp_result=perp_result,
            coordination_time_ms=coordination_time,
            both_filled=success,
            error=None if success else f"Strategic coordination incomplete: spot {spot_fill_ratio:.1%}, perp {perp_fill_ratio:.1%}"
        )
        
    except Exception as e:
        logger.error(f"Ultra-simple coordination failed: {e}")
        return CoordinatedResult(
            success=False,
            spot_result=OrderResult(success=False, error=str(e)),
            perp_result=OrderResult(success=False, error=str(e)),
            coordination_time_ms=(time.time() - start_time) * 1000,
            error=f"Ultra-simple coordination error: {e}"
        )


def monitor_multiple_orders(order_ids: List[str], timeout_seconds: int) -> List[OrderStatus]:
    """Monitor multiple orders simultaneously until filled or timeout."""
    try:
        results = []
        start_time = time.time()

        while time.time() - start_time < timeout_seconds:
            all_done = True
            current_results = []

            for order_id in order_ids:
                if order_id is None:
                    # Order filled immediately (no order_id returned)
                    current_results.append(OrderStatus(
                        order_id="immediate",
                        status="filled",
                        filled_size=0.0,  # Size unknown for immediate fills
                        remaining_size=0.0,
                        filled_price=0.0   # Price unknown for immediate fills
                    ))
                    continue

                status = check_order(order_id)

                current_results.append(OrderStatus(
                    order_id=order_id,
                    status=status.status,
                    filled_size=status.filled_size,
                    remaining_size=status.size - status.filled_size,
                    filled_price=status.price if status.filled_size > 0 else 0.0
                ))

                if status.status not in ['filled', 'cancelled', 'failed']:
                    all_done = False

            results = current_results

            if all_done:
                break

            time.sleep(1)  # Check every second

        return results

    except Exception as e:
        logger.error(f"Failed to monitor multiple orders: {e}")
        return [OrderStatus(order_id=oid or "unknown", status="error", filled_size=0, remaining_size=0, filled_price=0, error=str(e)) for oid in order_ids]


# === MONITORING & MANAGEMENT ===

def monitor_order(order_id: str, timeout_seconds: int = 30) -> OrderStatus:
    """Monitor single order until filled or timeout."""
    try:
        if order_id is None:
            # Order filled immediately
            return OrderStatus(
                order_id="immediate",
                status="filled",
                filled_size=0.0,  # Size unknown for immediate fills
                remaining_size=0.0,
                filled_price=0.0   # Price unknown for immediate fills
            )

        start_time = time.time()

        while time.time() - start_time < timeout_seconds:
            order_info = check_order(order_id)

            status = OrderStatus(
                order_id=order_id,
                status=order_info.status,
                filled_size=order_info.filled_size,
                remaining_size=order_info.size - order_info.filled_size,
                filled_price=order_info.price if order_info.filled_size > 0 else 0.0
            )

            if order_info.status in ['filled', 'cancelled', 'failed']:
                return status

            time.sleep(1)  # Check every second

        # Timeout
        return OrderStatus(
            order_id=order_id,
            status="timeout",
            filled_size=0,
            remaining_size=0,
            filled_price=0,
            error="Monitoring timeout"
        )

    except Exception as e:
        logger.error(f"Failed to monitor order {order_id}: {e}")
        return OrderStatus(order_id=order_id, status="error", filled_size=0, remaining_size=0, filled_price=0, error=str(e))


def check_order(order_id: str) -> OrderInfo:
    """Check order information and status."""
    try:
        exchange = _get_exchange()
        result = exchange.get_order_status(order_id)

        if result.get('success'):
            return OrderInfo(
                order_id=order_id,
                asset="",  # Not available from get_order_status
                side="",   # Not available from get_order_status
                size=result.get('filled_size', 0) + result.get('remaining_size', 0),
                price=result.get('price', 0),
                status=result.get('status', 'unknown'),
                filled_size=result.get('filled_size', 0),
                created_time=int(time.time()),  # Approximate
                market_order=False  # Assume limit order
            )
        else:
            return OrderInfo(
                order_id=order_id,
                asset="", side="", size=0, price=0,
                status="not_found",
                filled_size=0,
                created_time=0,
                market_order=False
            )

    except Exception as e:
        logger.error(f"Failed to check order {order_id}: {e}")
        return OrderInfo(
            order_id=order_id,
            asset="", side="", size=0, price=0,
            status="error",
            filled_size=0,
            created_time=0,
            market_order=False
        )


def cancel_order(order_id: str) -> bool:
    """Cancel order by ID."""
    try:
        if order_id is None or order_id == "immediate":
            # Order already filled immediately, cannot cancel
            return True

        exchange = _get_exchange()
        return exchange.cancel_order(order_id)

    except Exception as e:
        logger.error(f"Failed to cancel order {order_id}: {e}")
        return False


def get_all_open_orders() -> List[OrderInfo]:
    """Get all open orders."""
    try:
        exchange = _get_exchange()
        orders = exchange.get_open_orders()

        result = []
        for order in orders:
            result.append(OrderInfo(
                order_id=str(order.get('oid', '')),
                asset=order.get('coin', ''),
                side='buy' if order.get('side') == 'B' else 'sell',
                size=float(order.get('sz', 0)),
                price=float(order.get('limitPx', 0)),
                status='open',
                filled_size=float(order.get('sz', 0)) - float(order.get('remainingSize', 0)),
                created_time=int(order.get('timestamp', time.time())),
                market_order=False
            ))

        return result

    except Exception as e:
        logger.error(f"Failed to get open orders: {e}")
        return []