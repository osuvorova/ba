"""Data models for Level 2 Atomic Operations."""

from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any


@dataclass
class OrderResult:
    """Result of an order placement operation."""
    success: bool
    order_id: Optional[str] = None
    filled_size: float = 0.0
    filled_price: float = 0.0
    status: str = "pending"  # pending, filled, partial, cancelled, failed
    error: Optional[str] = None


@dataclass
class OrderParams:
    """Parameters for order placement."""
    asset: str
    side: str  # "buy" or "sell"
    size: float
    price: Optional[float] = None  # None for market orders
    leverage: Optional[int] = None  # For perp orders only


@dataclass  
class CoordinatedResult:
    """Result of coordinated spot + perp order placement."""
    success: bool
    spot_result: OrderResult
    perp_result: OrderResult
    coordination_time_ms: float
    both_filled: bool = False
    error: Optional[str] = None


@dataclass
class OrderStatus:
    """Status of an order."""
    order_id: str
    status: str  # "pending", "filled", "partial", "cancelled", "failed"
    filled_size: float
    remaining_size: float
    filled_price: float
    error: Optional[str] = None


@dataclass
class OrderInfo:
    """Detailed information about an order."""
    order_id: str
    asset: str
    side: str
    size: float
    price: float
    status: str
    filled_size: float
    created_time: int
    market_order: bool = False


@dataclass  
class PrecisionInfo:
    """Precision information for an asset."""
    asset: str
    price_precision: int
    size_precision: int
    tick_size: float
    min_order_size: float
    max_order_size: float
    step_size: float


@dataclass
class MarketMetadata:
    """Complete market metadata for an asset."""
    asset: str
    tick_size: float
    min_order_size: float
    max_leverage: int
    spot_symbol: str
    perp_symbol: str
    precision_info: PrecisionInfo


@dataclass
class TransferResult:
    """Result of a wallet transfer operation."""
    success: bool
    transfer_id: Optional[str] = None
    amount: float = 0.0
    from_wallet: str = ""
    to_wallet: str = ""
    asset: str = "USDC"
    error: Optional[str] = None


@dataclass
class TransferPlan:
    """Plan for a wallet transfer."""
    from_wallet: str
    to_wallet: str  
    amount: float
    asset: str
    priority: int  # Execution order (1 = first)
    reason: str  # Why this transfer is needed


@dataclass
class PositionInfo:
    """Position information for an asset."""
    asset: str
    size: float
    entry_price: float
    unrealized_pnl: float
    side: str  # "long", "short", or "none"


@dataclass
class MarginInfo:
    """Margin account information."""
    total: float
    used: float
    free: float
    ratio: float  # used/total


@dataclass
class LiquidationInfo:
    """Liquidation information for an asset."""
    asset: str
    price: float
    distance_pct: float


# Position-specific data models (Level 3)

@dataclass
class PositionState:
    """Complete state of a delta-neutral position."""
    asset: str
    spot_size: float = 0.0
    perp_size: float = 0.0
    spot_entry_price: float = 0.0
    perp_entry_price: float = 0.0
    spot_value_usd: float = 0.0
    perp_value_usd: float = 0.0
    delta_pct: float = 0.0
    delta_abs: float = 0.0
    is_delta_neutral: bool = False
    opened_at: int = 0
    last_rebalance_at: int = 0
    
    # Stop-Loss Protection State
    spot_stop_loss_order_id: Optional[str] = None
    perp_stop_loss_order_id: Optional[str] = None
    spot_stop_loss_price: Optional[float] = None
    perp_stop_loss_price: Optional[float] = None
    stop_loss_distance_pct: Optional[float] = None
    last_stop_loss_update: Optional[int] = None


@dataclass
class StopLossLevels:
    """Stop-loss price levels for coordinated protection."""
    asset: str
    current_liquidation_distance_pct: float
    spot_stop_loss_price: float
    perp_stop_loss_price: float
    spot_side: str  # "sell" to close long spot position
    perp_side: str  # "buy" to close short perp position
    trigger_distance_pct: float  # Distance from liquidation when stop-loss triggers
    safety_buffer_pct: float = 5.0  # Fixed 5% safety buffer


@dataclass
class StopLossResult:
    """Result of stop-loss placement operations."""
    success: bool
    spot_result: Optional[Dict[str, Any]] = None
    perp_result: Optional[Dict[str, Any]] = None
    spot_order_id: Optional[str] = None
    perp_order_id: Optional[str] = None
    error: Optional[str] = None
    placement_time_ms: float = 0.0


@dataclass
class StopLossValidation:
    """Validation result for stop-loss setup correctness."""
    valid: bool
    spot_validation: Dict[str, Any]
    perp_validation: Dict[str, Any]
    distance_check: Dict[str, Any]
    error_messages: List[str]


@dataclass  
class DeltaMetrics:
    """Delta neutrality metrics."""
    asset: str
    spot_value_usd: float
    perp_value_usd: float
    delta_abs: float
    delta_pct: float
    is_neutral: bool
    threshold_pct: float = 0.1  # 0.1% threshold
    requires_correction: bool = False


@dataclass
class HealthMetrics:
    """Position health monitoring metrics."""
    asset: str
    margin_ratio: float
    liquidation_distance_pct: float
    account_equity: float
    unrealized_pnl: float
    deleveraging_level: int = 0  # 0=ok, 1=30%, 2=20%, 3=10% (emergency)
    requires_deleveraging: bool = False
    kill_switch_triggered: bool = False


@dataclass
class DeleveragingPlan:
    """Plan for position deleveraging."""
    asset: str
    current_level: int
    target_level: int
    reduction_pct: float
    spot_reduction: float
    perp_reduction: float
    method: str  # "limit" or "market"
    reason: str


@dataclass
class PositionSizingResult:
    """Result of optimal position sizing calculation."""
    asset: str
    total_available_usd: float
    recommended_position_usd: float
    spot_allocation_usd: float
    perp_allocation_usd: float
    required_transfers: List[TransferPlan]
    max_position_size: float
    size_limited_by: str  # "spot_balance", "perp_margin", "leverage", etc.


@dataclass
class RebalancingPlan:
    """Plan for position rebalancing."""
    asset: str  
    current_position: PositionState
    target_additional_usd: float
    spot_adjustment: float
    perp_adjustment: float
    required_transfers: List[TransferPlan]
    expected_orders: List[OrderParams]
    rebalancing_reason: str


@dataclass
class PositionOperationResult:
    """Result of a position operation."""
    success: bool
    position_state: Optional[PositionState] = None
    orders_executed: List[OrderResult] = None
    transfers_executed: List[TransferResult] = None
    delta_achieved: Optional[DeltaMetrics] = None
    operation_time_ms: float = 0.0
    error: Optional[str] = None


# Re-export ValidationResult from existing models
from src.models.data_models import ValidationResult

__all__ = [
    # Level 2 models
    'OrderResult', 'OrderParams', 'CoordinatedResult', 'OrderStatus', 'OrderInfo',
    'PrecisionInfo', 'MarketMetadata', 'TransferResult', 'TransferPlan',
    'PositionInfo', 'MarginInfo', 'LiquidationInfo', 'ValidationResult',
    
    # Level 3 position models
    'PositionState', 'DeltaMetrics', 'HealthMetrics', 'DeleveragingPlan',
    'PositionSizingResult', 'RebalancingPlan', 'PositionOperationResult'
]