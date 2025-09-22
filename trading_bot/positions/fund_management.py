"""
Fund Management Utilities for Position Operations

This module handles consolidation of unused funds to optimize capital efficiency:
- Moves unused spot funds to perp wallet to earn funding rates
- Maintains minimum operational balances in each wallet
- Called after position operations to clean up fund distribution
"""

import asyncio
from typing import Optional
from src.utils.logger import get_logger
from src.atomic import helpers, transfers
from src.models.atomic_models import TransferResult, TransferPlan

logger = get_logger(__name__)


def should_open_position_check(asset: str) -> tuple[bool, float]:
    """
    Check if position opening conditions are met.
    Returns (should_open, spot_funds_needed)
    """
    try:
        from src.utils.config import ConfigManager
        from src.atomic import helpers
        from src.positions.lifecycle import calculate_optimal_position_size
        
        config = ConfigManager(asset)
        
        # Check funding rate if enabled  
        if config.get_value('intelligent_rebalancing.enable_funding_check', False):
            funding_rate = helpers.get_funding_rate(asset)
            funding_threshold = config.get_value('intelligent_rebalancing.funding_rate_threshold', 0.00001)
            
            if funding_rate < funding_threshold:
                return False, 0.0
        
        # Calculate optimal position size with configured leverage
        configured_leverage = config.get_value('trading.leverage', 3)
        sizing_result = calculate_optimal_position_size(asset, max_leverage=configured_leverage)
        if not sizing_result:
            return False, 0.0
            
        # Check minimum position requirements
        min_position_usd = config.get_value('orders.min_order_usd', 10.0) * 2
        if sizing_result.recommended_position_usd < min_position_usd:
            return False, 0.0
            
        # Position opening likely - return spot funds needed (half the position for delta-neutral)
        spot_funds_needed = sizing_result.recommended_position_usd / 2
        return True, spot_funds_needed
        
    except Exception as e:
        logger.debug(f"Error checking position opening conditions: {e}")
        return False, 0.0


def consolidate_funds_to_perp(
    asset: str,
    min_spot_buffer_usd: float = None,
    min_transfer_usd: float = None,
    telegram=None
) -> Optional[TransferResult]:
    """
    Consolidate unused funds to perp wallet for optimal capital efficiency.
    
    Args:
        asset: Trading asset (for context/logging)
        min_spot_buffer_usd: Minimum buffer to keep in spot wallet (config default: 1.0)
        min_transfer_usd: Minimum amount to bother transferring (config default: 1.0)
        telegram: Optional telegram notifier
        
    Returns:
        TransferResult if transfer was made, None if no transfer needed
    """
    try:
        # Load from config with clean fallbacks
        from src.utils.config import ConfigManager
        config = ConfigManager(asset)
        min_spot_buffer_usd = min_spot_buffer_usd or config.get_value('fund_management.min_spot_buffer_usd', 1.0)
        min_transfer_usd = min_transfer_usd or config.get_value('fund_management.min_transfer_usd', 1.0)
        
        logger.debug(f"Checking fund consolidation for {asset}")
        
        # Get current balances
        spot_balance = helpers.get_spot_available_balance("USDC")
        perp_balance = helpers.get_perp_balance()
        
        # Check if position opening is likely and reserve spot funds if needed
        should_open, spot_funds_needed = should_open_position_check(asset)
        
        if should_open:
            # Reserve spot funds for position opening + minimum buffer
            required_spot_funds = spot_funds_needed + min_spot_buffer_usd
            logger.info(f"Position opening likely: reserving ${spot_funds_needed:.2f} for position + ${min_spot_buffer_usd:.2f} buffer = ${required_spot_funds:.2f}")
            
            # Check if we need to transfer funds from perp to spot
            if spot_balance < required_spot_funds:
                shortfall = required_spot_funds - spot_balance
                if shortfall >= min_transfer_usd and perp_balance > shortfall:
                    logger.info(f"Autonomous transfer: moving ${shortfall:.2f} from perp to spot for position opening")
                    
                    # Create transfer plan from perp to spot
                    transfer_plan = TransferPlan(
                        from_wallet="perp",
                        to_wallet="spot", 
                        amount=shortfall,
                        asset="USDC",
                        priority=1,
                        reason=f"Position opening requires ${shortfall:.2f} additional spot funds"
                    )
                    
                    # Execute the transfer
                    transfer_results = transfers.execute_transfer_sequence([transfer_plan])
                    transfer_result = transfer_results[0] if transfer_results else None
                    
                    if transfer_result and transfer_result.success:
                        logger.info(f"✅ Autonomous transfer successful: ${shortfall:.2f} perp → spot")
                        # Update spot balance after transfer
                        spot_balance += shortfall
                        if telegram:
                            try:
                                asyncio.create_task(telegram.send_message(
                                    f"🔄 Autonomous Fund Transfer\\n"
                                    f"Moved ${shortfall:.2f} from perp → spot\\n"
                                    f"Reason: Position opening preparation",
                                    level="info"
                                ))
                            except Exception as e:
                                logger.warning(f"Failed to send autonomous transfer notification: {e}")
                    else:
                        error_msg = transfer_result.error if transfer_result else "Unknown error"
                        logger.error(f"❌ Autonomous transfer failed: {error_msg}")
                        return None
        else:
            # No position expected - use regular minimum buffer
            required_spot_funds = min_spot_buffer_usd
        
        # Calculate excess spot funds (above required reserves)
        excess_spot = spot_balance - required_spot_funds
        
        if excess_spot < min_transfer_usd:
            reason = f"position opening reserve (${required_spot_funds:.2f})" if should_open else f"minimum buffer (${min_spot_buffer_usd:.2f})"
            logger.debug(f"No significant excess in spot wallet: ${excess_spot:.2f} after {reason} (need ${min_transfer_usd}+ to transfer)")
            return None
        
        # Plan consolidation transfer
        transfer_plan = TransferPlan(
            from_wallet="spot",
            to_wallet="perp",
            amount=excess_spot,
            asset="USDC",
            priority=1,
            reason=f"Consolidate ${excess_spot:.2f} excess funds to perp for capital efficiency"
        )
        
        reserve_msg = f"${required_spot_funds:.2f} (${spot_funds_needed:.2f} for position + ${min_spot_buffer_usd:.2f} buffer)" if should_open else f"${min_spot_buffer_usd:.2f} buffer"
        logger.info(f"Consolidating funds: ${excess_spot:.2f} spot → perp (keeping {reserve_msg})")
        
        # Execute transfer
        transfer_results = transfers.execute_transfer_sequence([transfer_plan])
        transfer_result = transfer_results[0] if transfer_results else None
        
        if transfer_result and transfer_result.success:
            logger.info(f"Fund consolidation successful: ${excess_spot:.2f} moved to perp wallet")
            
            # Send telegram notification if available
            if telegram:
                try:
                    asyncio.create_task(telegram.send_message(
                        f"💰 Fund Consolidation\n"
                        f"Moved ${excess_spot:.2f} from spot → perp\n"
                        f"Reason: Capital efficiency optimization",
                        level="info"
                    ))
                except Exception as e:
                    logger.warning(f"Failed to send fund consolidation notification: {e}")
        else:
            error_msg = transfer_result.error if transfer_result else "Unknown error"
            logger.warning(f"Fund consolidation failed: {error_msg}")
        
        return transfer_result
        
    except Exception as e:
        logger.error(f"Failed to consolidate funds for {asset}: {e}")
        return None


