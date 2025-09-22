"""Data models according to TECHSPEC_V2."""

from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any


@dataclass
class PrecisionInfo:
    """Precision information for asset trading."""
    asset: str
    price_precision: int      # Decimal places for price
    size_precision: int       # Decimal places for size  
    tick_size: float         # Minimum price increment
    min_order_size: float    # Minimum order size
    max_order_size: float    # Maximum order size (if applicable)
    step_size: float         # Minimum size increment


@dataclass
class OrderResult:
    """Result of order operation."""
    success: bool
    order_id: Optional[str] = None
    filled_size: float = 0.0
    filled_price: float = 0.0
    status: str = "pending"  # pending, filled, partial, cancelled, failed
    error: Optional[str] = None


@dataclass
class MarketMetadata:
    """Market metadata for asset."""
    asset: str
    tick_size: float
    min_order_size: float
    max_leverage: int
    spot_symbol: str
    perp_symbol: str
    precision_info: PrecisionInfo  # CRITICAL precision data


@dataclass
class ValidationResult:
    """Result of validation operation."""
    valid: bool
    error_message: Optional[str] = None
    warnings: List[str] = field(default_factory=list)
    corrected_price: Optional[float] = None  # Precision-corrected price
    corrected_size: Optional[float] = None   # Precision-corrected size


@dataclass
class FundingInfo:
    """Funding rate information."""
    asset: str
    current_rate: float          # Current funding rate (8-hour)
    annualized_rate: float      # Annualized rate
    predicted_rate: float       # Next funding rate
    time_to_funding: int        # Seconds until next funding
    is_positive: bool           # True if positive funding


@dataclass
class AccountHealth:
    """Account health metrics."""
    equity: float
    margin_ratio: float
    liquidation_distance_pct: float
    health_score: int           # 0-100 health score
    risk_level: str            # "low", "medium", "high", "critical"
    margin_type: str           # "cross", "isolated"


@dataclass
class EmergencyResult:
    """Result of emergency operations."""
    success: bool
    positions_closed: List[str]  # Assets that were closed
    orders_cancelled: int        # Number of orders cancelled
    total_time_seconds: float    # Total execution time
    error: Optional[str] = None


@dataclass
class OptimalSize:
    """Optimal position size calculation."""
    asset: str
    asset_amount: float
    usd_value: float
    spot_size: float
    perp_size: float
    leverage: int
    required_spot_funds: float
    required_perp_funds: float


@dataclass
class DeltaResult:
    """Result of delta neutrality operation."""
    success: bool
    delta_percentage: float
    action_taken: str
    correction_amount: float
    error: Optional[str] = None


@dataclass
class PositionResult:
    """Result of position operation."""
    success: bool
    position_updated: bool
    delta_maintained: bool
    error: Optional[str] = None


@dataclass
class HealthStatus:
    """Health monitoring status."""
    margin_ratio: float
    liquidation_distance: float
    equity_status: str
    overall_health_score: int


@dataclass
class DeleveragingAction:
    """Deleveraging action details."""
    risk_level: str              # "warning", "critical", "emergency"
    liquidation_distance: float
    reduction_percentage: float
    margin_injection_percentage: float


@dataclass
class DeleveragingResult:
    """Result of deleveraging operation."""
    success: bool
    execution_results: Dict[str, Any]
    margin_injection_results: Dict[str, Any]
    position_reduction_results: Dict[str, Any]
    error: Optional[str] = None


@dataclass
class TransferResult:
    """Result of transfer operation."""
    success: bool
    transfer_id: Optional[str] = None
    amount_transferred: float = 0.0
    from_wallet: str = ""
    to_wallet: str = ""
    error: Optional[str] = None


@dataclass
class PositionInfo:
    """Position information."""
    asset: str
    size: float
    entry_price: float
    unrealized_pnl: float
    margin_used: float


@dataclass
class MarginInfo:
    """Margin information."""
    total: float
    used: float
    free: float
    ratio: float


@dataclass
class LiquidationInfo:
    """Liquidation information."""
    price: float
    distance_pct: float