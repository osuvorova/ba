"""
Level 4: Bot Orchestration - Main Funding Arbitrage Bot

This is the top-level orchestration layer that coordinates all lower levels:
- Level 3: Position Operations (business logic)
- Level 2: Atomic Operations (exchange interactions)
- Level 1: Exchange Implementation (Hyperliquid SDK)
- Level 0: Utilities (logging, config, state, notifications)

Core responsibilities:
- 1-minute monitoring and execution cycle
- Priority-based operation scheduling
- Kill-switch monitoring and emergency procedures
- State persistence and recovery
- Telegram notifications and health reporting
"""

import argparse
import asyncio
import time
import signal
import sys
from datetime import datetime
from dataclasses import asdict

from src.utils.logger import get_logger
from src.utils.config import ConfigManager
from src.utils.state import StateManager
from src.utils.telegram import TelegramNotifier
from src.exchanges.hyperliquid import HyperliquidExchange
from src.atomic import helpers
from src.positions import get_position_status
from src.positions.intelligent_rebalancing import RebalanceManager
from src.positions.stop_loss_manager import StopLossManager
from src.models.atomic_models import PositionState, HealthMetrics

logger = get_logger(__name__)


class FundingArbitrageBot:
    """
    Main funding arbitrage bot implementing complete trading cycle.

    Operates on 1-minute cycles with priority-based execution:
    1. Emergency checks (kill switches, stop flag)
    2. Health monitoring (deleveraging thresholds)
    3. Delta neutrality maintenance
    4. Position rebalancing (if conditions met)
    5. Funding rate monitoring and position optimization
    """

    def __init__(self, asset: str, config_dir: str = "config"):
        """Initialize the funding arbitrage bot."""
        self.asset = asset
        self.running = False
        self.cycle_count = 0
        self.emergency_shutdown = False

        # Load configuration first
        self.config_manager = ConfigManager(asset, config_dir)

        # Initialize components
        self.state_manager = StateManager(f"data/state_{asset.lower()}.json")
        # Initialize Telegram with configuration
        notification_level = self.config_manager.get_value('telegram.notification_level', 'all')
        rate_limit_seconds = self.config_manager.get_value('telegram.rate_limit_seconds', 2)
        self.telegram = TelegramNotifier(notification_level=notification_level, rate_limit_seconds=rate_limit_seconds)
        self.exchange = None
        self.rebalance_manager = None
        self.config = {
            'cycle_interval_seconds': self.config_manager.get_value('trading.cycle_interval_seconds', 60),
            'max_position_usd': self.config_manager.get_value('position.max_position_usd', 1000.0),
            'funding_rate_threshold': self.config_manager.get_value('funding.min_funding_rate', 0.00001),
            'delta_threshold_pct': self.config_manager.get_value('risk.delta_threshold_pct', 0.1),
            'emergency_stop_flag_file': self.config_manager.get_value('kill_switches.manual_stop_file', 'stop.flag')
        }

        logger.info(f"Initialized FundingArbitrageBot for {asset} with config: {self.config}")

    async def initialize(self):
        """Initialize exchange connection and atomic operations."""
        try:
            # Initialize exchange (no async initialize method needed)
            self.exchange = HyperliquidExchange(testnet=False)

            # Set exchange for atomic operations
            helpers.set_exchange(self.exchange)

            # Initialize RebalanceManager
            self.rebalance_manager = RebalanceManager(self.asset, self.config_manager, self.telegram)
            
            # Initialize StopLossManager
            self.stop_loss_manager = StopLossManager(asset=self.asset, config_manager=self.config_manager, telegram=self.telegram)

            # Test connection
            if not self.exchange.test_connection():
                raise Exception("Exchange connection test failed")

            # Load persisted state
            self.load_state()

            # Send comprehensive startup notification
            state_data = self.state_manager.load_state()
            existing_position = state_data and state_data.get('position', {}).get('spot_size', 0) != 0
            account_equity = helpers.get_account_equity()
            
            await self.telegram.send_message(
                f"🤖 **Funding Arbitrage Bot Started**\n"
                f"🎯 Asset: {self.asset}\n"
                f"⏰ Cycle: {self.config['cycle_interval_seconds']}s\n"
                f"📊 Max Position: ${self.config['max_position_usd']:.2f}\n"
                f"💰 Account Equity: ${account_equity:.2f}\n"
                f"📈 Position Status: {'Active' if existing_position else 'No Position'}\n"
                f"🔧 Notification Level: {self.config_manager.get_value('telegram.notification_level', 'all')}"
            )

            logger.info(f"Bot initialized successfully for {self.asset}")

        except Exception as e:
            logger.error(f"Failed to initialize bot: {e}")
            await self.telegram.send_message(f"🚨 Bot initialization failed: {e}")
            raise

    def load_state(self):
        """Load persisted bot state."""
        try:
            state_data = self.state_manager.load_state()
            if state_data:
                logger.info(f"Loaded state: timestamp={state_data.get('timestamp', 0)}")
                # Pass state data to rebalance manager for timer initialization
                if self.rebalance_manager:
                    rebalance_state = state_data.get('rebalancing', {})
                    self.rebalance_manager.load_state(rebalance_state)
        except Exception as e:
            logger.warning(f"Failed to load state: {e}")

    def save_state(self, position_state: PositionState, health_metrics: HealthMetrics):
        """Save current bot state."""
        try:
            state_data = {
                'timestamp': int(time.time()),
                'cycle_count': self.cycle_count,
                'position': asdict(position_state),
                'health': asdict(health_metrics),
                'asset': self.asset,
                'rebalancing': self.rebalance_manager.get_state() if self.rebalance_manager else {}
            }
            self.state_manager.save_state(state_data)
        except Exception as e:
            logger.warning(f"Failed to save state: {e}")

    def check_stop_conditions(self) -> tuple[bool, str]:
        """Check for emergency stop conditions based on configuration."""
        try:
            # 1. Manual stop flag file
            if self.config_manager.get_value('kill_switches.enable_manual_stop', True):
                stop_flag = helpers.check_stop_flag()
                if stop_flag:
                    return True, "Manual stop flag activated"

            # 2. Negative funding rate check
            if self.config_manager.get_value('kill_switches.enable_negative_funding', True):
                funding_rate = helpers.get_funding_rate(self.asset)
                if funding_rate < 0:
                    return True, f"Negative funding rate: {funding_rate:.4f}"

            # 3. Account equity threshold check
            if self.config_manager.get_value('kill_switches.enable_low_equity', True):
                account_equity = helpers.get_account_equity()
                emergency_equity_threshold = self.config_manager.get_value('risk.min_equity_usd', 100.0) / 2  # Half of minimum equity
                if account_equity < emergency_equity_threshold:  # Emergency threshold
                    return True, f"Account equity below ${emergency_equity_threshold}: ${account_equity:.2f}"

            return False, ""

        except Exception as e:
            logger.error(f"Error checking stop conditions: {e}")
            # 4. API/System failure check (configurable)
            if self.config_manager.get_value('kill_switches.enable_api_failures', True):
                return True, f"Stop check failed: {e}"
            else:
                logger.warning(f"Stop check failed but API failure kill switch disabled: {e}")
                return False, ""

    async def execute_main_cycle(self):
        """Execute one complete bot cycle."""
        cycle_start_time = time.time()

        try:
            logger.info(f"Starting cycle {self.cycle_count + 1} for {self.asset}")

            # PRIORITY 0: Order Hygiene - Clean up stuck orders
            # Must run BEFORE anything else to ensure clean state
            await self._cleanup_stuck_orders()

            # PRIORITY 1: Emergency stop checks
            should_stop, stop_reason = self.check_stop_conditions()
            if should_stop:
                logger.critical(f"Emergency stop triggered: {stop_reason}")
                await self.emergency_shutdown_procedure(stop_reason)
                return False  # Signal to stop main loop

            # PRIORITY 1.5: EVM wallet monitoring and USDT processing
            await self.process_evm_usdt()

            # PRIORITY 1.6: Check and convert any USDT in spot wallet to USDC
            # This ensures all stablecoins are in USDC for position operations
            spot_usdt = self.exchange.get_spot_balance("USDT0")
            min_conversion = self.config_manager.get_value('orders.min_order_usd', 10.0)
            if spot_usdt >= min_conversion:
                logger.info(f"Converting ${spot_usdt:.2f} USDT in spot wallet to USDC")
                slippage_pct = self.config_manager.get_value('evm.stables_slippage_pct', 0.0001)
                conversion = self.exchange.convert_usdt_to_usdc(spot_usdt, slippage_pct=slippage_pct)
                if conversion.get("success") and conversion.get("filled"):
                    logger.info(f"✅ Converted spot USDT to USDC")
                elif not conversion.get("success"):
                    logger.warning(f"Failed to convert spot USDT: {conversion.get('error')}")

            # PRIORITY 1.7: Ensure leverage is set correctly for existing positions
            leverage = self.config_manager.get_value('trading.leverage', 3)
            position_state = get_position_status(self.asset)
            if position_state.perp_size != 0:
                try:
                    logger.debug(f"Ensuring leverage is set to {leverage}x for {self.asset}")
                    leverage_result = self.exchange.exchange.update_leverage(leverage, self.asset)
                    logger.debug(f"Leverage update result: {leverage_result}")
                except Exception as e:
                    logger.warning(f"Failed to update leverage: {e}")

            # PRIORITY 2: Unified Intelligent Rebalancing System
            # Replaces old: deleveraging (Priority 2), delta correction (Priority 3), rebalancing (Priority 4)
            position_state = get_position_status(self.asset)
            logger.info(f"🔍 Position state: spot_size={position_state.spot_size}, perp_size={position_state.perp_size}")

            # Store rebalancing context for stop-loss notifications
            self.current_rebalance_context = None

            # Consider positions below 0.1 tokens as "effectively no position"
            effective_no_position = abs(position_state.spot_size) < 0.1 and abs(position_state.perp_size) < 0.1
            if effective_no_position:
                # No position exists - use rebalancing system to create optimal position
                logger.info(f"📊 No position detected - using rebalancing system to create optimal position")

                # The rebalancing system will naturally create the perfect position from zero
                # using the sophisticated Hyperliquid liquidation algorithm with 3x leverage
                rebalance_decision = self.rebalance_manager.check_rebalance_needed()
                if rebalance_decision:
                    logger.info(f"🎯 Rebalancing will create position: {rebalance_decision.reasoning}")
                    result = await self.rebalance_manager.execute_rebalance(rebalance_decision)
                    if result.success:
                        logger.info(f"✅ Position created via rebalancing system")
                    else:
                        logger.error(f"❌ Failed to create position: {result.error}")
                else:
                    logger.info(f"ℹ️ Rebalancing determined no position needed at this time")
            else:
                # CRITICAL: Detect existing stop-losses BEFORE any operations
                # This ensures we know about stop-losses that are locking assets
                existing_orders = await self._detect_existing_stop_loss_orders()
                if existing_orders['spot_order_id'] or existing_orders['perp_order_id']:
                    logger.info(f"🔍 Detected existing stop-loss orders: spot={existing_orders['spot_order_id']}, perp={existing_orders['perp_order_id']}")
                    # Update position state with detected order IDs
                    if existing_orders['spot_order_id']:
                        position_state.spot_stop_loss_order_id = existing_orders['spot_order_id']
                        position_state.spot_stop_loss_price = existing_orders['spot_price']
                    if existing_orders['perp_order_id']:
                        position_state.perp_stop_loss_order_id = existing_orders['perp_order_id']
                        position_state.perp_stop_loss_price = existing_orders['perp_price']
                
                # Position exists - make rebalancing decision ONCE to avoid race conditions
                rebalance_decision = self.rebalance_manager.check_rebalance_needed()
                
                # STEP 2A: Remove stop-losses before position operations if needed (unlock assets)
                await self._manage_stop_losses_before_operations(position_state, rebalance_decision)
                
                # STEP 2B: Execute rebalancing using same decision
                if rebalance_decision:
                    logger.info(f"Unified rebalance needed: {rebalance_decision.trigger} action")
                    
                    # Store context for stop-loss placement notification
                    self.current_rebalance_context = f"{rebalance_decision.trigger}: {rebalance_decision.action}"
                    if hasattr(rebalance_decision, 'change_usd') and rebalance_decision.change_usd:
                        self.current_rebalance_context += f" ${abs(rebalance_decision.change_usd):.2f}"
                    
                    result = await self.rebalance_manager.execute_rebalance(rebalance_decision)
                    if result.success:
                        logger.info(f"Unified rebalance successful: {rebalance_decision.trigger}")
                        # Telegram notification sent from RebalanceManager
                    else:
                        logger.error(f"Unified rebalance failed: {result.error}")
                        await self.telegram.send_message(f"⚠️ Rebalancing failed: {result.error}")
                        self.current_rebalance_context = None  # Clear context on failure

                        # CRITICAL: Restore stop-loss protection immediately if rebalancing failed
                        # Position was left unprotected after stop-loss removal
                        logger.warning(f"🚨 Restoring stop-loss protection after rebalancing failure")
                        try:
                            current_position_state = get_position_status(self.asset)
                            await self._manage_stop_losses_after_operations(current_position_state)
                            logger.info(f"✅ Stop-loss protection restored after failure")
                        except Exception as e:
                            logger.error(f"❌ CRITICAL: Failed to restore stop-loss protection: {e}")
                            await self.telegram.send_message(f"🚨 CRITICAL: Stop-loss restoration failed: {e}")
                            # This is critical - position may be unprotected
                else:
                    logger.debug("No rebalancing needed")

            # Transfer excess spot funds to perp for capital efficiency
            from src.positions.fund_management import consolidate_funds_to_perp
            consolidate_funds_to_perp(
                asset=self.asset,
                telegram=self.telegram
            )

            # Get final position state for stop-loss placement
            position_state = get_position_status(self.asset)
            
            # STEP 2B: Place stop-losses after all operations (protect final state)
            await self._manage_stop_losses_after_operations(position_state)
            
            # Clear rebalancing context after stop-loss placement
            self.current_rebalance_context = None

            # Create basic health metrics for state persistence
            from src.positions.health import monitor_position_health
            health_metrics = monitor_position_health(self.asset)
            self.save_state(position_state, health_metrics)

            # Cycle complete
            cycle_time = time.time() - cycle_start_time
            self.cycle_count += 1

            logger.debug(f"Cycle {self.cycle_count} completed in {cycle_time:.2f}s")

            return True  # Continue running

        except Exception as e:
            logger.error(f"Cycle execution failed: {e}")
            # Escape special characters for Telegram markdown
            error_msg = str(e).replace('_', '\\_').replace('*', '\\*').replace('[', '\\[').replace(']', '\\]').replace('(', '\\(').replace(')', '\\)')
            await self.telegram.send_message(f"🚨 Cycle {self.cycle_count + 1} failed: {error_msg}")
            return True  # Continue running despite error

    async def process_evm_usdt(self):
        """Process EVM wallet USDT: transfer all to spot and convert to USDC."""
        try:
            # Check EVM USDT balance
            evm_usdt_balance = self.exchange.get_evm_usdt_balance()

            if evm_usdt_balance < 0.01:  # Less than 1 cent
                logger.debug(f"No significant USDT in EVM wallet: ${evm_usdt_balance:.6f}")
                return

            logger.info(f"Found ${evm_usdt_balance:.2f} USDT in EVM wallet - processing...")

            # Step 1: Transfer all USDT from EVM to spot
            transfer_result = self.exchange.transfer_evm_to_spot(evm_usdt_balance)

            if not transfer_result.get("success"):
                logger.error(f"EVM→Spot transfer failed: {transfer_result.get('error')}")
                await self.telegram.send_message(f"⚠️ EVM USDT transfer failed: {transfer_result.get('error')}")
                return

            logger.info(f"✅ Transferred ${evm_usdt_balance:.2f} USDT from EVM to spot")
            await self.telegram.send_message(f"💰 EVM→Spot: ${evm_usdt_balance:.2f} USDT transferred")

            # Step 2: Convert USDT to USDC (but only if above minimum)
            min_order_usd = self.config_manager.get_value('orders.min_order_usd', 10.0)
            if evm_usdt_balance >= min_order_usd:
                # Use stable conversion slippage (0.01%), not regular order slippage (1%)
                stable_slippage = self.config_manager.get_value('evm.stables_slippage_pct', 0.0001)
                conversion_result = self.exchange.convert_usdt_to_usdc(evm_usdt_balance, stable_slippage)

                if conversion_result.get("success") and conversion_result.get("filled"):
                    actual_usdc = conversion_result.get("expected_usdc", evm_usdt_balance)
                    logger.info(f"✅ Converted ${evm_usdt_balance:.2f} USDT to ${actual_usdc:.2f} USDC")
                    await self.telegram.send_message(f"💱 USDT→USDC: ${evm_usdt_balance:.2f} → ${actual_usdc:.2f} ✅")
                elif conversion_result.get("order_id"):
                    # Order placed but not filled yet
                    order_id = conversion_result.get("order_id")
                    logger.info(f"⏳ USDT conversion order placed: {order_id} (waiting for fill)")
                    await self.telegram.send_message(f"💱 USDT→USDC order placed: ${evm_usdt_balance:.2f} (pending)")
                else:
                    error_msg = conversion_result.get('error', 'Unknown error')
                    logger.warning(f"USDT→USDC conversion failed: {error_msg}")
                    await self.telegram.send_message(f"⚠️ USDT→USDC failed: {error_msg}")
            else:
                logger.info(f"USDT amount ${evm_usdt_balance:.2f} below ${min_order_usd} minimum - keeping as USDT")
                await self.telegram.send_message(f"ℹ️ USDT ${evm_usdt_balance:.2f} kept in spot (below ${min_order_usd} min)")

        except Exception as e:
            logger.error(f"EVM USDT processing failed: {e}")
            await self.telegram.send_message(f"🚨 EVM processing error: {e}")


    async def emergency_shutdown_procedure(self, reason: str):
        """Execute emergency shutdown procedure with complete order cancellation."""
        try:
            logger.critical(f"EMERGENCY SHUTDOWN: {reason}")
            self.emergency_shutdown = True

            # STEP 1: Cancel ALL orders (including stop-losses) immediately
            logger.critical("Step 1: Cancelling all orders (including stop-losses)")
            try:
                cancel_result = self.exchange.cancel_all_orders()
                if cancel_result.get('success'):
                    cancelled_count = cancel_result.get('cancelled_count', 0)
                    logger.critical(f"✅ Cancelled {cancelled_count} orders")
                else:
                    logger.error(f"⚠️ Order cancellation partial: {cancel_result.get('error', 'Unknown error')}")
            except Exception as e:
                logger.error(f"⚠️ Order cancellation failed: {e} - proceeding with position closure")

            # STEP 2: Close position immediately using market orders
            logger.critical("Step 2: Closing positions with market orders")
            from src.positions.lifecycle import close_position

            max_slippage = self.config_manager.get_value('orders.max_slippage_pct', 1.0)
            emergency_multiplier = self.config_manager.get_value('orders.emergency_slippage_multiplier', 2.0)
            result = close_position(self.asset, method="market", timeout_seconds=60, slippage_pct=max_slippage, emergency_slippage_multiplier=emergency_multiplier)

            # STEP 3: Verify complete closure
            from src.positions.lifecycle import get_position_status
            final_position = get_position_status(self.asset)
            positions_exist = final_position.spot_size != 0 or final_position.perp_size != 0
            
            if result.success and not positions_exist:
                await self.telegram.send_message(
                    f"🚨 EMERGENCY SHUTDOWN COMPLETE\n"
                    f"Reason: {reason}\n"
                    f"✅ All orders cancelled\n"
                    f"✅ Position closed successfully\n"
                    f"Asset: {self.asset}"
                )
                logger.critical("Emergency shutdown completed - all orders cancelled, position closed")
            else:
                # Detailed failure reporting
                status_msg = []
                if result.success:
                    status_msg.append("✅ Close command executed")
                else:
                    status_msg.append(f"❌ Close error: {result.error}")
                
                if positions_exist:
                    status_msg.append(f"⚠️ Remaining: spot={final_position.spot_size:.4f}, perp={final_position.perp_size:.4f}")
                else:
                    status_msg.append("✅ No remaining positions")

                await self.telegram.send_message(
                    f"🚨 EMERGENCY SHUTDOWN STATUS\n"
                    f"Reason: {reason}\n" +
                    "\n".join(status_msg) +
                    f"\n{'🔴 MANUAL INTERVENTION REQUIRED' if positions_exist else '✅ Shutdown complete'}"
                )
                
                if positions_exist:
                    logger.critical(f"Emergency shutdown incomplete - remaining positions detected")
                else:
                    logger.critical("Emergency shutdown completed - positions cleared")

        except Exception as e:
            logger.critical(f"Emergency shutdown procedure failed: {e}")
            await self.telegram.send_message(
                f"🚨 CRITICAL ERROR\n"
                f"Emergency shutdown failed: {e}\n"
                f"🔴 IMMEDIATE MANUAL INTERVENTION REQUIRED"
            )

    async def run(self):
        """Main bot execution loop."""
        self.running = True
        logger.info(f"Starting main bot loop for {self.asset}")

        try:
            while self.running:
                # Execute main cycle
                should_continue = await self.execute_main_cycle()

                if not should_continue or self.emergency_shutdown:
                    logger.info("Bot stopping due to shutdown signal")
                    break

                # Wait for next cycle
                await asyncio.sleep(self.config['cycle_interval_seconds'])

        except asyncio.CancelledError:
            logger.info("Bot execution cancelled")
        except Exception as e:
            logger.critical(f"Critical bot error: {e}")
            await self.telegram.send_message(f"🚨 CRITICAL BOT ERROR: {e}")
        finally:
            await self.cleanup()

    async def cleanup(self):
        """Clean up resources on shutdown."""
        try:
            logger.info("Cleaning up bot resources")

            if self.exchange:
                # Could add exchange cleanup if needed
                pass

            # Enhanced shutdown notification with final status
            try:
                account_equity = helpers.get_account_equity()
                state_data = self.state_manager.load_state()
                has_position = state_data and state_data.get('position', {}).get('spot_size', 0) != 0
                
                await self.telegram.send_message(
                    f"🛑 **Funding Arbitrage Bot Stopped**\n"
                    f"🎯 Asset: {self.asset}\n"
                    f"💰 Final Equity: ${account_equity:.2f}\n"
                    f"📊 Cycles Completed: {getattr(self, 'cycle_count', 0)}\n"
                    f"📈 Position Status: {'Active - Manual Close Needed' if has_position else 'Clean Shutdown'}\n"
                    f"⏰ Stopped at: {datetime.now().strftime('%H:%M:%S')}"
                )
            except Exception:
                # Fallback to simple notification
                await self.telegram.send_message(f"🛑 Funding Arbitrage Bot Stopped - {self.asset}")

        except Exception as e:
            logger.error(f"Cleanup error: {e}")

    async def _manage_stop_losses_before_operations(self, position_state: PositionState, rebalance_decision):
        """Remove existing stop-losses before position operations to unlock assets.
        
        CRITICAL: This must ALWAYS run before rebalancing to:
        1. Validate existing stop-losses against current configuration
        2. Remove invalid stop-losses to unlock assets
        3. Remove stop-losses if rebalancing is needed
        """
        if position_state.spot_size == 0 and position_state.perp_size == 0:
            logger.debug("No position exists - skipping stop-loss removal")
            return
        
        try:
            # ALWAYS validate existing stop-losses first
            if position_state.spot_stop_loss_order_id or position_state.perp_stop_loss_order_id:
                validation = await self.stop_loss_manager.validate_stop_loss_setup(position_state)
                
                if not validation.valid:
                    # Check if this is a critical error or just needs update beyond threshold
                    critical_errors = [e for e in validation.error_messages if 'CRITICAL' in e or 'Missing' in e]
                    needs_update = validation.distance_check.get('needs_update', False)
                    
                    if critical_errors:
                        logger.info(f"⚠️ Critical stop-loss issues: {critical_errors}")
                        # Remove invalid stop-losses immediately
                        removal_success = await self.stop_loss_manager.remove_existing_stop_losses(
                            position_state, 
                            "Critical stop-loss issues - removing for replacement"
                        )
                        if removal_success:
                            logger.info("✅ Invalid stop-losses removed - assets unlocked")
                        else:
                            logger.error("❌ Failed to remove invalid stop-losses")
                            # This is critical - stop-losses are blocking assets
                            await self.telegram.send_message(
                                f"🚨 CRITICAL: Failed to remove invalid stop-losses for {self.asset}\n"
                                f"Assets may be locked - manual intervention required!"
                            )
                            return
                    elif needs_update:
                        logger.info(f"📊 Stop-loss price change exceeds threshold - will update")
                        # Mark for update but don't remove yet (will be handled with rebalancing)
                        position_state.needs_stop_loss_update = True
                    else:
                        # Minor issues within tolerance - log warnings but keep existing
                        if validation.distance_check.get('warnings'):
                            logger.debug(f"Stop-loss warnings (within tolerance): {validation.distance_check['warnings']}")
                else:
                    logger.debug("✅ Existing stop-losses are valid and within update threshold")
            
            # Additionally, remove stop-losses if rebalancing is about to happen OR if update is needed
            needs_stop_loss_update = getattr(position_state, 'needs_stop_loss_update', False)
            if rebalance_decision or needs_stop_loss_update:
                if rebalance_decision:
                    logger.info(f"Rebalancing needed ({rebalance_decision.trigger}) - ensuring stop-losses are removed")
                    # Create context for Telegram notification
                    rebalance_context = f"{rebalance_decision.trigger}: {rebalance_decision.action}"
                    if hasattr(rebalance_decision, 'change_usd') and rebalance_decision.change_usd:
                        rebalance_context += f" ${abs(rebalance_decision.change_usd):.2f}"
                elif needs_stop_loss_update:
                    logger.info("Stop-loss update needed (price change exceeded threshold) - removing for replacement")
                    rebalance_context = "Stop-loss price update required"
                
                # Remove any remaining stop-losses
                if position_state.spot_stop_loss_order_id or position_state.perp_stop_loss_order_id:
                    removal_success = await self.stop_loss_manager.remove_existing_stop_losses(position_state, rebalance_context)
                    if removal_success:
                        logger.info("✅ Stop-losses removed for rebalancing - assets unlocked")
                    else:
                        logger.error("⚠️ Failed to remove stop-losses - rebalancing may fail")
            else:
                logger.debug("No rebalancing needed - stop-losses validated")
                
        except Exception as e:
            logger.error(f"❌ Error in stop-loss management: {e}")
            # This is critical - we can't proceed safely
            await self.telegram.send_message(f"🚨 Critical stop-loss management error for {self.asset}: {e}")

    async def _manage_stop_losses_after_operations(self, position_state: PositionState):
        """Place coordinated stop-losses after all operations to protect final position state."""
        if position_state.spot_size == 0 and position_state.perp_size == 0:
            logger.debug("No position exists - skipping stop-loss placement")
            return
        
        try:
            # Check if existing stop-losses are still valid
            if await self._are_existing_stop_losses_valid(position_state):
                logger.debug("✅ Existing stop-losses are valid - no replacement needed")
                return
                
            # Cancel existing stop-losses before placing new ones
            await self.stop_loss_manager.remove_existing_stop_losses(position_state)
                
            # Place coordinated stop-losses
            stop_loss_result = await self.stop_loss_manager.place_coordinated_stop_losses(position_state, self.current_rebalance_context)
            
            if stop_loss_result.success:
                # Update position state with stop-loss information
                position_state.spot_stop_loss_order_id = stop_loss_result.spot_order_id
                position_state.perp_stop_loss_order_id = stop_loss_result.perp_order_id
                
                # Extract stop-loss prices from results - calculate from stop-loss levels
                levels = self.stop_loss_manager.calculate_stop_loss_levels(position_state)
                if levels:
                    position_state.spot_stop_loss_price = levels.spot_stop_loss_price
                    position_state.perp_stop_loss_price = levels.perp_stop_loss_price
                    position_state.stop_loss_distance_pct = levels.trigger_distance_pct
                
                position_state.last_stop_loss_update = int(time.time())
                
                logger.info("✅ Stop-losses placed - position protected")
                
                # Validate the setup
                await self._validate_stop_loss_setup(position_state)
                
            else:
                error_msg = f"Stop-loss placement failed: {stop_loss_result.error}"
                logger.error(f"❌ {error_msg}")
                await self.telegram.send_message(f"🚨 {error_msg} for {self.asset}")
                
        except Exception as e:
            error_msg = f"Error placing stop-losses: {e}"
            logger.error(f"❌ {error_msg}")
            await self.telegram.send_message(f"🚨 {error_msg} for {self.asset}")

    async def _are_existing_stop_losses_valid(self, position_state: PositionState) -> bool:
        """Check if existing stop-losses are still valid and don't need replacement."""
        try:
            # First, try to detect existing stop-loss orders on the exchange
            # even if position state doesn't have order IDs saved
            existing_orders = await self._detect_existing_stop_loss_orders()
            
            if existing_orders['spot_order_id'] or existing_orders['perp_order_id']:
                logger.info(f"🔍 Detected existing stop-loss orders: spot={existing_orders['spot_order_id']}, perp={existing_orders['perp_order_id']}")
                
                # Update position state with detected order IDs
                if existing_orders['spot_order_id'] and not position_state.spot_stop_loss_order_id:
                    position_state.spot_stop_loss_order_id = existing_orders['spot_order_id']
                    position_state.spot_stop_loss_price = existing_orders['spot_price']
                
                if existing_orders['perp_order_id'] and not position_state.perp_stop_loss_order_id:
                    position_state.perp_stop_loss_order_id = existing_orders['perp_order_id']
                    position_state.perp_stop_loss_price = existing_orders['perp_price']
                
                # Validate the detected stop-losses
                validation_result = await self.stop_loss_manager.validate_stop_loss_setup(position_state)
                if validation_result.valid:
                    logger.info("✅ Existing stop-losses are valid - preserving them")
                    return True
                else:
                    # Check if it's just a minor price difference within threshold
                    critical_errors = [e for e in validation_result.error_messages if 'CRITICAL' in e or 'Missing' in e]
                    needs_update = validation_result.distance_check.get('needs_update', False)
                    
                    if not critical_errors and not needs_update:
                        # Only warnings within threshold - keep existing stop-losses
                        if validation_result.distance_check.get('warnings'):
                            logger.info(f"ℹ️ Stop-losses have minor differences within threshold: {validation_result.distance_check['warnings']}")
                        return True
                    else:
                        logger.info(f"⚠️ Existing stop-losses need replacement: {validation_result.error_messages}")
                        return False
            
            # If no existing orders detected and position state has order IDs, 
            # they must have been filled or cancelled
            if position_state.spot_stop_loss_order_id or position_state.perp_stop_loss_order_id:
                logger.info("❌ Previously saved stop-losses no longer exist on exchange")
                return False
            
            # No stop-losses exist at all
            logger.debug("No stop-losses detected - need to create new ones")
            return False
            
        except Exception as e:
            logger.debug(f"Error checking stop-loss validity: {e}")
            return False

    async def _cleanup_stuck_orders(self):
        """Clean up any stuck non-stop-loss orders at the start of each cycle.
        
        This ensures:
        1. No capital is locked in unfilled orders
        2. Clean state for rebalancing operations
        3. Only legitimate stop-loss orders remain
        """
        try:
            # Get all open orders
            open_orders = self.exchange.get_open_orders()
            if not open_orders:
                return
            
            # Get position state to understand what's legitimate
            position_state = get_position_status(self.asset)
            has_position = position_state.spot_size > 0 or position_state.perp_size != 0
            
            # Identify known stop-loss order IDs
            known_stop_loss_ids = set()
            if position_state.spot_stop_loss_order_id:
                known_stop_loss_ids.add(str(position_state.spot_stop_loss_order_id))
            if position_state.perp_stop_loss_order_id:
                known_stop_loss_ids.add(str(position_state.perp_stop_loss_order_id))
            
            # Track what we find
            stuck_orders = []
            spot_symbol = helpers.get_spot_symbol(self.asset)
            
            for order in open_orders:
                order_id = str(order.get('oid'))
                coin = order.get('coin')
                side = order.get('side')  # 'A' = sell, 'B' = buy
                reduce_only = order.get('reduceOnly', False)
                size = float(order.get('sz', 0))
                price = float(order.get('limitPx', 0))
                
                # Skip if this is a known stop-loss order
                if order_id in known_stop_loss_ids:
                    continue
                
                # Identify stuck orders that shouldn't exist
                is_stuck = False
                order_type = "unknown"
                
                # Check if it's a spot order for our asset
                if coin == spot_symbol:
                    # Spot orders: Could be stuck buy/sell orders
                    if has_position and side == 'A':  # Sell order
                        # Could be a stop-loss we don't know about - check price
                        current_price = helpers.get_current_price(self.asset)
                        if price > current_price * 1.02:  # More than 2% above current price
                            # Likely a stop-loss, don't cancel
                            logger.debug(f"Found potential untracked spot stop-loss: {order_id} @ ${price:.4f}")
                        else:
                            # Too close to current price, probably stuck order
                            is_stuck = True
                            order_type = "spot sell"
                    elif side == 'B':  # Buy order
                        # Buy orders shouldn't exist when we have a position
                        is_stuck = True
                        order_type = "spot buy"
                
                # Check if it's a perp order for our asset
                elif coin == self.asset and not reduce_only:
                    # Non-reduce-only perp orders shouldn't exist when balanced
                    is_stuck = True
                    order_type = f"perp {'sell' if side == 'A' else 'buy'}"
                
                if is_stuck:
                    stuck_orders.append({
                        'id': order_id,
                        'type': order_type,
                        'coin': coin,
                        'size': size,
                        'price': price,
                        'value': size * price
                    })
            
            # Cancel stuck orders
            if stuck_orders:
                logger.warning(f"🧹 Found {len(stuck_orders)} stuck orders to clean up")
                
                for stuck_order in stuck_orders:
                    try:
                        success = self.exchange.cancel_order(stuck_order['id'])
                        if success:
                            logger.info(
                                f"✅ Cancelled stuck {stuck_order['type']} order: "
                                f"{stuck_order['size']:.4f} {stuck_order['coin']} @ ${stuck_order['price']:.4f} "
                                f"(${stuck_order['value']:.2f})"
                            )
                        else:
                            logger.error(f"❌ Failed to cancel stuck order {stuck_order['id']}")
                    except Exception as e:
                        logger.error(f"Error cancelling stuck order {stuck_order['id']}: {e}")
                
                # Send notification about cleanup
                if self.telegram:
                    total_value = sum(o['value'] for o in stuck_orders)
                    await self.telegram.send_message(
                        f"🧹 **Order Cleanup - {self.asset}**\n"
                        f"Cancelled {len(stuck_orders)} stuck orders\n"
                        f"Total value freed: ${total_value:.2f}\n"
                        f"Capital now available for trading"
                    )
                    
        except Exception as e:
            logger.error(f"Error during order cleanup: {e}")
            # Non-critical error - continue with cycle

    async def _detect_existing_stop_loss_orders(self) -> dict:
        """Detect existing stop-loss orders on the exchange."""
        result = {
            'spot_order_id': None,
            'perp_order_id': None, 
            'spot_price': None,
            'perp_price': None
        }
        
        try:
            # Check open orders for spot stop-loss (limit sell orders)
            open_orders = self.exchange.get_open_orders()
            spot_symbol = helpers.get_spot_symbol(self.asset)
            
            for order in open_orders:
                coin = order.get('coin')
                side = order.get('side')
                
                # Look for spot sell orders that could be stop-losses
                if coin == spot_symbol and side == 'A':  # A = sell
                    result['spot_order_id'] = str(order.get('oid'))
                    result['spot_price'] = float(order.get('limitPx', 0))
                    logger.debug(f"Found potential spot stop-loss: ID={result['spot_order_id']}, price=${result['spot_price']}")
                    break
            
            # Check trigger orders for perp stop-losses
            trigger_orders = self.exchange.get_trigger_orders(self.asset)
            for order in trigger_orders:
                # Look for reduce-only stop-loss orders
                if order.get('reduceOnly') and order.get('coin') == self.asset:
                    result['perp_order_id'] = str(order.get('oid'))
                    result['perp_price'] = float(order.get('triggerPx', 0))
                    logger.debug(f"Found potential perp stop-loss: ID={result['perp_order_id']}, trigger=${result['perp_price']}")
                    break
            
            # Also check open orders for perp reduce-only orders (might be stop-losses)
            for order in open_orders:
                coin = order.get('coin')
                reduce_only = order.get('reduceOnly', False)
                
                if coin == self.asset and reduce_only:
                    # This could be a perp stop-loss
                    if not result['perp_order_id']:  # Only if we didn't find a trigger order
                        result['perp_order_id'] = str(order.get('oid'))
                        result['perp_price'] = float(order.get('limitPx', 0))
                        logger.debug(f"Found potential perp stop-loss (limit order): ID={result['perp_order_id']}, price=${result['perp_price']}")
            
        except Exception as e:
            logger.debug(f"Error detecting existing orders: {e}")
        
        return result


    async def _validate_stop_loss_setup(self, position_state: PositionState):
        """Validate stop-loss setup for correctness (amount, distance)."""
        try:
            validation_result = await self.stop_loss_manager.validate_stop_loss_setup(position_state)
            
            if validation_result.valid:
                logger.debug("✅ Stop-loss validation passed")
            else:
                warning_msg = f"Stop-loss validation issues: {', '.join(validation_result.error_messages)}"
                logger.warning(f"⚠️ {warning_msg}")
                
                # Send notification for validation issues (non-critical)
                await self.telegram.send_message(f"⚠️ Stop-loss validation warning for {self.asset}: {warning_msg}")
                
        except Exception as e:
            logger.error(f"❌ Stop-loss validation error: {e}")

    def stop(self):
        """Gracefully stop the bot."""
        logger.info("Bot stop requested")
        self.running = False


