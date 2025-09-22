"""Level 2 Atomic Operations: Helper Functions.

Provides atomic operations for market data, account data, and validation.
All functions are pure operations that wrap Level 1 exchange methods with
standardized interfaces and comprehensive error handling.
"""

from typing import Dict, Tuple, Optional
from src.models.atomic_models import (
    MarketMetadata, PrecisionInfo, PositionInfo, MarginInfo,
    LiquidationInfo, ValidationResult
)
from src.exchanges.base import BaseExchange
from src.utils.logger import get_logger

logger = get_logger(__name__)

# Global exchange instance - will be set by Level 3/4 operations
_exchange: Optional[BaseExchange] = None


def set_exchange(exchange: BaseExchange) -> None:
    """Set the exchange instance for all atomic operations."""
    global _exchange
    _exchange = exchange


def _get_exchange() -> BaseExchange:
    """Get the current exchange instance."""
    if _exchange is None:
        raise RuntimeError("Exchange not set. Call set_exchange() first.")
    return _exchange


# === SYMBOL & MARKET DATA ===

def get_spot_symbol(asset: str) -> str:
    """Get spot trading symbol for asset."""
    try:
        return _get_exchange().get_spot_symbol(asset)
    except Exception as e:
        logger.error(f"Failed to get spot symbol for {asset}: {e}")
        raise


def get_perp_symbol(asset: str) -> str:
    """Get perpetual trading symbol for asset."""
    try:
        return _get_exchange().get_perp_symbol(asset)
    except Exception as e:
        logger.error(f"Failed to get perp symbol for {asset}: {e}")
        raise


def get_current_price(asset: str) -> float:
    """Get current market price for asset."""
    try:
        price = _get_exchange().get_current_price(asset)
        if price <= 0:
            raise ValueError(f"Invalid price {price} for {asset}")
        return price
    except Exception as e:
        logger.error(f"Failed to get current price for {asset}: {e}")
        raise


def get_funding_rate(asset: str) -> float:
    """Get current funding rate for asset - CRITICAL for funding arbitrage."""
    try:
        return _get_exchange().get_funding_rate(asset)
    except Exception as e:
        logger.error(f"Failed to get funding rate for {asset}: {e}")
        raise


def get_max_leverage(asset: str) -> float:
    """Get maximum leverage for asset - CRITICAL for position sizing."""
    try:
        leverage = _get_exchange().get_max_leverage(asset)
        if leverage <= 0:
            raise ValueError(f"Invalid leverage {leverage} for {asset}")
        return leverage
    except Exception as e:
        logger.error(f"Failed to get max leverage for {asset}: {e}")
        raise


def get_market_metadata(asset: str) -> MarketMetadata:
    """Get complete market metadata for asset."""
    try:
        exchange = _get_exchange()

        # Get basic market info
        market_info = exchange.get_market_info(asset)

        # Get symbols
        spot_symbol = exchange.get_spot_symbol(asset)
        perp_symbol = exchange.get_perp_symbol(asset)

        # Build precision info
        precision_info = PrecisionInfo(
            asset=asset,
            price_precision=exchange.get_price_precision(asset),
            size_precision=exchange.get_size_precision(asset),
            tick_size=exchange.get_tick_size(asset),
            min_order_size=exchange.get_min_order_size(asset),
            max_order_size=float('inf'),  # No max on Hyperliquid
            step_size=exchange.get_tick_size(asset)
        )

        return MarketMetadata(
            asset=asset,
            tick_size=market_info['tick_size'],
            min_order_size=market_info['min_order_size'],
            max_leverage=market_info['max_leverage'],
            spot_symbol=spot_symbol,
            perp_symbol=perp_symbol,
            precision_info=precision_info
        )

    except Exception as e:
        logger.error(f"Failed to get market metadata for {asset}: {e}")
        raise


# === ACCOUNT DATA ===

def get_spot_balance(asset: str = "USDC") -> float:
    """Get spot balance for asset."""
    try:
        return _get_exchange().get_spot_balance(asset)
    except Exception as e:
        logger.error(f"Failed to get spot balance for {asset}: {e}")
        raise


