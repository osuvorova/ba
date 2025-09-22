"""
Position Health Monitoring (Level 3) - Simplified

This module provides basic health monitoring for state persistence.
The intelligent rebalancing system now handles all risk management.
"""

from src.utils.logger import get_logger
from src.atomic import helpers
from src.models.atomic_models import HealthMetrics
from .lifecycle import get_position_status

logger = get_logger(__name__)


def monitor_position_health(asset: str) -> HealthMetrics:
    """
    Monitor basic position health metrics for state persistence.
    
    Args:
        asset: Trading asset (e.g., "HYPE")
        
    Returns:
        HealthMetrics with basic health data
    """
    try:
        # Get basic health data
        margin_info = helpers.get_margin_info()
        liquidation_info = helpers.get_liquidation_info(asset)
        account_equity = helpers.get_account_equity()
        position_state = get_position_status(asset)
        
        # Basic calculations for health metrics
        margin_ratio = margin_info.ratio
        liquidation_distance_pct = liquidation_info.distance_pct
        
        return HealthMetrics(
            asset=asset,
            margin_ratio=margin_ratio,
            liquidation_distance_pct=liquidation_distance_pct,
            account_equity=account_equity,
            unrealized_pnl=0.0,  # Could be calculated if needed
            deleveraging_level=0,
            requires_deleveraging=False,  # Intelligent rebalancing handles this now
            kill_switch_triggered=False
        )
        
    except Exception as e:
        logger.error(f"Failed to monitor position health for {asset}: {e}")
        # Return safe defaults
        return HealthMetrics(
            asset=asset,
            margin_ratio=1.0,
            liquidation_distance_pct=100.0,
            account_equity=0.0,
            unrealized_pnl=0.0,
            deleveraging_level=0,
            requires_deleveraging=False,
            kill_switch_triggered=False
        )