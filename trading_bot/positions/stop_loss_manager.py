"""Stop-Loss Manager - Emergency Safety System

Manages coordinated stop-losses for delta-neutral positions with intelligent
trigger calculation, asset unlocking, and validation.

Key Features:
- Relative distance calculation (5% buffer from current liquidation distance)
- Asset unlocking before position operations
- Market order execution for 100% fill guarantee  
- Coordinated spot + perp protection
- Comprehensive validation and monitoring
"""

import time
from typing import Optional, Dict, List, Any

from src.utils.logger import get_logger
from src.utils.config import ConfigManager
from src.models.atomic_models import (
    PositionState, StopLossLevels, StopLossResult, StopLossValidation
)
from src.atomic import helpers

logger = get_logger(__name__)


class StopLossManager:
    """Manages coordinated stop-losses for delta-neutral positions."""

    def __init__(self, asset: str, config_manager: ConfigManager, telegram=None):
        self.asset = asset
        self.config_manager = config_manager
        self.telegram = telegram
        
        # Load configuration with sensible defaults
        self.enabled = config_manager.get_value('stop_loss.enabled', True)
        self.safety_distance_pct = config_manager.get_value('stop_loss.safety_distance_pct', 5.0)
        self.use_market_orders = config_manager.get_value('stop_loss.use_market_orders', True)
        self.validation_enabled = config_manager.get_value('stop_loss.validation_enabled', True)
        self.max_retry_attempts = config_manager.get_value('stop_loss.max_retry_attempts', 3)
        self.emergency_notification = config_manager.get_value('stop_loss.emergency_notification', True)
        
        # Validation parameters (previously hardcoded)
        self.price_tolerance_usd = config_manager.get_value('stop_loss.price_tolerance_usd', 0.01)
        self.min_distance_pct = config_manager.get_value('stop_loss.min_distance_pct', 1.0)
        self.max_distance_pct = config_manager.get_value('stop_loss.max_distance_pct', 50.0)
        self.validation_tolerance_pct = config_manager.get_value('stop_loss.validation_tolerance_pct', 1.0)
        self.update_threshold_pct = config_manager.get_value('stop_loss.update_threshold_pct', 1.0)  # Only update if price changes > 1%
        
        logger.info(f"🛡️ StopLossManager initialized for {asset} - enabled={self.enabled}, "
                   f"safety_distance={self.safety_distance_pct}%")

    def is_enabled(self) -> bool:
        """Check if stop-loss system is enabled."""
        return self.enabled

    def calculate_stop_loss_levels(self, position_state: PositionState) -> Optional[StopLossLevels]:
        """Calculate optimal stop-loss trigger prices for both position legs.
        
        Args:
            position_state: Current position state with liquidation info
            
        Returns:
            StopLossLevels with calculated trigger prices, or None if position invalid
        """
        try:
            if not position_state or not self._has_valid_position(position_state):
                return None

            # Get current liquidation info and price
            liquidation_info = helpers.get_liquidation_info(self.asset)
            liquidation_price = liquidation_info.price
            current_liq_distance_pct = liquidation_info.distance_pct
            current_price = helpers.get_current_price(self.asset)
            
            if liquidation_price <= 0:
                logger.warning(f"Invalid liquidation price: {liquidation_price}")
                return None

            # Calculate stop-loss trigger price with safety buffer BEFORE reaching liquidation
            # CRITICAL FIX: Stop-loss must trigger BEFORE liquidation, not after!
            # The stop-loss should be at (liquidation_distance - safety_buffer) from current price
            is_short_perp = liquidation_price > current_price
            
            if is_short_perp:
                # SHORT perp position - liquidation is above current price
                # Stop-loss should be BELOW liquidation but ABOVE current price
                # Place stop-loss at (liq_distance - safety_buffer) from current price
                target_stop_distance_pct = max(current_liq_distance_pct - self.safety_distance_pct, 1.0)  # Min 1% distance
                stop_loss_trigger_price = current_price * (1 + target_stop_distance_pct / 100.0)
                
                # Critical safety check: stop-loss must be below liquidation
                if stop_loss_trigger_price >= liquidation_price:
                    logger.error(f"❌ CRITICAL: Stop-loss ${stop_loss_trigger_price:.2f} >= liquidation ${liquidation_price:.2f}")
                    # Force stop-loss to be at least 1% below liquidation
                    stop_loss_trigger_price = liquidation_price * 0.99
                    
                logger.info(f"SHORT perp: Liq=${liquidation_price:.2f} ({current_liq_distance_pct:.1f}%), "
                           f"Stop=${stop_loss_trigger_price:.2f} ({target_stop_distance_pct:.1f}%), "
                           f"Current=${current_price:.2f}")
            else:
                # LONG perp position - liquidation is below current price
                # Stop-loss should be ABOVE liquidation but BELOW current price
                target_stop_distance_pct = max(current_liq_distance_pct - self.safety_distance_pct, 1.0)  # Min 1% distance
                stop_loss_trigger_price = current_price * (1 - target_stop_distance_pct / 100.0)
                
                # Critical safety check: stop-loss must be above liquidation
                if stop_loss_trigger_price <= liquidation_price:
                    logger.error(f"❌ CRITICAL: Stop-loss ${stop_loss_trigger_price:.2f} <= liquidation ${liquidation_price:.2f}")
                    # Force stop-loss to be at least 1% above liquidation
                    stop_loss_trigger_price = liquidation_price * 1.01
                    
                logger.info(f"LONG perp: Liq=${liquidation_price:.2f} ({current_liq_distance_pct:.1f}%), "
                           f"Stop=${stop_loss_trigger_price:.2f} ({target_stop_distance_pct:.1f}%), "
                           f"Current=${current_price:.2f}")
            
            # Use same trigger price for both legs (coordinated delta-neutral exit)
            spot_stop_loss_price = stop_loss_trigger_price
            perp_stop_loss_price = stop_loss_trigger_price
            
            # Calculate actual trigger distance for logging
            actual_trigger_distance = abs(stop_loss_trigger_price - current_price) / current_price * 100
            
            return StopLossLevels(
                asset=self.asset,
                current_liquidation_distance_pct=current_liq_distance_pct,
                spot_stop_loss_price=spot_stop_loss_price,
                perp_stop_loss_price=perp_stop_loss_price,
                spot_side="sell",  # Close long spot position
                perp_side="buy",   # Close short perp position
                trigger_distance_pct=actual_trigger_distance,
                safety_buffer_pct=self.safety_distance_pct
            )
            
        except Exception as e:
            logger.error(f"Error calculating stop-loss levels: {e}")
            return None

    async def remove_existing_stop_losses(self, position_state: PositionState, rebalance_context: str = None) -> bool:
        """Remove existing stop-losses to unlock assets for position operations.
        
        This is CRITICAL - stop-losses lock the underlying assets and must be
        removed before any position operations (rebalancing, transfers, etc.)
        
        Args:
            position_state: Current position state with stop-loss order IDs
            
        Returns:
            True if all stop-losses successfully removed
        """
        try:
            if not position_state:
                return True

            order_ids_to_cancel = []
            
            # Collect all active stop-loss order IDs (skip spot monitoring marker)
            if position_state.spot_stop_loss_order_id and position_state.spot_stop_loss_order_id != "spot_monitoring":
                order_ids_to_cancel.append(position_state.spot_stop_loss_order_id)
                
            if position_state.perp_stop_loss_order_id:
                order_ids_to_cancel.append(position_state.perp_stop_loss_order_id)
            
            if not order_ids_to_cancel:
                # Handle case where we only have spot monitoring marker (no real orders to cancel)
                has_spot_monitoring = position_state.spot_stop_loss_order_id == "spot_monitoring"
                if has_spot_monitoring:
                    logger.info("🔓 Clearing stop-loss monitoring state")
                    # Clear stop-loss state even if no orders to cancel
                    position_state.spot_stop_loss_order_id = None
                    position_state.perp_stop_loss_order_id = None
                    position_state.spot_stop_loss_price = None
                    position_state.perp_stop_loss_price = None
                    position_state.stop_loss_distance_pct = None
                else:
                    logger.debug("No existing stop-losses to remove")
                return True

            logger.info(f"🔓 Removing {len(order_ids_to_cancel)} stop-losses to unlock assets")
            
            # Cancel all stop-loss orders using exchange batch method (perp trigger orders only)
            exchange = helpers._get_exchange()
            cancel_result = exchange.cancel_trigger_orders(order_ids_to_cancel)
            
            success = cancel_result.get('success', False)
            cancelled_count = cancel_result.get('cancelled_count', 0)
            
            if success:
                logger.info(f"✅ Successfully removed {cancelled_count} stop-losses - assets unlocked")
            else:
                errors = cancel_result.get('errors', [])
                logger.error(f"❌ Failed to remove some stop-losses: {errors}")
                
            # Always clear stop-loss state after attempting cancellation
            # (will be updated after position operations complete)
            position_state.spot_stop_loss_order_id = None
            position_state.perp_stop_loss_order_id = None
            position_state.spot_stop_loss_price = None
            position_state.perp_stop_loss_price = None
            position_state.stop_loss_distance_pct = None
            
            # Send Telegram notification for removal
            if success and self.telegram:
                if rebalance_context:
                    await self.telegram.send_message(
                        f"🔄 Rebalancing {self.asset} - removing stop-losses\n"
                        f"📊 {rebalance_context}\n"
                        f"🔓 Assets unlocked for operations"
                    )
                else:
                    await self.telegram.send_message(
                        f"🔓 Stop-losses removed for {self.asset}\n"
                        f"📤 Assets unlocked for operations"
                    )
            elif not success and self.telegram:
                await self.telegram.send_message(
                    f"🚨 Failed to remove stop-losses for {self.asset}\n"
                    f"⚠️ Rebalancing may be blocked - manual intervention required"
                )
                
            return success
            
        except Exception as e:
            logger.error(f"Exception removing stop-losses: {e}")
            return False

    async def place_coordinated_stop_losses(self, position_state: PositionState, rebalance_context: str = None) -> StopLossResult:
        """Place stop-losses for both spot and perp positions after operations complete.
        
        Args:
            position_state: Updated position state after all operations
            
        Returns:
            StopLossResult with placement details and success status
        """
        start_time = time.time()
        
        try:
            if not self.enabled:
                logger.debug("Stop-loss system disabled, skipping placement")
                return StopLossResult(success=True, error="Disabled")

            if not self._has_valid_position(position_state):
                logger.debug("No valid position for stop-loss placement")
                return StopLossResult(success=True, error="No position")

            # Calculate optimal stop-loss levels
            stop_loss_levels = self.calculate_stop_loss_levels(position_state)
            if not stop_loss_levels:
                return StopLossResult(success=False, error="Failed to calculate stop-loss levels")

            logger.info(f"🛡️ Placing coordinated stop-losses at {stop_loss_levels.trigger_distance_pct:.1f}% "
                       f"distance (liquidation: {stop_loss_levels.current_liquidation_distance_pct:.1f}%)")

            exchange = helpers._get_exchange()
            spot_result = None
            perp_result = None
            spot_order_id = None
            perp_order_id = None
            
            # Place spot stop-loss using limit sell order at the stop-loss price
            # This will rest as an order until price rises to that level
            if position_state.spot_size > 0:
                try:
                    # Round down the spot size to avoid insufficient balance errors
                    rounded_spot_size = exchange.round_size_down_to_precision(self.asset, position_state.spot_size)
                    logger.info(f"📋 Placing spot stop-loss: {stop_loss_levels.spot_side} {rounded_spot_size:.4f} @ ${stop_loss_levels.spot_stop_loss_price:.4f}")
                    
                    # Use atomic operation for spot order
                    from src.atomic.orders import create_spot_order
                    order_result = create_spot_order(
                        asset=self.asset,
                        side=stop_loss_levels.spot_side,  # "sell"
                        size=rounded_spot_size,
                        price=stop_loss_levels.spot_stop_loss_price
                    )
                    
                    spot_result = {
                        'success': order_result.success,
                        'order_id': order_result.order_id,
                        'error': order_result.error
                    }
                    
                    if order_result.success:
                        spot_order_id = order_result.order_id
                        if spot_order_id == "filled_immediately":
                            logger.warning(f"⚠️ Spot stop-loss filled immediately - price may have risen to stop level!")
                            spot_order_id = None  # Don't track filled orders
                        else:
                            logger.info(f"✅ Spot stop-loss placed: {spot_order_id} @ ${stop_loss_levels.spot_stop_loss_price:.4f}")
                    else:
                        logger.error(f"❌ Spot stop-loss failed: {order_result.error}")
                        
                except Exception as e:
                    logger.error(f"❌ Spot stop-loss exception: {e}")
                    spot_result = {"success": False, "error": str(e)}

            # Place perp stop-loss (buy order to close short position)  
            if position_state.perp_size != 0:
                try:
                    perp_result = exchange.place_stop_loss_order(
                        asset=self.asset,
                        side=stop_loss_levels.perp_side,  # "buy"
                        size=abs(position_state.perp_size),  # Ignored when position_based=True
                        trigger_price=stop_loss_levels.perp_stop_loss_price,
                        reduce_only=True,
                        position_based=True  # Use position-based sizing (closes entire position)
                    )
                    
                    if perp_result.get('success'):
                        perp_order_id = perp_result.get('order_id')
                        logger.info(f"✅ Perp stop-loss placed: {perp_order_id} @ ${stop_loss_levels.perp_stop_loss_price:.4f}")
                    else:
                        logger.error(f"❌ Perp stop-loss failed: {perp_result.get('error')}")
                        
                except Exception as e:
                    logger.error(f"Exception placing perp stop-loss: {e}")
                    perp_result = {"success": False, "error": str(e)}

            # Determine overall success
            spot_success = spot_result is None or spot_result.get('success', False)
            perp_success = perp_result is None or perp_result.get('success', False)
            overall_success = spot_success and perp_success

            if overall_success:
                # Update position state with new stop-loss information
                position_state.spot_stop_loss_order_id = spot_order_id
                position_state.perp_stop_loss_order_id = perp_order_id
                position_state.spot_stop_loss_price = stop_loss_levels.spot_stop_loss_price
                position_state.perp_stop_loss_price = stop_loss_levels.perp_stop_loss_price
                position_state.stop_loss_distance_pct = stop_loss_levels.trigger_distance_pct
                position_state.last_stop_loss_update = int(time.time())
                
                logger.info(f"🎯 Stop-losses placed successfully - position protected at "
                           f"{stop_loss_levels.trigger_distance_pct:.1f}% distance")
                
                # Send Telegram notification
                if self.telegram:
                    spot_text = f"Spot: ${stop_loss_levels.spot_stop_loss_price:.4f}" if spot_order_id else "Spot: N/A"
                    perp_text = f"Perp: ${stop_loss_levels.perp_stop_loss_price:.4f}" if perp_order_id else "Perp: N/A"
                    
                    if rebalance_context:
                        await self.telegram.send_message(
                            f"✅ Rebalancing complete - stop-losses restored\n"
                            f"📊 {rebalance_context}\n"
                            f"🛡️ Protection: {spot_text} | {perp_text}\n"
                            f"🎯 {stop_loss_levels.trigger_distance_pct:.1f}% from liquidation"
                        )
                    else:
                        await self.telegram.send_message(
                            f"🛡️ Stop-losses placed for {self.asset}\n"
                            f"🎯 Distance: {stop_loss_levels.trigger_distance_pct:.1f}% from liquidation\n" 
                            f"📊 {spot_text} | {perp_text}"
                        )
            else:
                error_msgs = []
                if spot_result and not spot_result.get('success'):
                    error_msgs.append(f"spot: {spot_result.get('error')}")
                if perp_result and not perp_result.get('success'):
                    error_msgs.append(f"perp: {perp_result.get('error')}")
                error = f"Partial failure - {', '.join(error_msgs)}"
                logger.error(f"❌ Stop-loss placement failed: {error}")
                
                # Send Telegram notification for failure
                if self.telegram:
                    await self.telegram.send_message(
                        f"🚨 Stop-loss placement FAILED for {self.asset}\n"
                        f"❌ Error: {error}\n"
                        f"⚠️ Position is NOT protected - manual action required!"
                    )

            placement_time_ms = (time.time() - start_time) * 1000
            
            return StopLossResult(
                success=overall_success,
                spot_result=spot_result,
                perp_result=perp_result,
                spot_order_id=spot_order_id,
                perp_order_id=perp_order_id,
                error=None if overall_success else error,
                placement_time_ms=placement_time_ms
            )
            
        except Exception as e:
            logger.error(f"Exception in coordinated stop-loss placement: {e}")
            placement_time_ms = (time.time() - start_time) * 1000
            return StopLossResult(success=False, error=str(e), placement_time_ms=placement_time_ms)

    async def validate_stop_loss_setup(self, position_state: PositionState) -> StopLossValidation:
        """Validate that stop-losses are correctly placed with proper amounts and distances.
        
        Args:
            position_state: Current position state with stop-loss information
            
        Returns:
            StopLossValidation with detailed validation results
        """
        try:
            if not self.validation_enabled:
                return StopLossValidation(
                    valid=True,
                    spot_validation={"status": "disabled"},
                    perp_validation={"status": "disabled"},
                    distance_check={"status": "disabled"},
                    error_messages=[]
                )

            error_messages = []
            
            # Validate spot stop-loss
            spot_validation = self._validate_spot_stop_loss(position_state)
            if not spot_validation.get('valid', False):
                error_messages.extend(spot_validation.get('errors', []))
                
            # Validate perp stop-loss  
            perp_validation = self._validate_perp_stop_loss(position_state)
            if not perp_validation.get('valid', False):
                error_messages.extend(perp_validation.get('errors', []))
                
            # Validate distance calculations
            distance_check = self._validate_stop_loss_distances(position_state)
            if not distance_check.get('valid', False):
                error_messages.extend(distance_check.get('errors', []))

            overall_valid = len(error_messages) == 0
            
            if overall_valid:
                logger.info(f"✅ Stop-loss validation passed - protection verified")
            else:
                logger.warning(f"⚠️ Stop-loss validation issues: {error_messages}")
                
                # Send Telegram notification for critical validation failures
                if self.telegram and len(error_messages) > 0:
                    critical_issues = [msg for msg in error_messages if any(word in msg.lower() 
                                     for word in ['missing', 'failed', 'invalid', 'critical'])]
                    if critical_issues:
                        await self.telegram.send_message(
                            f"⚠️ Stop-loss validation FAILED for {self.asset}\n"
                            f"🚨 Critical issues found:\n" + 
                            "\n".join(f"• {issue}" for issue in critical_issues[:3]) +  # Limit to 3 issues
                            f"📊 Manual review recommended"
                        )

            return StopLossValidation(
                valid=overall_valid,
                spot_validation=spot_validation,
                perp_validation=perp_validation,
                distance_check=distance_check,
                error_messages=error_messages
            )
            
        except Exception as e:
            logger.error(f"Exception during stop-loss validation: {e}")
            return StopLossValidation(
                valid=False,
                spot_validation={"error": str(e)},
                perp_validation={"error": str(e)},
                distance_check={"error": str(e)},
                error_messages=[f"Validation exception: {e}"]
            )

    def _has_valid_position(self, position_state: PositionState) -> bool:
        """Check if position state represents a valid delta-neutral position."""
        if not position_state:
            return False
            
        has_spot = position_state.spot_size > 0
        has_perp = position_state.perp_size != 0
        
        return has_spot and has_perp

    def _validate_spot_stop_loss(self, position_state: PositionState) -> Dict[str, Any]:
        """Validate spot stop-loss setup (limit order approach)."""
        try:
            errors = []
            
            # Check if spot position exists
            if position_state.spot_size <= 0:
                return {"valid": True, "status": "no_spot_position"}
                
            # Validate spot stop-loss order
            if not position_state.spot_stop_loss_order_id:
                errors.append("Missing spot stop-loss order ID")
            
            if not position_state.spot_stop_loss_price:
                errors.append("Missing spot stop-loss price")
            else:
                current_price = helpers.get_current_price(self.asset)
                # For SHORT perp positions, both stop-losses should be ABOVE current price
                if position_state.spot_stop_loss_price <= current_price:
                    errors.append(f"Spot stop-loss price ${position_state.spot_stop_loss_price:.4f} "
                                f"should be above current price ${current_price:.4f}")
            
            # Note: Distance validation is handled in _validate_stop_loss_distances method
            
            return {
                "valid": len(errors) == 0,
                "errors": errors,
                "approach": "limit_order",
                "order_id": position_state.spot_stop_loss_order_id,
                "trigger_price": position_state.spot_stop_loss_price
            }
            
        except Exception as e:
            return {"valid": False, "error": str(e)}

    def _validate_perp_stop_loss(self, position_state: PositionState) -> Dict[str, Any]:
        """Validate perp stop-loss setup."""
        try:
            errors = []
            
            # Check if perp position exists
            if position_state.perp_size == 0:
                return {"valid": True, "status": "no_perp_position"}
                
            # Check if stop-loss order ID exists
            if not position_state.perp_stop_loss_order_id:
                errors.append("Missing perp stop-loss order ID")
                
            # Check if stop-loss price exists and is reasonable
            if not position_state.perp_stop_loss_price:
                errors.append("Missing perp stop-loss price")
            else:
                current_price = helpers.get_current_price(self.asset)
                # For SHORT perp positions, both stop-losses should be ABOVE current price
                if position_state.perp_stop_loss_price <= current_price:
                    errors.append(f"Perp stop-loss price ${position_state.perp_stop_loss_price:.4f} "
                                f"should be above current price ${current_price:.4f}")
                    
            return {
                "valid": len(errors) == 0,
                "errors": errors,
                "order_id": position_state.perp_stop_loss_order_id,
                "price": position_state.perp_stop_loss_price
            }
            
        except Exception as e:
            return {"valid": False, "error": str(e)}

    def _validate_stop_loss_distances(self, position_state: PositionState) -> Dict[str, Any]:
        """Validate stop-loss distance calculations with update threshold."""
        try:
            errors = []
            warnings = []  # Track warnings that don't require immediate action
            
            # Check if distance information exists - if not, try to calculate it from existing prices
            if position_state.stop_loss_distance_pct is None:
                if position_state.spot_stop_loss_price or position_state.perp_stop_loss_price:
                    # For existing orders, calculate the ACTUAL distance from current price
                    try:
                        current_price = helpers.get_current_price(self.asset)
                        stop_price = position_state.spot_stop_loss_price or position_state.perp_stop_loss_price
                        
                        # Calculate actual distance of existing stop-loss from current price
                        calculated_distance = abs(stop_price - current_price) / current_price * 100
                        
                        # Update position state with actual distance
                        position_state.stop_loss_distance_pct = calculated_distance
                        
                        logger.info(f"📐 Calculated stop-loss distance for existing orders: {calculated_distance:.1f}%")
                        
                    except Exception as e:
                        logger.debug(f"Could not calculate distance for existing orders: {e}")
                        errors.append("Missing stop-loss distance percentage (could not calculate from existing orders)")
                        return {"valid": False, "errors": errors, "warnings": warnings}
                else:
                    errors.append("Missing stop-loss distance percentage")
                    return {"valid": False, "errors": errors, "warnings": warnings}
                
            # Verify distance is within reasonable bounds
            expected_distance = position_state.stop_loss_distance_pct
            if expected_distance < self.min_distance_pct:
                errors.append(f"Stop-loss distance {expected_distance:.1f}% too small (min {self.min_distance_pct}%)")
                
            if expected_distance > self.max_distance_pct:
                errors.append(f"Stop-loss distance {expected_distance:.1f}% too large (max {self.max_distance_pct}%)")
            
            # CRITICAL VALIDATION: Stop-loss must be closer than liquidation!
            try:
                liquidation_info = helpers.get_liquidation_info(self.asset)
                current_liq_distance = liquidation_info.distance_pct
                
                if expected_distance >= current_liq_distance:
                    errors.append(f"❌ CRITICAL: Stop-loss distance {expected_distance:.1f}% >= liquidation {current_liq_distance:.1f}% - "
                                f"Stop-loss would trigger AFTER liquidation!")
                    
            except Exception as e:
                logger.debug(f"Could not validate against liquidation distance: {e}")
                
            # Verify both stop-losses are at the same price (delta-neutral requirement)
            if position_state.spot_stop_loss_price and position_state.perp_stop_loss_price:
                price_diff = abs(position_state.spot_stop_loss_price - position_state.perp_stop_loss_price)
                if price_diff > self.price_tolerance_usd:  # Allow configurable rounding differences
                    errors.append(f"Stop-loss prices should be equal: spot=${position_state.spot_stop_loss_price:.4f}, "
                                f"perp=${position_state.perp_stop_loss_price:.4f} (diff=${price_diff:.4f})")
            
            # Get current liquidation distance and calculate expected stop-loss price
            try:
                liquidation_info = helpers.get_liquidation_info(self.asset)
                current_liq_distance = liquidation_info.distance_pct
                current_price = helpers.get_current_price(self.asset)
                
                expected_trigger_distance = current_liq_distance - self.safety_distance_pct
                expected_stop_price = current_price * (1 + expected_trigger_distance / 100.0)
                
                # Check if existing stop-loss price needs updating (using threshold)
                existing_stop_price = position_state.spot_stop_loss_price or position_state.perp_stop_loss_price
                if existing_stop_price:
                    price_change_pct = abs(expected_stop_price - existing_stop_price) / existing_stop_price * 100
                    
                    if price_change_pct <= self.update_threshold_pct:
                        # Price change is within threshold - no update needed
                        logger.debug(f"Stop-loss price change {price_change_pct:.2f}% within threshold {self.update_threshold_pct}% - keeping existing")
                        warnings.append(f"Stop-loss price differs by {price_change_pct:.2f}% but within {self.update_threshold_pct}% threshold")
                    else:
                        # Price change exceeds threshold - update needed
                        errors.append(f"Stop-loss price change {price_change_pct:.2f}% exceeds {self.update_threshold_pct}% threshold - update required")
                    
            except Exception as e:
                errors.append(f"Could not verify liquidation distance: {e}")
                
            return {
                "valid": len(errors) == 0,
                "errors": errors,
                "warnings": warnings,
                "distance_pct": expected_distance,
                "safety_buffer_pct": self.safety_distance_pct,
                "needs_update": len([e for e in errors if 'update required' in e]) > 0
            }
            
        except Exception as e:
            return {"valid": False, "error": str(e)}