def get_spot_available_balance(asset: str = "USDC") -> float:
    """Get available spot balance (not held in orders)."""
    try:
        return _get_exchange().get_spot_available_balance(asset)
    except Exception as e:
        logger.error(f"Failed to get spot available balance for {asset}: {e}")
        raise


def get_perp_balance() -> float:
    """Get perpetual account free margin."""
    try:
        return _get_exchange().get_perp_free_margin()
    except Exception as e:
        logger.error(f"Failed to get perp balance: {e}")
        raise


def get_spot_position(asset: str) -> float:
    """Get spot position for asset."""
    try:
        return _get_exchange().get_spot_position(asset)
    except Exception as e:
        logger.error(f"Failed to get spot position for {asset}: {e}")
        raise


def get_perp_position(asset: str) -> PositionInfo:
    """Get perpetual position for asset."""
    try:
        pos_data = _get_exchange().get_perp_position(asset)

        # Determine side
        size = pos_data.get('size', 0)
        if size > 0:
            side = "long"
        elif size < 0:
            side = "short"
        else:
            side = "none"

        return PositionInfo(
            asset=asset,
            size=size,  # CRITICAL FIX: Preserve sign! Negative = short, Positive = long
            entry_price=pos_data.get('entry_price', 0),
            unrealized_pnl=pos_data.get('unrealized_pnl', 0),
            side=side
        )

    except Exception as e:
        logger.error(f"Failed to get perp position for {asset}: {e}")
        raise


def get_margin_info() -> MarginInfo:
    """Get margin account information."""
    try:
        margin_data = _get_exchange().get_margin_info()

        return MarginInfo(
            total=margin_data.get('total', 0),
            used=margin_data.get('used', 0),
            free=margin_data.get('free', 0),
            ratio=margin_data.get('ratio', 0)
        )

    except Exception as e:
        logger.error(f"Failed to get margin info: {e}")
        raise


def get_liquidation_info(asset: str) -> LiquidationInfo:
    """Get liquidation information for asset."""
    try:
        liq_data = _get_exchange().get_liquidation_info(asset)

        return LiquidationInfo(
            asset=asset,
            price=liq_data.get('price', 0),
            distance_pct=liq_data.get('distance_pct', 100)
        )

    except Exception as e:
        logger.error(f"Failed to get liquidation info for {asset}: {e}")
        raise


def get_account_equity() -> float:
    """Get total account equity."""
    try:
        return _get_exchange().get_account_equity()
    except Exception as e:
        logger.error(f"Failed to get account equity: {e}")
        raise


def get_margin_ratio() -> float:
    """Get current margin ratio."""
    try:
        return _get_exchange().get_margin_ratio()
    except Exception as e:
        logger.error(f"Failed to get margin ratio: {e}")
        raise


# === VALIDATION & PRECISION ===

def validate_order_params(asset: str, side: str, size: float, price: float) -> ValidationResult:
    """Validate order parameters with precision correction."""
    try:
        return _get_exchange().validate_order_precision(asset, price, size)
    except Exception as e:
        logger.error(f"Failed to validate order params for {asset}: {e}")
        return ValidationResult(valid=False, error_message=str(e))


def get_asset_precision(asset: str) -> PrecisionInfo:
    """Get precision information for asset."""
    try:
        exchange = _get_exchange()

        return PrecisionInfo(
            asset=asset,
            price_precision=exchange.get_price_precision(asset),
            size_precision=exchange.get_size_precision(asset),
            tick_size=exchange.get_tick_size(asset),
            min_order_size=exchange.get_min_order_size(asset),
            max_order_size=float('inf'),  # No max on Hyperliquid
            step_size=exchange.get_tick_size(asset)
        )

    except Exception as e:
        logger.error(f"Failed to get asset precision for {asset}: {e}")
        raise


def round_to_asset_precision(asset: str, price: float, size: float) -> Tuple[float, float]:
    """Round price and size to asset precision."""
    try:
        exchange = _get_exchange()

        rounded_price = exchange.format_price(price)
        rounded_size = exchange.round_size_to_precision(asset, size)

        return rounded_price, rounded_size

    except Exception as e:
        logger.error(f"Failed to round to precision for {asset}: {e}")
        raise