async def main():
    """Main entry point for the funding arbitrage bot."""

    parser = argparse.ArgumentParser(description="Funding Arbitrage Bot")
    parser.add_argument("--asset", required=True, help="Trading asset (e.g., HYPE)")
    parser.add_argument("--config", default="config", help="Config directory path")
    args = parser.parse_args()

    # Initialize and run bot
    bot = FundingArbitrageBot(args.asset, args.config)

    # Handle graceful shutdown
    def signal_handler(sig, frame):  # pylint: disable=unused-argument
        logger.info("Shutdown signal received")
        bot.stop()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    try:
        await bot.initialize()
        await bot.run()
    except KeyboardInterrupt:
        logger.info("Bot interrupted by user")
    except Exception as e:
        logger.critical(f"Bot startup failed: {e}")
        # Try to send critical failure notification if possible
        try:
            from src.utils.telegram import TelegramNotifier
            from src.utils.config import ConfigManager
            config = ConfigManager()
            notification_level = config.get_value('telegram.notification_level', 'all')
            rate_limit_seconds = config.get_value('telegram.rate_limit_seconds', 2)
            telegram = TelegramNotifier(notification_level=notification_level, rate_limit_seconds=rate_limit_seconds)
            if telegram.enabled:
                await telegram.send_message(
                    f"🚨 **CRITICAL STARTUP FAILURE**\n"
                    f"❌ Bot failed to start: {str(e)}\n"
                    f"🔧 Manual intervention required"
                )
        except:
            pass  # Don't fail on notification failure during startup failure
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())