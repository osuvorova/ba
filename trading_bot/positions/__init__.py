"""
Level 3: Position Operations

Business logic layer that orchestrates atomic operations for funding arbitrage.

Core modules:
- lifecycle: Position opening, closing, and lifecycle management
- health: Basic health monitoring and metrics
- intelligent_rebalancing: Unified intelligent rebalancing system (replaces old delta_neutral, optimization modules)
- fund_management: Fund allocation and transfer logic

This layer leverages Level 2 atomic operations to implement the core business logic
for delta-neutral funding arbitrage while maintaining clean separation of concerns.

Note: The intelligent_rebalancing module now provides unified position management,
replacing the old separate delta correction, deleveraging, and rebalancing systems.
"""

__version__ = "2.0.0"

# Export main position operation functions
from .lifecycle import (
    open_delta_neutral_position,
    close_position,
    get_position_status,
    calculate_optimal_position_size,
)

from .health import (
    monitor_position_health,
)

from .intelligent_rebalancing import (
    check_delta_neutrality,
    calculate_delta_metrics,
)

__all__ = [
    # Position Lifecycle
    "open_delta_neutral_position",
    "close_position", 
    "get_position_status",
    
    # Health Monitoring
    "monitor_position_health",
    
    # Delta Management
    "check_delta_neutrality",
    "calculate_delta_metrics",
    "calculate_optimal_position_size",
]