def get_fund_distribution_summary(asset: str) -> dict:
    """
    Get summary of current fund distribution for analysis.
    
    Returns:
        Dictionary with balance distribution information
    """
    try:
        spot_balance = helpers.get_spot_available_balance("USDC")
        perp_balance = helpers.get_perp_balance()
        total_balance = spot_balance + perp_balance
        
        # Get position info for context
        current_position = helpers.get_perp_position(asset)
        position_size = abs(current_position.get('size', 0))
        
        result = {
            "spot_balance": spot_balance,
            "perp_balance": perp_balance,
            "total_balance": total_balance,
            "spot_percentage": (spot_balance / total_balance * 100) if total_balance > 0 else 0,
            "perp_percentage": (perp_balance / total_balance * 100) if total_balance > 0 else 0,
            "position_size": position_size
        }
        
        if position_size > 0:
            current_price = helpers.get_current_price(asset)
            position_value = position_size * current_price
            
            # Get configured leverage for margin calculation
            from src.utils.config import ConfigManager
            config_manager = ConfigManager(asset)
            leverage = config_manager.get_value('trading.leverage', 5)
            required_margin = position_value / leverage
            
            result.update({
                "position_value": position_value,
                "required_margin": required_margin,
                "excess_perp_funds": perp_balance - required_margin,
                "capital_efficiency": (required_margin / perp_balance * 100) if perp_balance > 0 else 0,
                "leverage": leverage
            })
        
        return result
        
    except Exception as e:
        logger.error(f"Failed to get fund distribution for {asset}: {e}")
        return {}


def log_fund_distribution(asset: str) -> None:
    """Log current fund distribution for monitoring."""
    try:
        summary = get_fund_distribution_summary(asset)
        if not summary:
            return
            
        logger.info(f"Fund Distribution - {asset}: "
                   f"Spot: ${summary['spot_balance']:.2f} ({summary['spot_percentage']:.1f}%), "
                   f"Perp: ${summary['perp_balance']:.2f} ({summary['perp_percentage']:.1f}%)")
        
        if summary.get('position_size', 0) > 0:
            logger.debug(f"Position Efficiency - {asset}: "
                        f"Margin: ${summary['required_margin']:.2f}, "
                        f"Efficiency: {summary['capital_efficiency']:.1f}%")
    except Exception as e:
        logger.warning(f"Failed to log fund distribution: {e}")