def validate_precision(asset: str, price: float, size: float) -> ValidationResult:
    """Validate and correct precision for price and size."""
    try:
        return _get_exchange().validate_order_precision(asset, price, size)
    except Exception as e:
        logger.error(f"Failed to validate precision for {asset}: {e}")
        return ValidationResult(valid=False, error_message=str(e))


def calculate_valid_order_size(asset: str, target_usd: float, current_price: float) -> float:
    """Calculate valid order size for target USD value."""
    try:
        if current_price <= 0:
            raise ValueError(f"Invalid price {current_price}")

        # Calculate raw size
        raw_size = target_usd / current_price

        # Round to proper precision
        exchange = _get_exchange()
        valid_size = exchange.round_size_to_precision(asset, raw_size)

        # Validate minimum order value
        min_order_size = exchange.get_min_order_size(asset)
        actual_value = valid_size * current_price

        if actual_value < min_order_size:
            # Adjust size to meet minimum
            valid_size = min_order_size / current_price
            valid_size = exchange.round_size_to_precision(asset, valid_size)

        return valid_size

    except Exception as e:
        logger.error(f"Failed to calculate valid order size for {asset}: {e}")
        raise


def calculate_valid_order_price(asset: str, target_price: float) -> float:
    """Calculate valid order price rounded to tick size."""
    try:
        exchange = _get_exchange()
        return exchange.format_price(target_price)
    except Exception as e:
        logger.error(f"Failed to calculate valid price for {asset}: {e}")
        raise


# === SAFETY ===

def check_stop_flag() -> bool:
    """Check manual stop mechanism."""
    try:
        return _get_exchange().check_stop_flag()
    except Exception as e:
        logger.error(f"Failed to check stop flag: {e}")
        return False


async def emergency_flatten_position(asset: str, telegram=None) -> bool:
    """
    🚨 Emergency Position Flattening
    
    Close all positions immediately using market orders.
    Used when delta-neutral strategy fails.
    
    Args:
        asset: Trading asset
        telegram: Optional Telegram notifier
        
    Returns:
        bool: True if positions successfully flattened
    """
    try:
        from src.positions import get_position_status
        
        logger.error(f"🚨 EMERGENCY FLATTEN: Closing all {asset} positions")
        
        exchange = _get_exchange()
        position_state = get_position_status(asset)
        
        success = True
        closed_positions = []
        
        # Close spot position with market order
        if position_state.spot_size > 0:
            logger.info(f"🚨 Emergency closing spot: {position_state.spot_size:.4f} {asset}")
            spot_result = exchange.place_spot_order(
                asset=asset,
                side="sell",
                size=position_state.spot_size,
                order_type="market"
            )
            if spot_result.get("success"):
                closed_positions.append(f"spot: {position_state.spot_size:.4f}")
            else:
                success = False
                logger.error(f"❌ Failed to close spot position: {spot_result.get('error')}")
        
        # Close perp position with market order
        if position_state.perp_size != 0:
            side = "buy" if position_state.perp_size < 0 else "sell"
            logger.info(f"🚨 Emergency closing perp: {position_state.perp_size:.4f} {asset}")
            perp_result = exchange.place_perp_order(
                asset=asset,
                side=side,
                size=abs(position_state.perp_size),
                order_type="market",
                reduce_only=True
            )
            if perp_result.get("success"):
                closed_positions.append(f"perp: {position_state.perp_size:.4f}")
            else:
                success = False
                logger.error(f"❌ Failed to close perp position: {perp_result.get('error')}")
        
        if success and closed_positions:
            message = f"🚨 Emergency flatten complete: {', '.join(closed_positions)}"
            logger.info(message)
            
            if telegram:
                await telegram.send_emergency_close(
                    asset, 
                    "Emergency flatten", 
                    "Position flattened for safety",
                    position_state.spot_value_usd + abs(position_state.perp_value_usd)
                )
        
        return success
        
    except Exception as e:
        logger.error(f"🚨 Emergency flatten failed for {asset}: {e}")
        if telegram:
            await telegram.send_message(f"🚨 CRITICAL: Emergency flatten failed for {asset}: {e}")
        return False