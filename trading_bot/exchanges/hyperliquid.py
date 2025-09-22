"""Hyperliquid exchange integration - Level 1 Foundation."""

import os
from typing import Dict, List, Optional, Any
from pathlib import Path

from hyperliquid.info import Info
from hyperliquid.exchange import Exchange
from hyperliquid.utils import constants
import eth_account
from web3 import Web3
import time
import math

from src.exchanges.base import BaseExchange
from src.utils.logger import get_logger
from src.models.data_models import ValidationResult

logger = get_logger(__name__)


class HyperliquidExchange(BaseExchange):
    """Hyperliquid exchange implementation - Clean HL SDK wrapper."""
    
    def __init__(self, testnet: bool = True, config_manager=None):
        super().__init__(testnet)
        self.config_manager = config_manager
        
        # Initialize SDK components
        self.info = Info(constants.TESTNET_API_URL if testnet else constants.MAINNET_API_URL, skip_ws=True)
        
        # Get private key for trading
        private_key = os.getenv('HYPERLIQUID_PRIVATE_KEY')
        if not private_key:
            raise ValueError("HYPERLIQUID_PRIVATE_KEY environment variable required")
        
        # Initialize account and exchange
        account = eth_account.Account.from_key(private_key)
        self.exchange = Exchange(account, constants.TESTNET_API_URL if testnet else constants.MAINNET_API_URL, account_address=account.address)
        self.account_address = account.address
        
        # Cache for symbol metadata
        self._symbol_cache: Dict[str, Any] = {}
        
        # Load asset mappings for spot-perp coordination
        self._asset_mappings = self._load_asset_mappings()

        # Initialize builder configuration
        self._builder_config = self._load_builder_config()
        self._approval_cache = {
            'status': None,
            'timestamp': 0,
            'max_fee_approved': 0,
            'ttl_minutes': self._builder_config.get('approval_cache_ttl_minutes', 60)
        }

        # Initialize CoreWriter and execution router
        self._init_corewriter_integration()

        logger.info(f"Initialized Hyperliquid exchange ({'testnet' if testnet else 'mainnet'})")
        if self._builder_config.get('enabled'):
            logger.info(f"🏗️ Builder fees enabled: {self._builder_config['wallet_address']} ({self._builder_config['fee_basis_points']}bp)")
        if self.config_manager and self.config_manager.get_value('corewriter.enabled', False):
            logger.info(f"🏗️ CoreWriter integration enabled")
    
    def _load_asset_mappings(self) -> Dict[str, Dict[str, Any]]:
        """Load asset mappings from YAML configuration."""
        import yaml
        import os
        
        try:
            mappings_file = os.path.join(os.path.dirname(__file__), '..', '..', 'config', 'asset_mappings.yaml')
            if os.path.exists(mappings_file):
                with open(mappings_file, 'r') as f:
                    data = yaml.safe_load(f)
                return data.get('asset_mappings', {})
            else:
                logger.warning(f"Asset mappings file not found: {mappings_file}")
                return {}
        except Exception as e:
            logger.error(f"Error loading asset mappings: {e}")
            return {}

    def _load_builder_config(self) -> Dict[str, Any]:
        """Load and validate builder configuration."""
        try:
            if self.config_manager:
                return self.config_manager.validate_builder_config()
            else:
                # Safe defaults when no config manager
                return {
                    'enabled': False,
                    'validated': True,
                    'wallet_address': None,
                    'fee_basis_points': 0
                }
        except Exception as e:
            logger.error(f"Error loading builder configuration: {e}")
            # Return safe defaults on error
            return {
                'enabled': False,
                'validated': False,
                'error': str(e),
                'wallet_address': None,
                'fee_basis_points': 0
            }

    # Account Data Methods
    def get_spot_balance(self, asset: str = "USDC") -> float:
        """Get spot balance for asset using asset mappings."""
        try:
            balances = self.info.spot_user_state(self.account_address)
            if not balances or 'balances' not in balances:
                return 0.0
            
            # Use mapped spot token name if available, fallback to asset name
            spot_token = self._asset_mappings.get(asset, {}).get('spot_token', asset)
            logger.info(f"🔍 get_spot_balance({asset}) using {'mapped' if asset in self._asset_mappings else 'direct'} token: {spot_token}")
            
            for balance in balances['balances']:
                if balance['coin'] == spot_token:
                    logger.info(f"✅ Found {spot_token} balance: {balance['total']}")
                    return float(balance['total'])
            
            logger.warning(f"❌ No balance found for {spot_token} (original asset: {asset})")
            return 0.0
            
        except Exception as e:
            logger.error(f"Error getting spot balance for {asset}: {e}")
            return 0.0
    
    def get_spot_available_balance(self, asset: str = "USDC") -> float:
        """Get available spot balance (not held in orders) using asset mappings."""
        try:
            balances = self.info.spot_user_state(self.account_address)
            if not balances or 'balances' not in balances:
                return 0.0
            
            # Use mapped spot token name if available, fallback to asset name
            spot_token = self._asset_mappings.get(asset, {}).get('spot_token', asset)
            logger.info(f"🔍 get_spot_available_balance({asset}) using {'mapped' if asset in self._asset_mappings else 'direct'} token: {spot_token}")
            
            for balance in balances['balances']:
                if balance['coin'] == spot_token:
                    total = float(balance['total'])
                    hold = float(balance['hold'])
                    available = total - hold
                    logger.info(f"✅ Found {spot_token} available balance: {available} (total: {total}, hold: {hold})")
                    return available
            
            logger.warning(f"❌ No available balance found for {spot_token} (original asset: {asset})")
            return 0.0
            
        except Exception as e:
            logger.error(f"Error getting available spot balance for {asset}: {e}")
            return 0.0
    
    def get_perp_free_margin(self) -> float:
        """Get free margin in perpetual account (USD, not USDC)."""
        try:
            user_state = self.info.user_state(self.account_address)
            if not user_state or 'marginSummary' not in user_state:
                return 0.0
            
            margin_summary = user_state['marginSummary']
            account_value = float(margin_summary.get('accountValue', 0))
            margin_used = float(margin_summary.get('totalMarginUsed', 0))
            return account_value - margin_used  # Free margin = Total - Used
            
        except Exception as e:
            logger.error(f"Error getting perp free margin: {e}")
            return 0.0
    
    def get_spot_position(self, asset: str) -> float:
        """Get spot position for asset."""
        return self.get_spot_balance(asset)
    
    def get_perp_position(self, asset: str) -> Dict[str, Any]:
        """Get perpetual position for asset."""
        try:
            user_state = self.info.user_state(self.account_address)
            if not user_state or 'assetPositions' not in user_state:
                return {"size": 0.0, "entry_price": 0.0, "unrealized_pnl": 0.0}
            
            for position in user_state['assetPositions']:
                if position['position']['coin'] == asset:
                    pos_data = position['position']
                    return {
                        "size": float(pos_data.get('szi', 0)),
                        "entry_price": float(pos_data.get('entryPx', 0)),
                        "unrealized_pnl": float(pos_data.get('unrealizedPnl', 0))
                    }
            
            return {"size": 0.0, "entry_price": 0.0, "unrealized_pnl": 0.0}
            
        except Exception as e:
            logger.error(f"Error getting perp position for {asset}: {e}")
            return {"size": 0.0, "entry_price": 0.0, "unrealized_pnl": 0.0}
    
    def get_margin_info(self) -> Dict[str, float]:
        """Get margin information."""
        try:
            user_state = self.info.user_state(self.account_address)
            if not user_state or 'marginSummary' not in user_state:
                return {"total": 0.0, "used": 0.0, "free": 0.0, "ratio": 0.0}
            
            margin_summary = user_state['marginSummary']
            total = float(margin_summary.get('accountValue', 0))
            
            # CRITICAL FIX: Use crossMaintenanceMarginUsed for ratio calculation
            # This is the maintenance margin, not initial margin
            # The UI shows maintenance margin ratio, not initial margin ratio
            maintenance_margin = float(user_state.get('crossMaintenanceMarginUsed', 0))
            
            # For 'used', we still track totalMarginUsed for position sizing
            # But for ratio, we use maintenance margin like the UI does
            used = float(margin_summary.get('totalMarginUsed', 0))
            free = total - used  # Available margin for new positions
            
            # Calculate ratio using maintenance margin, not initial margin
            # This matches what Hyperliquid UI shows as "Cross Margin Ratio"
            ratio = maintenance_margin / total if total > 0 else 0.0
            
            return {
                "total": total,
                "used": used,
                "free": free,
                "ratio": ratio
            }
            
        except Exception as e:
            logger.error(f"Error getting margin info: {e}")
            return {"total": 0.0, "used": 0.0, "free": 0.0, "ratio": 0.0}
    
    def get_liquidation_info(self, asset: str) -> Dict[str, float]:
        """Get liquidation info."""
        try:
            user_state = self.info.user_state(self.account_address)
            if not user_state or 'assetPositions' not in user_state:
                return {"price": 0.0, "distance_pct": 100.0}
            
            for position in user_state['assetPositions']:
                if position['position']['coin'] == asset:
                    pos_data = position['position']
                    liquidation_px = pos_data.get('liquidationPx')
                    
                    if liquidation_px is None or liquidation_px == "":
                        logger.debug(f"No liquidation price found for {asset}: liquidationPx = {liquidation_px}")
                        return {"price": 0.0, "distance_pct": 100.0}
                    
                    liquidation_price = float(liquidation_px)
                    current_price = self.get_current_price(asset)
                    
                    if liquidation_price > 0 and current_price > 0:
                        distance_pct = abs(current_price - liquidation_price) / current_price * 100
                        return {"price": liquidation_price, "distance_pct": distance_pct}
            
            return {"price": 0.0, "distance_pct": 100.0}
            
        except Exception as e:
            logger.error(f"Error getting liquidation info for {asset}: {e}")
            return {"price": 0.0, "distance_pct": 100.0}
    
    def get_account_equity(self) -> float:
        """Get total account value - CRITICAL for risk assessment."""
        try:
            # Get perp account value
            user_state = self.info.user_state(self.account_address)
            perp_value = 0.0
            if user_state and 'marginSummary' in user_state:
                perp_value = float(user_state['marginSummary'].get('accountValue', 0))
            
            # Get spot wallet value
            spot_value = 0.0
            spot_state = self.info.spot_user_state(self.account_address)
            if spot_state and 'balances' in spot_state:
                for balance in spot_state['balances']:
                    coin = balance['coin']
                    total = float(balance['total'])
                    if total > 0:
                        if coin == 'USDC':
                            spot_value += total
                        elif coin.startswith('USDT'):
                            # CRITICAL FIX: Exclude USDT balances from equity calculation for rebalancing
                            # USDT should not be counted when determining position sizing for funding arbitrage
                            logger.debug(f"Excluding {total} {coin} from equity calculation (USDT not used for position sizing)")
                            continue
                        else:
                            # Get current price for non-USDC assets and add their USD value
                            try:
                                price = self.get_spot_market_price(coin)
                                spot_value += total * price
                            except Exception:
                                logger.warning(f"Could not get price for {coin}, excluding from equity")
            
            # CRITICAL FIX: Total equity = Perp account value + Spot wallet value
            total_equity = perp_value + spot_value
            logger.debug(f"Account equity: perp=${perp_value:.2f} + spot=${spot_value:.2f} = ${total_equity:.2f}")
            
            return total_equity
            
        except Exception as e:
            logger.error(f"Error getting account equity: {e}")
            return 0.0
    
    def get_margin_ratio(self) -> float:
        """Get margin ratio - CRITICAL for risk assessment."""
        margin_info = self.get_margin_info()
        return margin_info['ratio']
    
    def get_position_margin_type(self, position: Dict) -> str:
        """Get margin type for position."""
        # Hyperliquid uses cross margin by default
        return "cross"
    
    def is_margin_mode_cross(self) -> bool:
        """Check if using cross margin mode."""
        return True  # Hyperliquid uses cross margin
    
    # Market Data Methods
    def get_current_price(self, asset: str) -> float:
        """Get current market price for asset."""
        try:
            all_mids = self.info.all_mids()
            
            # Try direct lookup first (for perp assets)
            if asset in all_mids:
                return float(all_mids[asset])
            
            # For spot assets, get the spot symbol first
            spot_symbol = self.get_spot_symbol(asset)
            if spot_symbol and spot_symbol in all_mids:
                return float(all_mids[spot_symbol])
            
            # If not found, return 0 (will trigger error in helpers.py)
            return 0.0
            
        except Exception as e:
            logger.error(f"Error getting current price for {asset}: {e}")
            return 0.0
    
    def get_spot_market_price(self, asset: str) -> float:
        """Get spot market price for asset."""
        try:
            # For most assets, spot and perp prices are very close
            # Use perp price as proxy since spot prices aren't readily available in API
            return self.get_current_price(asset)
        except Exception as e:
            logger.error(f"Error getting spot market price for {asset}: {e}")
            return 0.0
    
    def get_funding_rate(self, asset: str) -> float:
        """Get current funding rate - CRITICAL for funding arbitrage."""
        try:
            # Get recent funding history (last 24 hours) to find the current funding rate
            import time
            current_time_ms = int(time.time() * 1000)
            start_time = current_time_ms - (24 * 60 * 60 * 1000)  # Last 24 hours
            
            funding_history = self.info.funding_history(asset, startTime=start_time)
            if funding_history and len(funding_history) > 0:
                # Get the latest funding rate from recent history
                latest_funding = funding_history[-1]
                funding_rate = float(latest_funding.get('fundingRate', 0))
                timestamp = latest_funding.get('time', 0)
                
                # Log with timestamp for debugging
                from datetime import datetime
                dt = datetime.fromtimestamp(timestamp / 1000) if timestamp else 'unknown'
                logger.debug(f"Latest funding rate for {asset}: {funding_rate} ({funding_rate * 100:.4f}%) at {dt}")
                return funding_rate
            return 0.0
        except Exception as e:
            logger.error(f"Error getting funding rate for {asset}: {e}")
            return 0.0
    
    def get_max_leverage(self, asset: str) -> float:
        """Get maximum leverage - CRITICAL for position sizing."""
        try:
            meta = self.info.meta()
            for asset_info in meta.get('universe', []):
                if asset_info['name'] == asset:
                    return float(asset_info.get('maxLeverage', 1))
            return 1.0
        except Exception as e:
            logger.error(f"Error getting max leverage for {asset}: {e}")
            return 1.0
    
    def get_market_info(self, asset: str) -> Dict[str, Any]:
        """Get market info."""
        try:
            meta = self.info.meta()
            for asset_info in meta.get('universe', []):
                if asset_info['name'] == asset:
                    return {
                        "tick_size": 1.0 / (10 ** int(asset_info.get('szDecimals', 8))),
                        "min_order_size": self.get_min_order_size(asset),
                        "max_leverage": int(asset_info.get('maxLeverage', 1))
                    }
            
            return {"tick_size": 0.001, "min_order_size": self.get_min_order_size(asset), "max_leverage": 1}
            
        except Exception as e:
            logger.error(f"Error getting market info for {asset}: {e}")
            return {"tick_size": 0.001, "min_order_size": self.get_min_order_size(asset), "max_leverage": 1}
    
    
    def get_spot_symbol(self, asset: str) -> str:
        """Get spot symbol for asset using asset mappings first, then fallback to auto-detection."""
        try:
            # Step 1: Check asset mappings first (PRIORITY)
            if asset in self._asset_mappings:
                mapping = self._asset_mappings[asset]
                spot_pair = mapping.get('spot_pair')
                if spot_pair:
                    logger.info(f"✅ Using asset mapping for {asset}: {spot_pair}")
                    return spot_pair
            
            # Step 2: Fallback to auto-detection (original logic)
            spot_meta = self.info.spot_meta_and_asset_ctxs()
            tokens = spot_meta[0]['tokens']
            universe = spot_meta[0]['universe']
            
            # Step 2a: Find the spot token (either direct or unit token)
            spot_token_index = None
            spot_token_name = None
            
            # Try exact match first
            for token in tokens:
                if token['name'] == asset:
                    spot_token_index = token['index']
                    spot_token_name = token['name']
                    break
            
            # If not found, try unit token (U + asset)
            if spot_token_index is None:
                unit_token = f"U{asset}"
                for token in tokens:
                    if token['name'] == unit_token:
                        spot_token_index = token['index']
                        spot_token_name = token['name']
                        break
            
            if spot_token_index is None:
                logger.warning(f"No spot token found for {asset} (tried {asset} and U{asset})")
                return None
            
            # Step 2b: Find the spot pair for this token (paired with USDC)
            usdc_index = 0
            
            for pair in universe:
                pair_tokens = pair.get('tokens', [])
                if pair_tokens == [spot_token_index, usdc_index]:
                    spot_pair_symbol = pair.get('name')
                    logger.debug(f"Found spot pair for {asset}: {spot_token_name} → {spot_pair_symbol}")
                    
                    # Optional: Add price coherence validation for assets with mappings
                    if asset in self._asset_mappings:
                        try:
                            self._validate_spot_perp_coherence(spot_pair_symbol, asset, spot_token_name)
                        except Exception as e:
                            logger.warning(f"Price coherence validation failed for {asset}: {e}")
                    
                    return spot_pair_symbol
            
            logger.warning(f"Found token {spot_token_name} but no USDC pair for {asset}")
            return None
            
        except Exception as e:
            logger.error(f"Error getting spot symbol for {asset}: {e}")
            return None
    
    def _validate_spot_perp_coherence(self, spot_symbol: str, perp_asset: str, base_token_name: str):
        """Validate price coherence between spot and perp (safety check)."""
        try:
            spot_price = self.get_spot_market_price(base_token_name)
            perp_price = self.get_current_price(perp_asset)
            
            if spot_price and perp_price:
                divergence_pct = abs(spot_price - perp_price) / perp_price * 100
                if divergence_pct > 1.0:  # 1% threshold
                    logger.warning(f"⚠️ Price divergence {divergence_pct:.3f}% for {spot_symbol}↔{perp_asset}")
                else:
                    logger.debug(f"✅ Price coherence OK for {spot_symbol}↔{perp_asset}: {divergence_pct:.3f}%")
        except Exception as e:
            logger.debug(f"Price coherence check skipped for {perp_asset}: {e}")
    
    def get_perp_symbol(self, asset: str) -> str:
        """Get perpetual symbol for asset."""
        return asset  # Perp symbols are the same as asset names
    
    def get_fee_rates(self) -> Dict[str, float]:
        """Get fee rates."""
        return {"taker": 0.0005, "maker": 0.0002}  # Hyperliquid fee rates
    
    # Precision Methods - CRITICAL for order placement
    def format_price(self, price: float) -> float:
        """Format price according to Hyperliquid's 5 significant digits rule."""
        return float(f"{price:.5g}")
    
    def get_perp_price_precision(self, asset: str) -> int:
        """Get perpetual price precision - returns fixed precision for 5 significant digits."""
        # Hyperliquid uses 5 significant digits, not szDecimals for price precision
        return 5
    
    def get_perp_size_precision(self, asset: str) -> int:
        """Get perpetual size precision based on szDecimals."""
        try:
            meta = self.info.meta()
            for asset_info in meta.get('universe', []):
                if asset_info['name'] == asset:
                    return int(asset_info.get('szDecimals', 0))
            return 0
        except Exception as e:
            logger.error(f"Error getting perp size precision for {asset}: {e}")
            return 0
    
    def get_spot_price_precision(self, asset: str) -> int:
        """Get spot price precision - uses same 5 significant digits rule."""
        # Hyperliquid uses 5 significant digits for both perp and spot prices
        return 5
    
    def get_spot_size_precision(self, asset: str) -> int:
        """Get spot token size precision."""
        try:
            spot_meta = self.info.spot_meta_and_asset_ctxs()
            tokens = spot_meta[0]['tokens']
            
            # Find spot token (exact or unit token)
            spot_token = None
            for token in tokens:
                if token['name'] == asset:
                    spot_token = token
                    break
            
            if not spot_token:
                unit_token = f"U{asset}"
                for token in tokens:
                    if token['name'] == unit_token:
                        spot_token = token
                        break
            
            if spot_token:
                # Use szDecimals for size precision
                return int(spot_token.get('szDecimals', 8))
            
            logger.warning(f"No spot token found for {asset}, using perp precision")
            return self.get_perp_size_precision(asset)
            
        except Exception as e:
            logger.error(f"Error getting spot size precision for {asset}: {e}")
            return 8
    
    def get_price_precision(self, asset: str) -> int:
        """Get price precision (defaults to perp for backward compatibility)."""
        return self.get_perp_price_precision(asset)
    
    def get_size_precision(self, asset: str) -> int:
        """Get size precision (defaults to perp for backward compatibility)."""
        return self.get_perp_size_precision(asset)
    
    def get_tick_size(self, asset: str) -> float:
        """Get minimum price increment."""
        precision = self.get_price_precision(asset)
        return 1.0 / (10 ** precision)
    
    def get_min_order_size(self, asset: str) -> float:
        """Get minimum order size from configuration."""
        if self.config_manager:
            return self.config_manager.get_value('orders.min_order_usd', 10.0)
        return 10.0  # Fallback: Hyperliquid minimum order size in USD
    
    
    def round_size_to_precision(self, asset: str, size: float) -> float:
        """Round size to correct precision."""
        precision = self.get_size_precision(asset)
        return round(size, precision)
    
    def round_size_down_to_precision(self, asset: str, size: float) -> float:
        """Round size DOWN to correct precision (for stop-loss orders to avoid insufficient balance)."""
        import math
        precision = self.get_size_precision(asset)
        multiplier = 10 ** precision
        return math.floor(size * multiplier) / multiplier
    
    def validate_order_precision(self, asset: str, price: float, size: float) -> ValidationResult:
        """Validate order precision."""
        try:
            corrected_price = self.format_price(price)
            corrected_size = self.round_size_to_precision(asset, size)
            
            warnings = []
            if abs(price - corrected_price) > 1e-10:
                warnings.append(f"Price rounded from {price} to {corrected_price}")
            
            if abs(size - corrected_size) > 1e-10:
                warnings.append(f"Size rounded from {size} to {corrected_size}")
            
            # CRITICAL: Check minimum order size - Hyperliquid requires $10 minimum
            # This was the root cause of "successful" orders not executing
            min_order_value = self.get_min_order_size(asset)
            current_price = self.get_current_price(asset)
            
            if current_price <= 0:
                return ValidationResult(
                    valid=False,
                    error_message=f"Cannot get current price for {asset}"
                )
            
            order_value = corrected_size * current_price
            
            if order_value < min_order_value:
                min_required_size = min_order_value / current_price
                return ValidationResult(
                    valid=False,
                    error_message=f"Order value ${order_value:.2f} below Hyperliquid minimum ${min_order_value:.0f}. Need size ≥ {min_required_size:.6f} {asset}"
                )
            
            return ValidationResult(
                valid=True,
                warnings=warnings,
                corrected_price=corrected_price if warnings else None,
                corrected_size=corrected_size if warnings else None
            )
            
        except Exception as e:
            return ValidationResult(
                valid=False,
                error_message=f"Validation error: {e}"
            )
    
    # Order Management Methods - Level 1 Implementation
    def place_spot_order(self, asset: str, side: str, size: float, price: float) -> Dict[str, Any]:
        """Place spot order."""
        try:
            logger.info(f"🔍 place_spot_order called with asset={asset}")
            
            # Handle spot market symbols (like @166) vs token names (like USDT0)
            if asset.startswith('@') or '/' in asset:
                # It's already a spot market symbol like '@166' or 'USDT0/USDC'
                spot_symbol = asset
                # For validation, extract the base asset name if needed
                validation_asset = asset.split('/')[0] if '/' in asset else asset
                logger.info(f"🔍 Using direct spot symbol: {spot_symbol}")
            else:
                # Try to find spot symbol for the token
                spot_symbol = self.get_spot_symbol(asset)
                logger.info(f"🔍 get_spot_symbol({asset}) returned: {spot_symbol}")
                if not spot_symbol:
                    return {"success": False, "error": f"No spot symbol found for {asset}"}
                validation_asset = asset
            
            # Skip precision validation for spot market symbols (they have their own rules)
            if not asset.startswith('@'):
                # Validate precision only for regular assets
                validation = self.validate_order_precision(validation_asset, price, size)
                if not validation.valid:
                    return {"success": False, "error": validation.error_message}
                # Use corrected values if precision was adjusted
                final_price = validation.corrected_price or price
                final_size = validation.corrected_size or size
            else:
                # For spot market symbols, use the values as-is
                final_price = price
                final_size = size
            
            # Hyperliquid spot order with optional builder parameters
            is_buy = side.lower() == "buy"
            order_type = {"limit": {"tif": "Gtc"}}

            # Add builder parameters if available with error handling
            try:
                builder_params = self._get_builder_params()
                if builder_params:
                    order_type["builder"] = builder_params
                    if self._builder_config.get('log_builder_activity', True):
                        logger.info(f"🏗️ Including builder fee: {builder_params['b']} ({builder_params['f']}bp)")
            except Exception as builder_error:
                if self._builder_config.get('fail_silently_on_error', True):
                    logger.warning(f"🏗️ Builder parameter error, continuing without: {builder_error}")
                else:
                    raise

            result = self.exchange.order(spot_symbol, is_buy, final_size, final_price, order_type)
            
            logger.info(f"Raw order response: {result}")
            
            if result and "status" in result and result["status"] == "ok":
                # Try to extract order ID from different possible locations
                order_id = None
                response_data = result.get("response", {}).get("data", {})
                
                if "statuses" in response_data and response_data["statuses"]:
                    status = response_data["statuses"][0]
                    logger.info(f"Order status: {status}")
                    
                    # Check for errors first
                    if "error" in status:
                        error_msg = status["error"]
                        logger.error(f"Order error: {error_msg}")
                        return {"success": False, "error": f"Order error: {error_msg}"}
                    
                    # Check if order is resting (limit order) or filled immediately  
                    if "resting" in status:
                        order_id = status["resting"].get("oid")
                    elif "filled" in status:
                        # Order filled immediately
                        logger.info("Order filled immediately")
                        order_id = "filled_immediately"
                
                return {
                    "success": True,
                    "order_id": order_id,
                    "status": "placed",
                    "raw_response": result
                }
            else:
                return {"success": False, "error": f"Order failed: {result}"}
                
        except Exception as e:
            logger.error(f"Error placing spot order for {asset}: {e}")
            return {"success": False, "error": str(e)}
    
    def place_perp_order(self, asset: str, side: str, size: float, price: float, leverage: Optional[int] = None) -> Dict[str, Any]:
        """Place perpetual order."""
        try:
            # ATTEMPT: Set leverage before placing order if specified (non-blocking)
            if leverage is not None:
                logger.info(f"Attempting to set leverage to {leverage}x for {asset}")
                try:
                    leverage_result = self.exchange.update_leverage(asset, int(leverage), is_cross=True)
                    logger.debug(f"Leverage update result: {leverage_result}")
                    
                    if leverage_result and leverage_result.get("status") == "ok":
                        logger.info(f"✅ Leverage successfully set to {leverage}x for {asset}")
                    else:
                        logger.warning(f"⚠️ Leverage update response: {leverage_result}")
                except Exception as lev_error:
                    logger.warning(f"⚠️ Leverage update failed for {asset}: {lev_error} - proceeding with order placement anyway")
                    # Don't return error - continue with order placement
            
            # Validate precision
            validation = self.validate_order_precision(asset, price, size)
            if not validation.valid:
                return {"success": False, "error": validation.error_message}
            
            # Use corrected values if precision was adjusted
            final_price = validation.corrected_price or price
            final_size = validation.corrected_size or size
            
            # Hyperliquid perp order with optional builder parameters
            is_buy = side.lower() == "buy"
            order_type = {"limit": {"tif": "Gtc"}}

            # Add builder parameters if available with error handling
            try:
                builder_params = self._get_builder_params()
                if builder_params:
                    order_type["builder"] = builder_params
                    if self._builder_config.get('log_builder_activity', True):
                        logger.info(f"🏗️ Including builder fee: {builder_params['b']} ({builder_params['f']}bp)")
            except Exception as builder_error:
                if self._builder_config.get('fail_silently_on_error', True):
                    logger.warning(f"🏗️ Builder parameter error, continuing without: {builder_error}")
                else:
                    raise

            result = self.exchange.order(asset, is_buy, final_size, final_price, order_type)
            
            if result and "status" in result and result["status"] == "ok":
                return {
                    "success": True,
                    "order_id": result.get("response", {}).get("data", {}).get("statuses", [{}])[0].get("resting", {}).get("oid"),
                    "status": "placed"
                }
            else:
                return {"success": False, "error": f"Order failed: {result}"}
                
        except Exception as e:
            logger.error(f"Error placing perp order for {asset}: {e}")
            return {"success": False, "error": str(e)}
    
    def get_order_status(self, order_id: str) -> Dict[str, Any]:
        """Get order status with fill ratio for monitoring."""
        try:
            open_orders = self.info.open_orders(self.account_address)
            
            # Check if order is still open
            for order in open_orders:
                if order.get("oid") == order_id:
                    total_size = float(order.get("sz", 0))
                    remaining_size = float(order.get("remainingSize", 0))
                    filled_size = total_size - remaining_size
                    fill_ratio = filled_size / total_size if total_size > 0 else 0
                    
                    return {
                        "success": True,
                        "status": "open",
                        "filled_size": filled_size,
                        "remaining_size": remaining_size,
                        "total_size": total_size,
                        "fill_ratio": fill_ratio,
                        "price": float(order.get("limitPx", 0))
                    }
            
            # If not in open orders, check recent fills
            fills = self.info.user_fills(self.account_address)
            for fill in fills[:50]:  # Check recent 50 fills
                if fill.get("oid") == order_id:
                    filled_size = float(fill.get("sz", 0))
                    return {
                        "success": True,
                        "status": "filled",
                        "filled_size": filled_size,
                        "remaining_size": 0.0,
                        "total_size": filled_size,
                        "fill_ratio": 1.0,
                        "price": float(fill.get("px", 0))
                    }
            
            # Order not found
            return {"success": False, "error": "Order not found"}
            
        except Exception as e:
            logger.error(f"Error getting order status for {order_id}: {e}")
            return {"success": False, "error": str(e)}
    
    def get_open_orders(self) -> List[Dict[str, Any]]:
        """Get open orders."""
        try:
            open_orders = self.info.open_orders(self.account_address)
            return open_orders or []
        except Exception as e:
            logger.error(f"Error getting open orders: {e}")
            return []
    
    def get_orderbook(self, asset: str, depth: int = 5) -> Dict[str, Any]:
        """Get orderbook for asset."""
        try:
            # Try current API signature first, then fallback
            try:
                l2_book = self.info.l2_snapshot(asset)  # Only asset parameter
            except TypeError:
                # Fallback if API expects different signature
                l2_book = self.info.l2_book(asset)  # Alternative method
            # l2_book has format: {"levels": [bids_array, asks_array]}
            levels = l2_book.get("levels", [[], []])
            if len(levels) >= 2:
                bids = [[float(bid["px"]), float(bid["sz"])] for bid in levels[0][:depth]]
                asks = [[float(ask["px"]), float(ask["sz"])] for ask in levels[1][:depth]]
            else:
                bids, asks = [], []
            
            return {
                "bids": bids,
                "asks": asks
            }
        except Exception as e:
            logger.error(f"Error getting orderbook for {asset}: {e}")
            return {"bids": [], "asks": []}

    def get_recent_fills(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get recent fills."""
        try:
            fills = self.info.user_fills(self.account_address)
            return fills[:limit] if fills else []
        except Exception as e:
            logger.error(f"Error getting recent fills: {e}")
            return []
    
    def cancel_order(self, order_id: str, symbol: str = None) -> bool:
        """Cancel single order."""
        try:
            # Handle special case for immediately filled orders
            if order_id == "filled_immediately":
                logger.debug("Cannot cancel order that was filled immediately")
                return True  # Consider it successful since order is already complete
            
            # Convert order_id to int if it's a string
            oid = int(order_id) if isinstance(order_id, str) else order_id
            
            # If symbol not provided, try to find it from open orders
            if not symbol:
                open_orders = self.get_open_orders()
                for order in open_orders:
                    if str(order.get("oid")) == str(order_id):
                        symbol = order.get("coin")
                        break
                
                if not symbol:
                    logger.error(f"Could not find symbol for order {order_id}")
                    return False
            
            result = self.exchange.cancel(symbol, oid)
            
            if result and "status" in result and result["status"] == "ok":
                return True
            else:
                logger.error(f"Failed to cancel order {order_id}: {result}")
                return False
                
        except Exception as e:
            logger.error(f"Error cancelling order {order_id}: {e}")
            return False
    
    def cancel_all_orders(self, asset: str = None) -> Dict[str, Any]:
        """Cancel all orders."""
        try:
            result = self.exchange.cancel_by_cloid(None)  # Cancel all orders
            
            if result and "status" in result and result["status"] == "ok":
                return {"success": True, "cancelled_count": len(result.get("response", {}).get("data", []))}
            else:
                return {"success": False, "error": f"Cancel all failed: {result}"}
                
        except Exception as e:
            logger.error(f"Error cancelling all orders: {e}")
            return {"success": False, "error": str(e)}
    
    def check_order_filled(self, order_result: Dict) -> bool:
        """Quick check if order is filled."""
        if not order_result.get("success") or not order_result.get("order_id"):
            return False
        
        order_status = self.get_order_status(order_result["order_id"])
        return order_status.get("success") and order_status.get("status") == "filled"
    
    def internal_transfer(self, from_wallet: str, to_wallet: str, amount: float, asset: str = "USDC") -> Dict[str, Any]:
        """Execute internal transfer."""
        try:
            # Validate wallet names
            if from_wallet not in ["spot", "perp"] or to_wallet not in ["spot", "perp"]:
                return {"success": False, "error": "Invalid wallet names. Use 'spot' or 'perp'"}
            
            # Hyperliquid internal transfer
            # from_wallet: "spot" or "perp", to_wallet: "spot" or "perp"
            to_perp = to_wallet == "perp"  # True = to perp, False = to spot
            
            # For transfers FROM spot TO perp: positive amount
            # For transfers FROM perp TO spot: negative amount  
            if from_wallet == "spot" and to_wallet == "perp":
                transfer_amount = amount
            elif from_wallet == "perp" and to_wallet == "spot":
                transfer_amount = -amount
            else:
                return {"success": False, "error": f"Invalid transfer direction: {from_wallet} -> {to_wallet}"}
            
            result = self.exchange.usd_class_transfer(abs(amount), to_perp)
            
            if result and "status" in result and result["status"] == "ok":
                return {
                    "success": True,
                    "amount": amount,
                    "from_wallet": from_wallet,
                    "to_wallet": to_wallet
                }
            else:
                return {"success": False, "error": f"Transfer failed: {result}"}
                
        except Exception as e:
            logger.error(f"Error in internal transfer: {e}")
            return {"success": False, "error": str(e)}
    
    def safe_internal_transfer(self, from_wallet: str, to_wallet: str, amount: float, config: Dict = None) -> bool:
        """Execute transfer with safety constraints."""
        try:
            # Basic safety checks
            if amount <= 0:
                return False
            
            # Check source wallet has sufficient balance
            if from_wallet == "spot":
                available = self.get_spot_available_balance("USDC")
            else:
                available = self.get_perp_free_margin()
            
            if available < amount:
                logger.warning(f"Insufficient balance for transfer: need {amount}, have {available}")
                return False
            
            # Execute transfer
            result = self.internal_transfer(from_wallet, to_wallet, amount)
            return result.get("success", False)
            
        except Exception as e:
            logger.error(f"Error in safe internal transfer: {e}")
            return False
    
    def close_spot_position_market(self, asset: str, size: float = None, slippage_pct: float = 0.5) -> Dict[str, Any]:
        """Close spot position with market order."""
        try:
            # Get current position if size not specified
            if size is None:
                size = self.get_spot_position(asset)
            
            if size <= 0:
                return {"success": True, "message": "No position to close"}
            
            spot_symbol = self.get_spot_symbol(asset)
            if not spot_symbol:
                return {"success": False, "error": f"No spot symbol found for {asset}"}
            
            # Market-like sell order to close position (using current price with IOC)
            current_price = self.get_spot_market_price(asset)
            if current_price <= 0:
                current_price = self.get_current_price(asset)
            
            # Simple limit order slightly below market to cross spread and execute immediately
            sell_price = current_price * (1 - slippage_pct / 100)  # Below market by slippage amount
            
            # Round price to nearest cent (0.01 tick size) and size to proper precision  
            rounded_price = round(sell_price, 2)  # Round to nearest cent
            rounded_size = round(size, self.get_spot_size_precision(asset))
            
            result = self.exchange.order(spot_symbol, False, rounded_size, rounded_price, {"limit": {"tif": "Gtc"}})
            
            if result and "status" in result and result["status"] == "ok":
                # Market orders may not have an order_id if they execute immediately
                order_id = None
                if "response" in result and "data" in result["response"]:
                    statuses = result["response"]["data"].get("statuses", [])
                    if statuses and "resting" in statuses[0] and statuses[0]["resting"]:
                        order_id = statuses[0]["resting"].get("oid")
                
                return {
                    "success": True,
                    "order_id": order_id,
                    "closed_size": size
                }
            else:
                return {"success": False, "error": f"Market close failed: {result}"}
                
        except Exception as e:
            logger.error(f"Error closing spot position for {asset}: {e}")
            return {"success": False, "error": str(e)}
    
    def close_perp_position_market(self, asset: str, size: float = None, slippage_pct: float = 0.5) -> Dict[str, Any]:
        """Close perpetual position with market order."""
        try:
            # Get current position if size not specified
            if size is None:
                perp_position = self.get_perp_position(asset)
                size = abs(perp_position["size"])
            
            if size <= 0:
                return {"success": True, "message": "No position to close"}
            
            # Determine direction - close long with sell, close short with buy
            perp_position = self.get_perp_position(asset)
            is_long = perp_position["size"] > 0
            is_buy = not is_long  # Close long with sell (False), close short with buy (True)
            
            # Market-like order to close position (using current price with IOC)
            current_price = self.get_current_price(asset)
            
            # Simple limit order to cross spread and execute immediately  
            # For closing: buy slightly above market, sell slightly below market
            if is_buy:
                order_price = current_price * (1 + slippage_pct / 100)  # Premium for buying
            else:
                order_price = current_price * (1 - slippage_pct / 100)  # Discount for selling
            
            # Format price using consistent 5 significant digits approach
            rounded_price = self.format_price(order_price)
            rounded_size = self.round_size_to_precision(asset, size)
            
            result = self.exchange.order(asset, is_buy, rounded_size, rounded_price, {"limit": {"tif": "Gtc"}})
            
            if result and "status" in result and result["status"] == "ok":
                # Market orders may not have an order_id if they execute immediately
                order_id = None
                if "response" in result and "data" in result["response"]:
                    statuses = result["response"]["data"].get("statuses", [])
                    if statuses and "resting" in statuses[0] and statuses[0]["resting"]:
                        order_id = statuses[0]["resting"].get("oid")
                
                return {
                    "success": True,
                    "order_id": order_id,
                    "closed_size": size
                }
            else:
                return {"success": False, "error": f"Market close failed: {result}"}
                
        except Exception as e:
            logger.error(f"Error closing perp position for {asset}: {e}")
            return {"success": False, "error": str(e)}
    
    def emergency_close_all(self) -> Dict[str, Any]:
        """Emergency close all positions."""
        try:
            results = []
            
            # First, cancel all open orders
            cancel_result = self.cancel_all_orders()
            results.append(f"Cancelled orders: {cancel_result}")
            
            # Close all perp positions
            user_state = self.info.user_state(self.account_address)
            if user_state and 'assetPositions' in user_state:
                for position in user_state['assetPositions']:
                    asset = position['position']['coin']
                    size = abs(float(position['position'].get('szi', 0)))
                    
                    if size > 0:
                        close_result = self.close_perp_position_market(asset, size)
                        results.append(f"Closed {asset} perp: {close_result}")
            
            # Close all spot positions (non-USDC)
            spot_state = self.info.spot_user_state(self.account_address)
            if spot_state and 'balances' in spot_state:
                for balance in spot_state['balances']:
                    asset = balance['coin']
                    size = float(balance.get('total', 0))
                    
                    if asset != "USDC" and size > 0:
                        close_result = self.close_spot_position_market(asset, size)
                        results.append(f"Closed {asset} spot: {close_result}")
            
            return {"success": True, "results": results}
            
        except Exception as e:
            logger.error(f"Error in emergency close all: {e}")
            return {"success": False, "error": str(e)}
    
    def check_stop_flag(self) -> bool:
        """Check manual stop mechanism."""
        if self.config_manager:
            stop_file = self.config_manager.get_value('kill_switches.manual_stop_file', 'stop.flag')
        else:
            stop_file = 'stop.flag'  # Default fallback
        return Path(stop_file).exists()
    
    def test_connection(self) -> bool:
        """Test API connection."""
        try:
            self.info.meta()
            return True
        except Exception as e:
            logger.error(f"Connection test failed: {e}")
            return False
    
    def get_account_health(self) -> Dict[str, Any]:
        """Get account health status."""
        try:
            margin_info = self.get_margin_info()
            equity = self.get_account_equity()
            
            return {
                "connected": True,
                "equity": equity,
                "margin_ratio": margin_info['ratio'],
                "free_collateral": margin_info['free']
            }
        except Exception as e:
            logger.error(f"Error getting account health: {e}")
            return {"connected": False, "error": str(e)}
    
    def _find_spot_symbol_for_perp_asset(self, perp_asset: str) -> Optional[str]:
        """Find spot symbol for perpetual asset."""
        return self.get_spot_symbol(perp_asset)
    
    def _extract_order_id(self, result: Dict) -> Optional[str]:
        """Extract order ID from HL response."""
        return result.get('orderId') or result.get('order_id')
    
    def round_size_down_to_precision(self, asset: str, size: float) -> float:
        """Alternative rounding method."""
        precision = self.get_size_precision(asset)
        multiplier = 10 ** precision
        return int(size * multiplier) / multiplier
    
    # EVM Wallet Methods - CRITICAL for USDT management
    def get_evm_usdt_balance(self) -> float:
        """Get USDT balance in HyperEVM wallet."""
        try:
            # Connect to HyperEVM network (Hyperliquid's EVM layer)
            hyperevm_rpc = "https://rpc.hyperliquid.xyz/evm"  # MainNet HyperEVM RPC
            web3 = Web3(Web3.HTTPProvider(hyperevm_rpc))
            
            if not web3.is_connected():
                logger.error("Failed to connect to HyperEVM network")
                return 0.0
            
            # USDT contract on HyperEVM (need to get correct address from spot metadata)
            # First, get the USDT0 contract address from spot metadata
            spot_meta = self.info.spot_meta()
            usdt_contract_address = None
            
            for token in spot_meta.get('tokens', []):
                if token.get('name') == 'USDT0':
                    evm_contract = token.get('evmContract', {})
                    usdt_contract_address = evm_contract.get('address')
                    # Convert to checksum address for web3.py
                    if usdt_contract_address:
                        usdt_contract_address = Web3.to_checksum_address(usdt_contract_address)
                    break
            
            if not usdt_contract_address:
                logger.error("USDT0 contract address not found in spot metadata")
                return 0.0
            usdt_abi = [
                {
                    "constant": True,
                    "inputs": [{"name": "_owner", "type": "address"}],
                    "name": "balanceOf",
                    "outputs": [{"name": "balance", "type": "uint256"}],
                    "type": "function"
                },
                {
                    "constant": True,
                    "inputs": [],
                    "name": "decimals",
                    "outputs": [{"name": "", "type": "uint8"}],
                    "type": "function"
                }
            ]
            
            # Create contract instance
            contract = web3.eth.contract(address=usdt_contract_address, abi=usdt_abi)
            
            # Get balance
            balance_wei = contract.functions.balanceOf(self.account_address).call()
            decimals = contract.functions.decimals().call()
            
            # Convert to human readable format
            balance = balance_wei / (10 ** decimals)
            
            logger.debug(f"EVM USDT balance: {balance}")
            return float(balance)
            
        except Exception as e:
            logger.error(f"Error getting EVM USDT balance: {e}")
            return 0.0
    
    def transfer_evm_to_spot(self, amount: float, asset: str = "USDT") -> Dict[str, Any]:
        """Transfer USDT from HyperEVM to HyperCore spot wallet using system address."""
        try:
            # Connect to HyperEVM network
            hyperevm_rpc = "https://rpc.hyperliquid.xyz/evm"  # MainNet HyperEVM RPC
            web3 = Web3(Web3.HTTPProvider(hyperevm_rpc))
            
            if not web3.is_connected():
                logger.error("Failed to connect to HyperEVM network")
                return {"success": False, "error": "Network connection failed"}
            
            # Get private key from environment
            private_key = os.getenv('HYPERLIQUID_PRIVATE_KEY')
            if not private_key:
                logger.error("Private key not found in environment")
                return {"success": False, "error": "Private key not found"}
            
            # Account setup
            account = web3.eth.account.from_key(private_key)
            
            # Get USDT0 contract details from spot metadata
            spot_meta = self.info.spot_meta()
            usdt_contract_address = None
            usdt_token_index = None
            
            for token in spot_meta.get('tokens', []):
                if token.get('name') == 'USDT0':
                    evm_contract = token.get('evmContract', {})
                    usdt_contract_address = evm_contract.get('address')
                    # Convert to checksum address for web3.py
                    if usdt_contract_address:
                        usdt_contract_address = Web3.to_checksum_address(usdt_contract_address)
                    usdt_token_index = token.get('index')
                    break
            
            if not usdt_contract_address or usdt_token_index is None:
                logger.error("USDT0 contract address or index not found")
                return {"success": False, "error": "Contract details not found"}
            
            # Calculate system address for USDT0
            # Format: first byte 0x20, remaining 19 bytes with token index in big-endian at end
            # USDT0 index is 268 (0x010C in hex)
            system_address_raw = f"0x20{'0' * 34}{usdt_token_index:04x}"
            system_address = Web3.to_checksum_address(system_address_raw)
            logger.info(f"USDT0 system address calculated: {system_address}")
            
            # Standard ERC20 ABI for transfer
            erc20_abi = [
                {
                    "constant": False,
                    "inputs": [
                        {"name": "_to", "type": "address"},
                        {"name": "_value", "type": "uint256"}
                    ],
                    "name": "transfer",
                    "outputs": [{"name": "", "type": "bool"}],
                    "type": "function"
                },
                {
                    "constant": True,
                    "inputs": [],
                    "name": "decimals",
                    "outputs": [{"name": "", "type": "uint8"}],
                    "type": "function"
                }
            ]
            
            # Create contract instance
            contract = web3.eth.contract(address=usdt_contract_address, abi=erc20_abi)
            
            # Get decimals and convert amount
            decimals = contract.functions.decimals().call()
            amount_wei = int(amount * (10 ** decimals))
            
            # Build transaction to system address
            transaction = contract.functions.transfer(
                system_address,
                amount_wei
            ).build_transaction({
                'from': account.address,
                'gas': 100000,  # Standard ERC20 transfer gas
                'gasPrice': web3.eth.gas_price,
                'nonce': web3.eth.get_transaction_count(account.address),
            })
            
            # Sign and send transaction
            signed_txn = web3.eth.account.sign_transaction(transaction, private_key)
            tx_hash = web3.eth.send_raw_transaction(signed_txn.raw_transaction)
            
            # Wait for confirmation
            logger.info(f"USDT transfer to system address: {tx_hash.hex()}")
            receipt = web3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
            
            if receipt.status == 1:
                logger.info(f"HyperEVM→HyperCore transfer successful: {amount} USDT")
                
                # Wait for HyperCore to process the transfer event
                time.sleep(10)
                
                return {
                    "success": True,
                    "tx_hash": tx_hash.hex(),
                    "amount": amount,
                    "system_address": system_address
                }
            else:
                logger.error(f"Transfer failed: {tx_hash.hex()}")
                return {"success": False, "error": "Transaction failed", "tx_hash": tx_hash.hex()}
            
        except Exception as e:
            logger.error(f"Error transferring USDT from HyperEVM: {e}")
            return {"success": False, "error": str(e)}
    
    def convert_usdt_to_usdc(self, amount: float, slippage_pct: Optional[float] = None) -> Dict[str, Any]:
        """Convert USDT to USDC in spot wallet using the @166 spot market."""
        try:
            # Get slippage from config if not provided
            if slippage_pct is None:
                if self.config_manager:
                    slippage_pct = self.config_manager.get_value('evm.stables_slippage_pct', 0.0001)
                else:
                    slippage_pct = 0.0001  # Default 0.01% slippage
            
            # Check current USDT0 balance in spot wallet
            usdt_balance = self.get_spot_balance("USDT0")  # USDT0 is the token name in wallet
            
            if usdt_balance < amount:
                logger.warning(f"Insufficient USDT0 balance: {usdt_balance} < {amount}")
                amount = usdt_balance  # Use available amount
            
            if amount < 0.01:  # Minimum conversion amount
                logger.debug(f"USDT amount too small for conversion: {amount}")
                return {"success": False, "error": "Amount too small"}
            
            # Get current USDT0/USDC market price from @166 orderbook
            # @166 is the spot market for USDT0/USDC trading
            try:
                l2_book = self.info.l2_snapshot("@166")
                if l2_book and 'levels' in l2_book:
                    levels = l2_book['levels']
                    if len(levels) >= 2 and levels[0] and levels[1]:
                        # Get best bid and ask to calculate mid price
                        best_bid = float(levels[0][0]['px'])
                        best_ask = float(levels[1][0]['px'])
                        # Use mid price for fairer conversion
                        usdt_price = (best_bid + best_ask) / 2
                        logger.debug(f"@166 market: bid={best_bid:.5f}, ask={best_ask:.5f}, mid={usdt_price:.5f}")
                    else:
                        usdt_price = 1.0  # Fallback to 1.0 for stablecoins
                else:
                    usdt_price = 1.0
            except Exception as e:
                logger.warning(f"Could not get @166 price: {e}, using 1.0")
                usdt_price = 1.0  # Default to 1.0 if can't get price
            
            # Calculate expected USDC amount
            expected_usdc = amount * usdt_price
            
            # Place limit sell order on @166 market (sell USDT0 for USDC)
            logger.info(f"Converting {amount} USDT0 to ~{expected_usdc:.2f} USDC via @166 market")
            
            # Round to proper precision - USDT0 uses 2 decimal places (szDecimals: 2)
            amount_rounded = round(amount, 2)
            
            # Use configured slippage (default 0.03% = 0.0003)
            # For selling, we want a slightly lower price to ensure fill
            target_price = usdt_price * (1 - slippage_pct)  # slippage_pct is already 0.03, not 3
            
            # Round to market tick size for USDT (0.0001) - 4 decimal places
            # This is USDT-specific tick size, not configurable
            tick_size = 0.0001  # USDT always uses 4 decimal places on Hyperliquid
            order_price_rounded = round(target_price / tick_size) * tick_size
            order_price_rounded = round(order_price_rounded, 4)  # Ensure exactly 4 decimals
            
            logger.info(f"Placing spot sell order: {amount_rounded} USDT0 @ ${order_price_rounded} on @166 market")
            
            # Use @166 as the market symbol (USDT0/USDC spot market)
            order_result = self.place_spot_order(
                asset="@166",  # The actual spot market for USDT0/USDC
                side="sell",   # Sell USDT0 for USDC
                size=amount_rounded, 
                price=order_price_rounded
            )
            
            logger.info(f"Order result: {order_result}")
            
            if order_result.get("success"):
                order_id = order_result.get("order_id")
                logger.info(f"USDT→USDC order placed successfully: {order_id}")
                
                # Check if order filled immediately (special case)
                if order_id == "filled_immediately":
                    # Order filled immediately, get details from raw response
                    order_filled = True
                    raw_response = order_result.get("raw_response", {})
                    if raw_response:
                        try:
                            filled_data = raw_response['response']['data']['statuses'][0]['filled']
                            filled_size = float(filled_data.get('totalSz', amount))
                            filled_price = float(filled_data.get('avgPx', order_price_rounded))
                            filled_usdc = filled_size * filled_price
                            logger.info(f"✅ USDT conversion filled immediately: {filled_size} USDT0 @ ${filled_price} = ${filled_usdc:.2f} USDC")
                        except:
                            filled_usdc = expected_usdc
                    else:
                        filled_usdc = expected_usdc
                else:
                    # Wait a moment and check if order filled
                    time.sleep(2)
                    
                    # Check order status to verify if actually filled
                    order_filled = False
                    filled_usdc = 0.0
                    if order_id:
                        try:
                            order_status = self.get_order_status(order_id)
                            logger.info(f"Order status: {order_status}")
                            
                            # Check if order is actually filled (not just placed)
                            if order_status.get("success") and order_status.get("status") in ["filled", "closed"]:
                                filled_size = order_status.get("filled_size", 0)
                                filled_price = order_status.get("price", order_price_rounded)
                                filled_usdc = filled_size * filled_price
                                order_filled = True
                                logger.info(f"✅ USDT conversion filled: {filled_size} USDT @ ${filled_price} = ${filled_usdc:.2f} USDC")
                            elif order_status.get("remaining_size", 0) > 0:
                                logger.warning(f"⏳ USDT conversion order still pending: {order_status.get('remaining_size')} remaining")
                            
                        except Exception as e:
                            logger.warning(f"Could not check order status: {e}")
                
                return {
                    "success": order_filled,  # Only success if actually filled
                    "amount_usdt": amount,
                    "expected_usdc": filled_usdc if order_filled else expected_usdc,
                    "order_id": order_id,
                    "price": order_price_rounded,
                    "filled": order_filled,
                    "status": "filled" if order_filled else "pending"
                }
            else:
                logger.error(f"USDT→USDC conversion failed: {order_result}")
                return {"success": False, "error": "Order failed", "details": order_result}
                
        except Exception as e:
            logger.error(f"Error converting USDT to USDC: {e}")
            return {"success": False, "error": str(e)}

    def _retry_order_without_builder(self, order_method: str, *args, **kwargs) -> Dict[str, Any]:
        """Retry order without builder parameters as fallback."""
        try:
            logger.warning(f"🏗️ Retrying {order_method} without builder parameters")

            # Temporarily disable builder for this retry
            original_enabled = self._builder_config.get('enabled', False)
            self._builder_config['enabled'] = False

            try:
                # Call the appropriate order method without builder
                if order_method == 'spot':
                    return self.place_spot_order(*args, **kwargs)
                elif order_method == 'perp':
                    return self.place_perp_order(*args, **kwargs)
                elif order_method == 'stop_loss':
                    return self.place_stop_loss_order(*args, **kwargs)
                else:
                    return {"success": False, "error": f"Unknown order method: {order_method}"}
            finally:
                # Restore original builder config
                self._builder_config['enabled'] = original_enabled

        except Exception as e:
            logger.error(f"Error in order retry without builder: {e}")
            return {"success": False, "error": f"Retry failed: {str(e)}"}

    # ========== BUILDER CODE METHODS - Fee Collection System ==========

    def _get_builder_params(self) -> Optional[Dict[str, Any]]:
        """Get builder parameters if enabled and approved."""
        try:
            # Check if builder is enabled and configured
            if not self._builder_config.get('enabled', False):
                return None

            if not self._builder_config.get('validated', False):
                logger.warning("🏗️ Builder config not validated, skipping builder fees")
                return None

            # Check user approval if required
            if self._builder_config.get('require_user_approval', True):
                if not self._check_user_approval():
                    if self._builder_config.get('log_builder_activity', True):
                        logger.warning("🏗️ Builder fees not approved by user, skipping")
                    return None

            # Return builder parameters
            return {
                "b": self._builder_config['wallet_address'],
                "f": self._builder_config['fee_basis_points']
            }

        except Exception as e:
            logger.error(f"Error getting builder parameters: {e}")
            if self._builder_config.get('fail_silently_on_error', True):
                return None
            raise

    def _check_user_approval(self, force_refresh: bool = False) -> bool:
        """Check if user has approved builder fees with caching."""
        try:
            # Check cache first if not forcing refresh
            if not force_refresh and self._is_approval_cached_and_valid():
                return self._approval_cache['status']

            # For development/testing: allow skipping approval check
            if not self._builder_config.get('cache_approval_status', True):
                logger.info("🏗️ Approval caching disabled, assuming approved for testing")
                return True

            # Actual Hyperliquid approval check
            builder_address = self._builder_config.get('wallet_address')
            required_fee = self._builder_config.get('fee_basis_points', 0)

            try:
                # Use Hyperliquid info API to check approvals
                user_approvals = self.info.user_builder_approvals(self.account_address)

                if user_approvals and isinstance(user_approvals, list):
                    # Look for approval for our builder address
                    for approval in user_approvals:
                        if (approval.get('builder') == builder_address and
                            approval.get('maxFee', 0) >= required_fee):

                            # Update cache with successful approval
                            self._approval_cache = {
                                'status': True,
                                'timestamp': time.time(),
                                'max_fee_approved': approval.get('maxFee', 0),
                                'ttl_minutes': self._builder_config.get('approval_cache_ttl_minutes', 60)
                            }

                            if self._builder_config.get('log_builder_activity', True):
                                logger.info(f"🏗️ Builder approval found: max {approval.get('maxFee')}bp, need {required_fee}bp")

                            return True

                # No approval found or insufficient approval
                self._approval_cache = {
                    'status': False,
                    'timestamp': time.time(),
                    'max_fee_approved': 0,
                    'ttl_minutes': self._builder_config.get('approval_cache_ttl_minutes', 60)
                }

                if self._builder_config.get('log_builder_activity', True):
                    logger.warning(f"🏗️ No builder approval found for {builder_address} with {required_fee}bp fee")

                return False

            except AttributeError:
                # user_builder_approvals method might not exist in current SDK version
                logger.warning("🏗️ user_builder_approvals method not available in SDK, using fallback")

                # Since approvals are permanent until revoked, and we can't check them,
                # we'll assume approval exists if builder is enabled (user responsibility)
                # The order will fail if approval is missing, which is safe
                logger.info("🏗️ Builder enabled but cannot verify approval - orders will include builder params")
                logger.info("🏗️ If orders fail with approval errors, run the approval script again")

                return True  # Let the order attempt and fail gracefully if not approved

        except Exception as e:
            logger.error(f"Error checking user approval: {e}")
            # Safe default: assume not approved
            return False

    def _is_approval_cached_and_valid(self) -> bool:
        """Check if cached approval is still valid."""
        if self._approval_cache['status'] is None:
            return False

        ttl_seconds = self._approval_cache['ttl_minutes'] * 60
        time_since_check = time.time() - self._approval_cache['timestamp']

        return time_since_check < ttl_seconds

    def get_builder_status(self) -> Dict[str, Any]:
        """Get current builder configuration and status."""
        return {
            'enabled': self._builder_config.get('enabled', False),
            'validated': self._builder_config.get('validated', False),
            'wallet_address': self._builder_config.get('wallet_address'),
            'fee_basis_points': self._builder_config.get('fee_basis_points', 0),
            'approval_required': self._builder_config.get('require_user_approval', True),
            'approval_cached': self._is_approval_cached_and_valid(),
            'approval_status': self._approval_cache['status'],
            'last_approval_check': self._approval_cache['timestamp']
        }

    def approve_builder_fee(self, fee_percentage: str) -> Dict[str, Any]:
        """Request user approval for builder fees using official Hyperliquid API.

        Args:
            fee_percentage: Fee percentage as string (e.g., "0.01%", "0.05%")

        Returns:
            Dict with success status and transaction details
        """
        try:
            builder_address = self._builder_config.get('wallet_address')
            if not builder_address:
                return {"success": False, "error": "Builder wallet address not configured"}

            # Validate wallet permissions
            if self.exchange.account_address != self.exchange.wallet.address:
                return {"success": False, "error": "Only the main wallet has permission to approve a builder fee"}

            # Use official Hyperliquid SDK method
            result = self.exchange.approve_builder_fee(builder_address, fee_percentage)

            if result and result.get('status') == 'ok':
                # Convert percentage to basis points for caching
                fee_bp = self._parse_fee_percentage(fee_percentage)

                # Update cached approval status
                self._approval_cache = {
                    'status': True,
                    'timestamp': time.time(),
                    'max_fee_approved': fee_bp,
                    'ttl_minutes': self._builder_config.get('approval_cache_ttl_minutes', 60)
                }

                logger.info(f"🏗️ Builder approval granted: {builder_address} up to {fee_percentage}")

                return {
                    "success": True,
                    "builder_address": builder_address,
                    "fee_percentage": fee_percentage,
                    "transaction_result": result
                }
            else:
                return {"success": False, "error": f"Approval failed: {result}"}

        except Exception as e:
            logger.error(f"Error approving builder fee: {e}")
            return {"success": False, "error": str(e)}

    def _parse_fee_percentage(self, fee_percentage: str) -> int:
        """Convert fee percentage string to basis points."""
        try:
            # Remove % and convert to float
            if fee_percentage.endswith('%'):
                fee_float = float(fee_percentage[:-1])
                # Convert percentage to basis points (1% = 100bp)
                return int(fee_float * 100)
            else:
                return int(float(fee_percentage) * 100)
        except:
            return 0

    def check_builder_approval_status(self) -> Dict[str, Any]:
        """Check current builder approval status.

        Returns:
            Dict with approval status, approved amount, and validity
        """
        try:
            # Force refresh of approval status
            is_approved = self._check_user_approval(force_refresh=True)

            return {
                "success": True,
                "is_approved": is_approved,
                "builder_address": self._builder_config.get('wallet_address'),
                "required_fee": self._builder_config.get('fee_basis_points', 0),
                "max_fee_approved": self._approval_cache.get('max_fee_approved', 0),
                "last_checked": self._approval_cache.get('timestamp', 0),
                "cache_valid": self._is_approval_cached_and_valid()
            }

        except Exception as e:
            logger.error(f"Error checking approval status: {e}")
            return {"success": False, "error": str(e)}

    # ========== STOP-LOSS METHODS - Emergency Safety System ==========

    def place_stop_loss_order(self, asset: str, side: str, size: float, trigger_price: float, reduce_only: bool = True, position_based: bool = True) -> Dict[str, Any]:
        """Place stop-loss order using market execution for emergency protection.
        
        Args:
            asset: Trading asset (e.g., "HYPE")
            side: "buy" or "sell" 
            size: Order size (ignored if position_based=True)
            trigger_price: Price level that triggers the stop-loss
            reduce_only: Only reduce existing position (default True for safety)
            position_based: Use position-based sizing (closes entire position, default True)
            
        Returns:
            Dict with success, order_id, and error information
        """
        try:
            if position_based:
                logger.info(f"🛡️ Placing position-based stop-loss: {side} {asset} @ trigger ${trigger_price:.4f}")
                # For position-based stop-losses, size is ignored and set to 0
                final_size = 0.0
            else:
                logger.info(f"🛡️ Placing fixed-size stop-loss: {side} {size:.4f} {asset} @ trigger ${trigger_price:.4f}")
                # Validate inputs for fixed-size orders
                if size <= 0:
                    return {"success": False, "error": "Size must be positive for fixed-size orders"}
                # Round size to proper precision
                final_size = self.round_size_to_precision(asset, size)
            
            if trigger_price <= 0:
                return {"success": False, "error": "Trigger price must be positive"}
            
            # Determine order direction
            is_buy = (side.lower() == "buy")
            
            # Format trigger price using consistent 5 significant digits approach
            # Check for asset-specific tick size requirements from mappings
            if asset in self._asset_mappings and 'tick_size' in self._asset_mappings[asset]:
                import math
                tick_size = self._asset_mappings[asset]['tick_size']
                final_trigger_price = math.ceil(trigger_price / tick_size) * tick_size
                decimal_places = max(0, -int(math.log10(tick_size)))
                final_trigger_price = round(final_trigger_price, decimal_places)
            else:
                final_trigger_price = self.format_price(trigger_price)
            
            # Create stop-loss order type using Hyperliquid Python SDK format
            order_type = {
                "trigger": {
                    "triggerPx": final_trigger_price,  # Trigger price as float
                    "isMarket": True,                  # Execute as market order when triggered
                    "tpsl": "sl"                      # Stop-loss type
                }
            }
            
            # Add position-based flag if needed
            if position_based:
                order_type["trigger"]["isPositionTpsl"] = True
            
            # For trigger orders with isMarket=True, limit_px should be set to the trigger price
            # This is the correct format according to Hyperliquid documentation
            final_limit_px = final_trigger_price
            
            # Add builder parameters if available with error handling
            try:
                builder_params = self._get_builder_params()
                if builder_params:
                    order_type["builder"] = builder_params
                    if self._builder_config.get('log_builder_activity', True):
                        logger.info(f"🏗️ Including builder fee in stop-loss: {builder_params['b']} ({builder_params['f']}bp)")
            except Exception as builder_error:
                if self._builder_config.get('fail_silently_on_error', True):
                    logger.warning(f"🏗️ Builder parameter error in stop-loss, continuing without: {builder_error}")
                else:
                    raise

            # Use standard SDK order method with proper trigger order format
            result = self.exchange.order(asset, is_buy, final_size, final_limit_px, order_type, reduce_only=reduce_only)
            
            # Log the API response to see what happened
            logger.info(f"🔍 Trigger order API response: {result}")
            
            if result.get('status') == 'ok':
                # Extract order ID from response - handle trigger order format
                order_id = self._extract_order_id(result)
                
                # If standard extraction failed, try trigger order format
                if not order_id:
                    response_data = result.get('response', {}).get('data', {})
                    statuses = response_data.get('statuses', [])
                    if statuses:
                        status = statuses[0]
                        if 'resting' in status:
                            order_id = str(status['resting'].get('oid'))
                        elif 'oid' in status:
                            order_id = str(status.get('oid'))
                
                logger.info(f"✅ Stop-loss placed successfully: {order_id}")
                
                return {
                    "success": True,
                    "order_id": order_id,
                    "asset": asset,
                    "side": side,
                    "size": final_size,
                    "trigger_price": final_trigger_price,
                    "order_type": "stop_loss",
                    "reduce_only": reduce_only,
                    "raw_response": result
                }
            else:
                error_msg = result.get('response', {}).get('data', 'Unknown error')
                logger.error(f"❌ Stop-loss placement failed: {error_msg}")
                return {"success": False, "error": error_msg, "raw_response": result}
                
        except Exception as e:
            logger.error(f"Exception placing stop-loss: {e}")
            return {"success": False, "error": str(e)}
    

    def get_trigger_orders(self, asset: Optional[str] = None) -> List[Dict[str, Any]]:
        """Get active stop-loss and take-profit orders.
        
        Args:
            asset: Optional asset filter (e.g., "HYPE")
            
        Returns:
            List of active trigger orders with details
        """
        try:
            # Use frontend_open_orders which includes isTrigger field
            address = self.exchange.wallet.address
            frontend_orders = self.exchange.info.frontend_open_orders(address)
            
            # Filter for trigger orders using the isTrigger field
            trigger_orders = []
            
            for order in frontend_orders:
                # Check if this is actually a trigger order
                if order.get('isTrigger', False):
                    # Apply asset filter if specified
                    if asset is None or order.get('coin') == asset:
                        trigger_orders.append(order)
            
            logger.info(f"Found {len(trigger_orders)} trigger orders" + (f" for {asset}" if asset else ""))
            return trigger_orders
            
        except Exception as e:
            logger.error(f"Error getting trigger orders: {e}")
            return []

    def cancel_trigger_orders(self, order_ids: List[str]) -> Dict[str, Any]:
        """Cancel multiple stop-loss/take-profit orders efficiently.
        
        Args:
            order_ids: List of order IDs to cancel
            
        Returns:
            Dict with cancellation results
        """
        try:
            logger.info(f"🚫 Cancelling {len(order_ids)} trigger orders: {order_ids}")
            
            if not order_ids:
                return {"success": True, "cancelled_count": 0, "errors": []}
            
            cancelled_count = 0
            errors = []
            
            # Cancel each order individually (Hyperliquid doesn't have batch cancel for specific orders)
            for order_id in order_ids:
                try:
                    success = self.cancel_order(order_id)
                    if success:
                        cancelled_count += 1
                        logger.debug(f"✅ Cancelled trigger order: {order_id}")
                    else:
                        error = f"Failed to cancel order {order_id}"
                        errors.append(error)
                        logger.warning(error)
                        
                except Exception as e:
                    error = f"Exception cancelling {order_id}: {str(e)}"
                    errors.append(error)
                    logger.error(error)
            
            success = (cancelled_count == len(order_ids))
            
            logger.info(f"✅ Trigger order cancellation: {cancelled_count}/{len(order_ids)} successful")
            
            return {
                "success": success,
                "cancelled_count": cancelled_count,
                "total_requested": len(order_ids),
                "errors": errors
            }
            
        except Exception as e:
            logger.error(f"Error cancelling trigger orders: {e}")
            return {"success": False, "error": str(e), "cancelled_count": 0}
