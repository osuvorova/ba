"""Base exchange interface according to TECHSPEC_V2."""

from abc import ABC, abstractmethod
from typing import Dict, List, Optional, Any, TYPE_CHECKING

if TYPE_CHECKING:
    from src.models.data_models import ValidationResult


class BaseExchange(ABC):
    """Base class for exchange integrations - Level 1 Foundation."""
    
    def __init__(self, testnet: bool = True):
        self.testnet = testnet
    
    # Account Data Methods
    @abstractmethod
    def get_spot_balance(self, asset: str = "USDC") -> float:
        """Get spot balance for asset."""
        pass
    
    @abstractmethod
    def get_spot_available_balance(self, asset: str = "USDC") -> float:
        """Get available spot balance (not held in orders)."""
        pass
    
    @abstractmethod
    def get_perp_free_margin(self) -> float:
        """Get free margin in perpetual account."""
        pass
    
    @abstractmethod
    def get_spot_position(self, asset: str) -> float:
        """Get spot position for asset."""
        pass
    
    @abstractmethod
    def get_perp_position(self, asset: str) -> Dict[str, Any]:
        """Get perpetual position for asset. Returns: {"size": float, "entry_price": float, "unrealized_pnl": float}"""
        pass
    
    @abstractmethod
    def get_margin_info(self) -> Dict[str, float]:
        """Get margin information. Returns: {"total": float, "used": float, "free": float, "ratio": float}"""
        pass
    
    @abstractmethod
    def get_liquidation_info(self, asset: str) -> Dict[str, float]:
        """Get liquidation info. Returns: {"price": float, "distance_pct": float}"""
        pass
    
    @abstractmethod
    def get_account_equity(self) -> float:
        """Get total account value - CRITICAL for risk assessment."""
        pass
    
    @abstractmethod
    def get_margin_ratio(self) -> float:
        """Get margin ratio - CRITICAL for risk assessment."""
        pass
    
    @abstractmethod
    def get_position_margin_type(self, position: Dict) -> str:
        """Get margin type for position. Returns: "cross" or "isolated"."""
        pass
    
    @abstractmethod
    def is_margin_mode_cross(self) -> bool:
        """Check if using cross margin mode."""
        pass
    
    # Market Data Methods
    @abstractmethod
    def get_current_price(self, asset: str) -> float:
        """Get current market price for asset."""
        pass
    
    @abstractmethod
    def get_spot_market_price(self, asset: str) -> float:
        """Get spot market price for asset."""
        pass
    
    @abstractmethod
    def get_funding_rate(self, asset: str) -> float:
        """Get current funding rate - CRITICAL for funding arbitrage."""
        pass
    
    @abstractmethod
    def get_max_leverage(self, asset: str) -> float:
        """Get maximum leverage - CRITICAL for position sizing."""
        pass
    
    @abstractmethod
    def get_market_info(self, asset: str) -> Dict[str, Any]:
        """Get market info. Returns: {"tick_size": float, "min_order_size": float, "max_leverage": int}"""
        pass
    
    @abstractmethod
    def get_spot_symbol(self, asset: str) -> str:
        """Get spot symbol for asset (e.g., "@1035" for "HYPE")."""
        pass
    
    @abstractmethod
    def get_perp_symbol(self, asset: str) -> str:
        """Get perpetual symbol for asset (e.g., "HYPE" for "HYPE")."""
        pass
    
    @abstractmethod
    def get_fee_rates(self) -> Dict[str, float]:
        """Get fee rates. Returns: {"taker": float, "maker": float}"""
        pass
    
    # Precision Methods - CRITICAL for order placement
    @abstractmethod
    def get_price_precision(self, asset: str) -> int:
        """Get number of decimal places for price."""
        pass
    
    @abstractmethod
    def get_size_precision(self, asset: str) -> int:
        """Get number of decimal places for size."""
        pass
    
    @abstractmethod
    def get_tick_size(self, asset: str) -> float:
        """Get minimum price increment."""
        pass
    
    @abstractmethod
    def get_min_order_size(self, asset: str) -> float:
        """Get minimum order size."""
        pass
    
    
    @abstractmethod
    def round_size_to_precision(self, asset: str, size: float) -> float:
        """Round size to correct precision."""
        pass
    
    @abstractmethod
    def validate_order_precision(self, asset: str, price: float, size: float) -> 'ValidationResult':
        """Validate order precision."""
        pass
    
    # Order Management Methods
    @abstractmethod
    def place_spot_order(self, asset: str, side: str, size: float, price: float) -> Dict[str, Any]:
        """Place spot order."""
        pass
    
    @abstractmethod
    def place_perp_order(self, asset: str, side: str, size: float, price: float, leverage: Optional[int] = None) -> Dict[str, Any]:
        """Place perpetual order."""
        pass
    
    @abstractmethod
    def get_order_status(self, order_id: str) -> Dict[str, Any]:
        """Get order status - CRITICAL for order monitoring."""
        pass
    
    @abstractmethod
    def get_open_orders(self) -> List[Dict[str, Any]]:
        """Get open orders - IMPORTANT for cleanup."""
        pass
    
    @abstractmethod
    def get_recent_fills(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get recent fills to verify executions."""
        pass
    
    @abstractmethod
    def cancel_order(self, order_id: str) -> bool:
        """Cancel single order."""
        pass
    
    @abstractmethod
    def cancel_all_orders(self, asset: str = None) -> Dict[str, Any]:
        """Cancel all orders - IMPORTANT for cleanup."""
        pass

    # Stop-Loss Methods - Emergency Safety System
    @abstractmethod
    def place_stop_loss_order(self, asset: str, side: str, size: float, trigger_price: float, reduce_only: bool = True) -> Dict[str, Any]:
        """Place stop-loss order using market execution for emergency protection."""
        pass

    @abstractmethod
    def get_trigger_orders(self, asset: Optional[str] = None) -> List[Dict[str, Any]]:
        """Get active stop-loss and take-profit orders."""
        pass

    @abstractmethod
    def cancel_trigger_orders(self, order_ids: List[str]) -> Dict[str, Any]:
        """Cancel multiple stop-loss/take-profit orders efficiently."""
        pass
    
    @abstractmethod
    def check_order_filled(self, order_result: Dict) -> bool:
        """Quick check if order is filled."""
        pass
    
    # Transfer Methods
    @abstractmethod
    def internal_transfer(self, from_wallet: str, to_wallet: str, amount: float, asset: str = "USDC") -> Dict[str, Any]:
        """Execute internal transfer between wallets."""
        pass
    
    @abstractmethod
    def safe_internal_transfer(self, from_wallet: str, to_wallet: str, amount: float, config: Dict = None) -> bool:
        """Execute transfer with safety constraints."""
        pass
    
    # Emergency & Safety Methods - CRITICAL for kill switches
    @abstractmethod
    def close_spot_position_market(self, asset: str, size: float = None) -> Dict[str, Any]:
        """Close spot position with market order."""
        pass
    
    @abstractmethod
    def close_perp_position_market(self, asset: str, size: float = None) -> Dict[str, Any]:
        """Close perpetual position with market order."""
        pass
    
    @abstractmethod
    def emergency_close_all(self) -> Dict[str, Any]:
        """Emergency close all positions."""
        pass
    
    @abstractmethod
    def check_stop_flag(self) -> bool:
        """Check manual stop mechanism."""
        pass
    
    # Connection Methods
    @abstractmethod
    def test_connection(self) -> bool:
        """Test API connection."""
        pass
    
    @abstractmethod
    def get_account_health(self) -> Dict[str, Any]:
        """Get account health status."""
        pass
    
    # Helper Methods (Internal implementation support)
    @abstractmethod
    def _find_spot_symbol_for_perp_asset(self, perp_asset: str) -> Optional[str]:
        """Find spot symbol for perpetual asset."""
        pass
    
    @abstractmethod
    def _extract_order_id(self, result: Dict) -> Optional[str]:
        """Extract order ID from HL response."""
        pass
    
    @abstractmethod
    def round_size_down_to_precision(self, asset: str, size: float) -> float:
        """Alternative rounding method."""
        pass
    
    # EVM Wallet Methods - CRITICAL for USDT management
    @abstractmethod
    def get_evm_usdt_balance(self) -> float:
        """Get USDT balance in EVM wallet."""
        pass
    
    @abstractmethod
    def transfer_evm_to_spot(self, amount: float, asset: str = "USDT") -> Dict[str, Any]:
        """Transfer USDT from EVM wallet to Hyperliquid spot wallet."""
        pass
    
    @abstractmethod
    def convert_usdt_to_usdc(self, amount: float) -> Dict[str, Any]:
        """Convert USDT to USDC in spot wallet."""
        pass
    
