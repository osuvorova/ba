"""
Intelligent Position Rebalancing System (Level 3)

Implements the unified delta-neutral rebalancing system per REBALANCING_SPEC.md:
- Liquidation-distance based decision matrix
- Smart delta correction integrated
- Capital-efficiency optimization with 20% target
- Timer-based opportunistic increases
- New deposit immediate deployment

Replaces old deleveraging, delta correction, and time-based rebalancing with unified system.
"""

import time
import asyncio
from typing import Optional, Dict, Any, Tuple, List
from dataclasses import dataclass

from src.utils.logger import get_logger
from src.atomic import helpers
from src.models.atomic_models import PositionState, TransferPlan, OrderParams, DeltaMetrics
from src.positions.lifecycle import get_position_status

logger = get_logger(__name__)


def calculate_delta_metrics(asset: str, threshold_pct: float = 0.1) -> DeltaMetrics:
    """
    Calculate comprehensive delta neutrality metrics for an asset.

    Args:
        asset: Trading asset (e.g., "HYPE")
        threshold_pct: Delta neutrality threshold percentage (default 0.1%)

    Returns:
        DeltaMetrics with delta analysis
    """
    try:
        position_state = get_position_status(asset)

        # Calculate delta metrics
        spot_value_usd = position_state.spot_value_usd
        perp_value_usd = position_state.perp_value_usd

        # Log position values for debugging
        logger.debug(f"Position values for {asset}: Spot=${spot_value_usd:.2f}, Perp=${perp_value_usd:.2f}")

        # Delta = |spot_value - perp_value|
        delta_abs = abs(spot_value_usd - perp_value_usd)

        # Delta percentage = delta / max(spot, perp) * 100
        max_position_value = max(spot_value_usd, perp_value_usd, 1)  # Prevent division by zero
        delta_pct = (delta_abs / max_position_value) * 100

        # Check if neutral within configured threshold
        is_neutral = delta_pct <= threshold_pct
        requires_correction = delta_pct > threshold_pct

        logger.debug(f"Delta metrics for {asset}: {delta_pct:.3f}% (threshold: {threshold_pct}%)")

        return DeltaMetrics(
            asset=asset,
            spot_value_usd=spot_value_usd,
            perp_value_usd=perp_value_usd,
            delta_abs=delta_abs,
            delta_pct=delta_pct,
            is_neutral=is_neutral,
            threshold_pct=threshold_pct,
            requires_correction=requires_correction
        )

    except Exception as e:
        logger.error(f"Failed to calculate delta metrics for {asset}: {e}")
        # Return safe default for error cases
        return DeltaMetrics(
            asset=asset,
            spot_value_usd=0.0,
            perp_value_usd=0.0,
            delta_abs=0.0,
            delta_pct=0.0,
            is_neutral=True,
            requires_correction=False
        )


def check_delta_neutrality(asset: str, threshold_pct: float = 0.1) -> Tuple[bool, DeltaMetrics]:
    """
    Check if current position is delta neutral.

    Args:
        asset: Trading asset (e.g., "HYPE")
        threshold_pct: Delta neutrality threshold percentage (default 0.1%)

    Returns:
        Tuple of (is_neutral: bool, metrics: DeltaMetrics)
    """
    try:
        metrics = calculate_delta_metrics(asset, threshold_pct)

        if metrics.requires_correction:
            logger.debug(f"Delta imbalance detected for {asset}: {metrics.delta_pct:.3f}% (threshold: {metrics.threshold_pct}%)")

        return metrics.is_neutral, metrics

    except Exception as e:
        logger.error(f"Failed to check delta neutrality for {asset}: {e}")
        return True, calculate_delta_metrics(asset, threshold_pct)  # Assume neutral on error


@dataclass
class RebalanceDecision:
    """Decision from the unified rebalancing decision matrix."""
    action: str  # "INCREASE" or "DECREASE"
    trigger: str  # "DANGER", "OPPORTUNITY", "TIMER", "DEPOSIT", "DELTA_CORRECTION", "INITIAL_ENTRY"
    target_liquidation_pct: float  # Always 20.0 per spec
    current_liquidation_pct: float
    target_position_usd: float
    current_position_usd: float
    position_change_usd: float
    reset_timer: bool
    delta_correction_needed: bool = False
    delta_imbalance_usd: float = 0.0
    reasoning: str = ""  # Optional explanation of the decision


@dataclass
class RebalanceResult:
    """Result of rebalancing execution."""
    success: bool
    decision: RebalanceDecision
    final_position_state: Optional[PositionState] = None
    final_liquidation_pct: Optional[float] = None
    final_delta_pct: Optional[float] = None
    operation_time_ms: Optional[float] = None
    error: Optional[str] = None


class RebalanceManager:
    """
    Unified intelligent rebalancing manager implementing REBALANCING_SPEC.md decision matrix.

    Simplified Decision Matrix:
    | Condition | Action | Timer | Notes |
    |-----------|---------|-------|-------|
    | Liquidation ≤ 25% | Decrease to target | Reset | Emergency safety |
    | Delta imbalance | Both shoulders → optimal position | Continue | Smart unified correction |
    | Liquidation > 45% | Increase to target | Reset | Opportunity trigger |
    | New deposit > $24 | Increase by deposit amount | No Reset | Optimal deployment |
    | Liquidation > 35% + Timer expired | Increase to target | Reset | Timer-based |
    | Otherwise | No action | Continue | Monitor and wait |
    """

    def __init__(self, asset: str, config_manager, telegram=None):
        self.asset = asset
        self.config = config_manager
        self.telegram = telegram
        self.logger = get_logger(f"{__name__}.{asset}")

        # Load configuration
        self.danger_threshold = self.config.get_value('intelligent_rebalancing.liquidation_danger_threshold', 15.0)
        self.target_liquidation = self.config.get_value('intelligent_rebalancing.liquidation_target', 20.0)
        self.opportunity_threshold = self.config.get_value('intelligent_rebalancing.liquidation_opportunity_threshold', 25.0)
        self.cooldown_hours = self.config.get_value('intelligent_rebalancing.timer_cooldown_hours', 48.0)
        self.min_deposit_usd = self.config.get_value('intelligent_rebalancing.min_deposit_immediate_usd', 100.0)
        self.min_rebalance_usd = self.config.get_value('intelligent_rebalancing.min_rebalance_usd', 20.0)
        self.leverage = self.config.get_value('trading.leverage', 3.0)
        self.delta_threshold_pct = self.config.get_value('risk.delta_threshold_pct', 0.1)
        self.max_slippage_pct = self.config.get_value('orders.max_slippage_pct', 0.01)
        self.min_order_usd = self.config.get_value('orders.min_order_usd', 10.0)

        # State tracking (will be persisted via bot's state manager)
        self.last_increase_time = 0
        self.last_account_equity = 0

        self.logger.info(
            f"Initialized RebalanceManager for {asset} - "
            f"danger:{self.danger_threshold}% target:{self.target_liquidation}% "
            f"opportunity:{self.opportunity_threshold}% leverage:{self.leverage}x "
            f"min_order:${self.min_order_usd}"
        )

    def load_state(self, state_data: Dict[str, Any]):
        """Load persisted state from bot's state manager."""
        # Support both nested (from bot's state manager) and direct (from get_state) formats
        if 'intelligent_rebalancing' in state_data:
            rebalancing_state = state_data['intelligent_rebalancing']
        else:
            rebalancing_state = state_data

        self.last_increase_time = rebalancing_state.get('last_increase_timestamp', 0)
        self.last_account_equity = rebalancing_state.get('last_account_equity', 0)

        # Initialize last_account_equity if not set
        if self.last_account_equity == 0:
            try:
                self.last_account_equity = helpers.get_account_equity()
            except Exception as e:
                self.logger.warning(f"Failed to initialize account equity: {e}")
                self.last_account_equity = 0

    def get_state(self) -> Dict[str, Any]:
        """Get current state for persistence."""
        return {
            'last_increase_timestamp': self.last_increase_time,
            'last_account_equity': self.last_account_equity,
            'last_check_time': time.time()
        }

    def check_rebalance_needed(self) -> Optional[RebalanceDecision]:
        """
        Unified decision matrix that handles BOTH intelligent rebalancing AND smart delta correction.

        Returns:
            RebalanceDecision if action needed, None otherwise
        """
        try:
            # Step 1: Get current state
            position_state = get_position_status(self.asset)

            # Handle position opening when no meaningful position exists (ignore dust positions under $1)
            min_position_threshold = self.config.get_value('intelligent_rebalancing.min_position_threshold_usd', 1.0)
            spot_value_meaningful = abs(position_state.spot_value_usd) >= min_position_threshold
            perp_value_meaningful = abs(position_state.perp_value_usd) >= min_position_threshold

            # Only trigger position opening if BOTH sides are below threshold (true zero position)
            if not spot_value_meaningful and not perp_value_meaningful:
                self.logger.debug(f"No meaningful positions (spot: ${position_state.spot_value_usd:.2f}, perp: ${position_state.perp_value_usd:.2f} < ${min_position_threshold})")
                return self._check_position_opening_opportunity()

            # If we have meaningful positions on one or both sides, proceed with normal rebalancing logic

            # Get delta neutrality status
            is_neutral, delta_metrics = check_delta_neutrality(self.asset, self.delta_threshold_pct)

            # Get current liquidation distance
            liquidation_info = helpers.get_liquidation_info(self.asset)
            current_distance = liquidation_info.distance_pct

            self.logger.debug(
                f"Checking rebalance for {self.asset}: "
                f"liquidation={current_distance:.1f}%, delta_neutral={is_neutral}, "
                f"delta_pct={delta_metrics.delta_pct:.3f}%"
            )

            # Step 2: Calculate unified target considering both delta and liquidation
            target_position_usd = self._calculate_unified_target(
                position_state, delta_metrics, current_distance
            )

            # Calculate position change for both delta correction and standard rebalancing
            if not is_neutral:
                # For delta correction: both shoulders go to target (calculate total change needed)
                current_total_usd = position_state.spot_value_usd + position_state.perp_value_usd
                target_total_usd = target_position_usd * 2  # Both shoulders at target
                position_change_usd = target_total_usd - current_total_usd
                current_position_usd = current_total_usd / 2  # Average for reporting

                self.logger.info(
                    f"Delta correction: current_total=${current_total_usd:.2f}, target_total=${target_total_usd:.2f}, "
                    f"change=${position_change_usd:.2f} (both shoulders → ${target_position_usd:.2f})"
                )
            else:
                # For standard rebalancing: compare max position values
                current_position_usd = max(position_state.spot_value_usd, position_state.perp_value_usd)
                position_change_usd = target_position_usd - current_position_usd

                self.logger.debug(f"Standard rebalancing: current=${current_position_usd:.2f}, target=${target_position_usd:.2f}, change=${position_change_usd:.2f}")

            # Skip if target change is too small
            if abs(position_change_usd) < self.min_rebalance_usd:
                self.logger.debug(f"Position change ${abs(position_change_usd):.2f} below minimum ${self.min_rebalance_usd}")
                return None

            self.logger.debug(f"Position change ${abs(position_change_usd):.2f} meets minimum ${self.min_rebalance_usd}, proceeding with decision logic")

            # Step 3: Determine trigger and action based on unified logic

            # PRIORITY 1: DANGER - Liquidation ≤ 15%
            if current_distance <= self.danger_threshold:
                return self._create_decision(
                    action="DECREASE",
                    trigger="DANGER",
                    target_position_usd=target_position_usd,
                    current_position_usd=current_position_usd,
                    current_distance=current_distance,
                    delta_metrics=delta_metrics,
                    reset_timer=True  # Reset timer on decrease
                )

            # PRIORITY 2: DELTA IMBALANCE (unified correction)
            if not is_neutral:
                action = "INCREASE" if position_change_usd > 0 else "DECREASE"
                return self._create_decision(
                    action=action,
                    trigger="DELTA_CORRECTION",
                    target_position_usd=target_position_usd,
                    current_position_usd=current_position_usd,
                    current_distance=current_distance,
                    delta_metrics=delta_metrics,
                    reset_timer=action == "DECREASE"  # Only reset timer on decreases
                )

            # PRIORITY 3: OPPORTUNITY - Liquidation > 45%
            if current_distance > self.opportunity_threshold:
                return self._create_decision(
                    action="INCREASE",
                    trigger="OPPORTUNITY",
                    target_position_usd=target_position_usd,
                    current_position_usd=current_position_usd,
                    current_distance=current_distance,
                    delta_metrics=delta_metrics,
                    reset_timer=True
                )

            # PRIORITY 4: NEW DEPOSIT - Check for significant equity increase
            new_deposit_amount = self._detect_new_deposit()
            if new_deposit_amount >= self.min_deposit_usd:
                self.logger.info(f"New deposit detected: ${new_deposit_amount:.2f}")

                # OPTIMIZATION: Instead of rebalancing to new target (which would reset timer),
                # increase position by EXACTLY the deposit amount to maintain current liquidation distance
                current_position_value = max(position_state.spot_value_usd, position_state.perp_value_usd)
                deposit_target_position = current_position_value + new_deposit_amount

                self.logger.info(
                    f"Deposit-optimized increase: ${current_position_value:.2f} → ${deposit_target_position:.2f} "
                    f"(+${new_deposit_amount:.2f} exact deposit amount)"
                )

                return self._create_decision(
                    action="INCREASE",
                    trigger="DEPOSIT",
                    target_position_usd=deposit_target_position,  # Exact deposit amount increase
                    current_position_usd=current_position_value,
                    current_distance=current_distance,
                    delta_metrics=delta_metrics,
                    reset_timer=False  # CRITICAL: Don't reset timer for deposits
                )

            # PRIORITY 5: TIMER - Liquidation > 35% + Timer expired
            self.logger.debug(f"Timer check: liquidation={current_distance:.1f}% > target={self.target_liquidation}% = {current_distance > self.target_liquidation}, timer_expired={self._timer_expired()} ({self._hours_since_last_increase():.1f}h)")

            if current_distance > self.target_liquidation and self._timer_expired():
                # CRITICAL FIX: Ensure individual orders will be viable before triggering timer rebalance
                if self._would_orders_be_viable(target_position_usd, current_position_usd):
                    self.logger.info(f"Timer expired ({self._hours_since_last_increase():.1f}h) - orders viable")
                    return self._create_decision(
                        action="INCREASE",
                        trigger="TIMER",
                        target_position_usd=target_position_usd,
                        current_position_usd=current_position_usd,
                        current_distance=current_distance,
                        delta_metrics=delta_metrics,
                        reset_timer=True
                    )
                else:
                    self.logger.info(f"Timer expired ({self._hours_since_last_increase():.1f}h) but individual orders would be below minimum - skipping")
                    return None

            # OTHERWISE: No action needed
            self.logger.debug(
                f"No rebalancing needed: liquidation={current_distance:.1f}%, "
                f"timer={self._hours_since_last_increase():.1f}h, delta_neutral={is_neutral}"
            )
            return None

        except Exception as e:
            self.logger.error(f"Failed to check rebalance needed for {self.asset}: {e}")
            return None

    def _calculate_unified_target(self, position_state: PositionState, delta_metrics, current_distance: float) -> float:
        """
        Calculate optimal target position using the core principle:
        1. Calculate optimal position (considering liquidation safety)
        2. For delta imbalance: both shoulders go to optimal position
        3. For balanced positions: standard rebalancing to optimal position
        """
        try:
            # Always calculate optimal position first (this handles liquidation safety)
            optimal_position_usd = self.calculate_target_position_for_liquidation(self.target_liquidation)
            self.logger.debug(f"Optimal position calculation: {self.target_liquidation}% → ${optimal_position_usd:.2f}")

            if delta_metrics.is_neutral:
                # Standard rebalancing to optimal position
                self.logger.debug(f"Position balanced, target: ${optimal_position_usd:.2f}")
                return optimal_position_usd
            else:
                # Delta imbalanced: both shoulders go to optimal position (fixes delta + achieves target liquidation)
                current_spot_usd = position_state.spot_value_usd
                current_perp_usd = position_state.perp_value_usd
                self.logger.info(
                    f"Delta correction: Both shoulders → ${optimal_position_usd:.2f} "
                    f"(from spot=${current_spot_usd:.2f}, perp=${current_perp_usd:.2f})"
                )
                return optimal_position_usd

        except Exception as e:
            self.logger.error(f"Failed to calculate unified target: {e}")
            return 0.0
    def calculate_target_position_for_liquidation(self, target_liquidation_pct: float) -> float:
        """
        Calculate target position size using Hyperliquid's EXACT liquidation formula.

        Complete algorithm based on HL docs for cross-margin delta-neutral positions.
        Core formula: Q = (F + D) / (P * (1 + l) * (1 + r))

        Where:
        - F = total funds across spot+perps
        - P = current price
        - r = target liquidation distance (decimal)
        - l = maintenance margin rate (1/maintenance_leverage)
        - D = maintenance margin deduction (usually 0 for single-tier)
        """
        try:
            # Get current market data
            current_price = helpers.get_current_price(self.asset)
            account_equity = helpers.get_account_equity()

            self.logger.debug(f"Hyperliquid algorithm: account_equity=${account_equity:.2f}, "
                            f"price=${current_price:.3f}, target_liquidation_distance={target_liquidation_pct}%")

            from src.utils.config import ConfigManager
            config = ConfigManager(self.asset)
            trading_leverage = config.get_value('trading.leverage', 3)
            # Get max leverage from API (dynamic, can change over time)
            max_leverage = helpers.get_max_leverage(self.asset)

            # Convert target to decimal
            r = target_liquidation_pct / 100.0

            # STEP 1: Calculate maintenance parameters
            # For single-tier assets: maintenance_leverage = 2 * max_leverage
            maintenance_leverage = 2 * max_leverage  # 20x for HYPE (10x max)
            l = 1.0 / maintenance_leverage  # 0.05 for HYPE
            D = 0.0  # No deduction for single-tier

            self.logger.debug(f"Maintenance params: max_leverage={max_leverage}x, "
                            f"maintenance_leverage={maintenance_leverage}x, l={l:.4f}, D=${D:.2f}")

            # STEP 2: Core HL formula for target position in COINS
            # Q = (F + D) / (P * (1 + l) * (1 + r))
            F = account_equity
            P = current_price

            Q_target_coins = (F + D) / (P * (1.0 + l) * (1.0 + r))
            target_position_usd = P * Q_target_coins  # Convert to USD

            self.logger.debug(f"Core calculation: Q={(F + D):.2f} / ({P:.3f} * {1+l:.3f} * {1+r:.2f})")
            self.logger.debug(f"Target: {Q_target_coins:.4f} coins = ${target_position_usd:.2f} USD")

            # STEP 3: Check leverage constraints
            # Ensure perps equity after sizing >= initial margin needed
            # leverage_cap_Q = F / (P * (1 + 1/L_user))
            leverage_cap_coins = F / (P * (1.0 + 1.0/trading_leverage))
            leverage_cap_usd = P * leverage_cap_coins

            is_leverage_limited = Q_target_coins > leverage_cap_coins
            Q_final_coins = min(Q_target_coins, leverage_cap_coins)
            final_position_usd = P * Q_final_coins

            self.logger.debug(f"Leverage check: cap={leverage_cap_coins:.4f} coins (${leverage_cap_usd:.2f})")
            self.logger.debug(f"Final: {Q_final_coins:.4f} coins = ${final_position_usd:.2f}")
            self.logger.debug(f"Limited by leverage: {'Yes' if is_leverage_limited else 'No'}")

            # STEP 4: Verify liquidation distance
            perps_equity_after = F - final_position_usd
            maintenance_required = l * final_position_usd - D

            # HL liquidation formula verification: liq = P + (A - maintenance) / (Q * (1 + l))
            expected_liq_price = P + (perps_equity_after - maintenance_required) / (Q_final_coins * (1.0 + l))
            expected_liq_distance = (expected_liq_price / P - 1.0) * 100

            self.logger.debug(f"Verification:")
            self.logger.debug(f"  Perps equity after: ${perps_equity_after:.2f}")
            self.logger.debug(f"  Maintenance required: ${maintenance_required:.2f}")
            self.logger.debug(f"  Expected liq price: ${expected_liq_price:.3f}")
            self.logger.debug(f"  Expected liq distance: {expected_liq_distance:.1f}% (target: {target_liquidation_pct}%)")

            # Check if target achieved
            distance_error = abs(expected_liq_distance - target_liquidation_pct)
            if distance_error < 0.1:
                self.logger.debug(f"✅ Target liquidation distance achieved!")
            else:
                self.logger.debug(f"⚠️ Distance error: {distance_error:.2f}%")

            # STEP 5: Sanity checks
            min_reasonable_position = self.config.get_value('orders.min_order_usd', 10.0)
            if final_position_usd < min_reasonable_position:
                self.logger.warning(f"Position ${final_position_usd:.2f} too small, setting to ${min_reasonable_position:.2f}")
                final_position_usd = min_reasonable_position

            if final_position_usd > account_equity * 0.95:
                self.logger.warning(f"Position ${final_position_usd:.2f} too large, capping at 95% of equity")
                final_position_usd = account_equity * 0.95

            return final_position_usd

        except Exception as e:
            self.logger.error(f"Failed to calculate target position with HL algorithm: {e}")
            # Fallback: simple calculation
            fallback = helpers.get_account_equity() * 0.7
            self.logger.info(f"Using fallback position: ${fallback:.2f}")
            return fallback

    def _create_decision(
        self,
        action: str,
        trigger: str,
        target_position_usd: float,
        current_position_usd: float,
        current_distance: float,
        delta_metrics,
        reset_timer: bool
    ) -> RebalanceDecision:
        """Create a rebalance decision with all required information."""
        position_change_usd = target_position_usd - current_position_usd

        # Calculate what liquidation distance the target position would achieve
        # Using proportional relationship: larger position = smaller liquidation distance
        if current_position_usd > 0 and target_position_usd > 0:
            # Proportional calculation: target_liq = current_liq * (current_pos / target_pos)
            target_liquidation_pct = current_distance * (current_position_usd / target_position_usd)
        else:
            # Fallback to configured target if no meaningful current position
            target_liquidation_pct = self.target_liquidation

        self.logger.info(
            f"Rebalance decision: {trigger} - {action} "
            f"${abs(position_change_usd):.2f} "
            f"(${current_position_usd:.2f} → ${target_position_usd:.2f}) "
            f"Liquidation: {current_distance:.1f}% → {target_liquidation_pct:.1f}%"
        )

        return RebalanceDecision(
            action=action,
            trigger=trigger,
            target_liquidation_pct=target_liquidation_pct,
            current_liquidation_pct=current_distance,
            target_position_usd=target_position_usd,
            current_position_usd=current_position_usd,
            position_change_usd=position_change_usd,
            reset_timer=reset_timer,
            delta_correction_needed=not delta_metrics.is_neutral,
            delta_imbalance_usd=delta_metrics.delta_abs
        )

    def _detect_new_deposit(self) -> float:
        """Detect if new funds have been deposited since last check."""
        try:
            current_equity = helpers.get_account_equity()

            if self.last_account_equity == 0:
                # First time - initialize and return 0 (no deposit detected)
                self.last_account_equity = current_equity
                return 0.0

            # Check if equity increased significantly (more than could be from normal PnL)
            equity_increase = current_equity - self.last_account_equity

            # Update for next check
            self.last_account_equity = current_equity

            if equity_increase >= self.min_deposit_usd:
                self.logger.info(f"Deposit detected: equity increased by ${equity_increase:.2f}")
                return equity_increase

            return 0.0

        except Exception as e:
            self.logger.error(f"Failed to detect new deposit: {e}")
            return 0.0

    def _timer_expired(self) -> bool:
        """Check if cooldown timer has expired."""
        hours_elapsed = self._hours_since_last_increase()
        return hours_elapsed >= self.cooldown_hours

    def _would_orders_be_viable(self, target_position_usd: float, current_position_usd: float) -> bool:
        """Check if individual spot/perp orders would meet minimum size requirements after margin constraints."""
        try:
            from src.positions import get_position_status
            from src.atomic import helpers
            
            position_state = get_position_status(self.asset)
            current_price = helpers.get_current_price(self.asset)
            
            # Calculate initial target (same logic as execution phase)
            target_tokens_per_shoulder = target_position_usd / current_price
            current_spot_tokens = position_state.spot_size
            current_perp_tokens = abs(position_state.perp_size)
            
            # CRITICAL: Apply the SAME margin validation as execution phase
            max_feasible_tokens = target_tokens_per_shoulder
            
            # Check spot margin constraints (same logic as lines 666-679 in execution)
            spot_change = target_tokens_per_shoulder - current_spot_tokens
            if spot_change > 0:  # Buying HYPE with USDC
                usdc_available = helpers.get_spot_available_balance("USDC")
                usdc_needed = spot_change * current_price
                if usdc_needed > usdc_available:
                    max_spot_tokens = usdc_available / current_price
                    max_feasible_tokens = min(max_feasible_tokens, current_spot_tokens + max_spot_tokens)
            elif spot_change < 0:  # Selling HYPE for USDC  
                hype_available = helpers.get_spot_available_balance(self.asset)
                hype_needed = abs(spot_change)
                if hype_needed > hype_available:
                    max_feasible_tokens = min(max_feasible_tokens, current_spot_tokens - hype_available)
            
            # Check perp margin constraints (same logic as lines 681-686 in execution)
            total_equity = helpers.get_account_equity()
            max_position_usd = total_equity * self.leverage * 0.7  # 70% of max leverage capacity
            if target_tokens_per_shoulder * current_price > max_position_usd:
                max_feasible_tokens = min(max_feasible_tokens, max_position_usd / current_price)
            
            # Recalculate changes with margin-constrained values (same logic as lines 691-694)
            margin_constrained_spot_change = max_feasible_tokens - current_spot_tokens
            margin_constrained_perp_change = max_feasible_tokens - current_perp_tokens
            
            margin_constrained_spot_change_usd = abs(margin_constrained_spot_change) * current_price
            margin_constrained_perp_change_usd = abs(margin_constrained_perp_change) * current_price
            
            # Check if MARGIN-CONSTRAINED orders meet minimum size
            viable = (margin_constrained_spot_change_usd >= self.min_order_usd and 
                     margin_constrained_perp_change_usd >= self.min_order_usd)
            
            if not viable:
                self.logger.debug(
                    f"Orders not viable after margin constraints: "
                    f"spot ${margin_constrained_spot_change_usd:.2f}, "
                    f"perp ${margin_constrained_perp_change_usd:.2f} "
                    f"(min ${self.min_order_usd:.2f})"
                )
            
            return viable
            
        except Exception as e:
            self.logger.error(f"Failed to validate order viability: {e}")
            return False

    def _hours_since_last_increase(self) -> float:
        """Get hours since last increase operation."""
        if self.last_increase_time == 0:
            return float('inf')  # Never increased before
        return (time.time() - self.last_increase_time) / 3600.0

    def _reset_timer(self):
        """Reset the increase timer (called after any increase operation)."""
        self.last_increase_time = time.time()
        self.logger.debug("Increase timer reset")

    async def execute_rebalance(self, decision: RebalanceDecision) -> RebalanceResult:
        """
        Execute rebalancing decision using existing atomic operations.

        Follows spec execution flow:
        Phase 1: UNIFIED CALCULATE - done in check_rebalance_needed()
        Phase 2: TRANSFER - use existing transfer logic
        Phase 3: ATOMIC EXECUTE - use existing coordinated orders
        Phase 4: VERIFY & LOG - confirm targets achieved
        """
        start_time = time.time() * 1000

        try:
            # STALENESS VALIDATION: Check if decision is still valid
            current_price = helpers.get_current_price(self.asset)
            current_account_equity = helpers.get_account_equity()
            position_state = get_position_status(self.asset)

            # Recalculate current liquidation distance to check for significant drift
            current_position_usd = max(position_state.spot_value_usd, position_state.perp_value_usd)
            if current_position_usd > 0:
                current_liquidation_info = helpers.get_liquidation_info(self.asset)
                current_distance = current_liquidation_info.distance_pct
                # Allow 5% drift in liquidation distance (e.g., 25% -> 20% or 30% is acceptable)
                distance_drift = abs(current_distance - decision.current_liquidation_pct)
                if distance_drift > 5.0:
                    self.logger.warning(
                        f"Decision staleness detected: liquidation distance changed from "
                        f"{decision.current_liquidation_pct:.1f}% to {current_distance:.1f}% "
                        f"(drift: {distance_drift:.1f}%)"
                    )
                    return RebalanceResult(
                        success=False,
                        decision=decision,
                        operation_time_ms=(time.time() * 1000) - start_time,
                        error=f"Decision stale: liquidation distance drifted {distance_drift:.1f}% (threshold: 5.0%)"
                    )

            self.logger.info(
                f"Executing {decision.action} rebalance for {self.asset}: "
                f"{decision.trigger} trigger, ${abs(decision.position_change_usd):.2f} change"
            )

            # Calculate position adjustments (price and position_state already fetched for staleness check)

            # Use position state from staleness validation
            current_spot_tokens = position_state.spot_size
            current_perp_tokens = abs(position_state.perp_size)  # perp_size is negative for shorts

            # For delta-neutral rebalancing, calculate the change needed to maintain neutrality
            # Both shoulders should have equal token sizes for delta neutrality
            target_tokens_per_shoulder = decision.target_position_usd / current_price
            
            # Calculate required changes for each shoulder to reach equal sizes
            spot_change = target_tokens_per_shoulder - current_spot_tokens
            perp_change = target_tokens_per_shoulder - current_perp_tokens

            # Calculate USD values for order size checks
            spot_change_usd = abs(spot_change) * current_price
            perp_change_usd = abs(perp_change) * current_price

            self.logger.debug(
                f"Position adjustments: spot {current_spot_tokens:.4f} → {target_tokens_per_shoulder:.4f} "
                f"(${spot_change_usd:.2f}), perp {current_perp_tokens:.4f} → {target_tokens_per_shoulder:.4f} "
                f"(${perp_change_usd:.2f})"
            )

            # Phase 2: TRANSFER - Calculate and execute wallet transfers based on optimal sizes
            spot_increase_usd = spot_change * current_price if spot_change > 0 else 0
            perp_increase_usd = perp_change * current_price if perp_change > 0 else 0

            self.logger.debug(f"Transfer calculation: spot_change={spot_change:.4f}, perp_change={perp_change:.4f}")
            self.logger.debug(f"Transfer calculation: spot_increase_usd=${spot_increase_usd:.2f}, perp_increase_usd=${perp_increase_usd:.2f}")

            transfer_plan = self._calculate_transfers_needed(spot_increase_usd, perp_increase_usd)

            if transfer_plan:
                from src.atomic import transfers
                self.logger.info(f"Executing {len(transfer_plan)} wallet transfers")
                transfer_results = transfers.execute_transfer_sequence(transfer_plan)

                # Check transfer success
                failed_transfers = [t for t in transfer_results if not t.success]
                if failed_transfers:
                    return RebalanceResult(
                        success=False,
                        decision=decision,
                        operation_time_ms=(time.time() * 1000) - start_time,
                        error=f"Transfer failures: {[t.error for t in failed_transfers]}"
                    )

            # Phase 3: MARGIN VALIDATION - Validate feasibility after transfers
            # Check actual available balances to prevent partial fills
            try:
                max_feasible_tokens = target_tokens_per_shoulder

                # Check spot margin constraints
                if spot_change > 0:  # Buying HYPE with USDC
                    usdc_available = helpers.get_spot_available_balance("USDC")
                    usdc_needed = spot_change * current_price
                    if usdc_needed > usdc_available:
                        max_spot_tokens = usdc_available / current_price
                        max_feasible_tokens = min(max_feasible_tokens, current_spot_tokens + max_spot_tokens)
                        self.logger.warning(f"USDC limiting after transfers: need ${usdc_needed:.2f}, have ${usdc_available:.2f}")

                elif spot_change < 0:  # Selling HYPE for USDC
                    hype_available = helpers.get_spot_available_balance(self.asset)
                    hype_needed = abs(spot_change)
                    if hype_needed > hype_available:
                        max_feasible_tokens = min(max_feasible_tokens, current_spot_tokens - hype_available)
                        self.logger.warning(f"HYPE limiting after transfers: need {hype_needed:.4f}, have {hype_available:.4f}")

                # Simple perp margin check - if total position would exceed reasonable size, limit it
                total_equity = helpers.get_account_equity()
                max_position_usd = total_equity * self.leverage * 0.7  # 70% of max leverage capacity
                if target_tokens_per_shoulder * current_price > max_position_usd:
                    max_feasible_tokens = min(max_feasible_tokens, max_position_usd / current_price)
                    self.logger.warning(f"Position size limiting after transfers: ${target_tokens_per_shoulder * current_price:.2f} > ${max_position_usd:.2f}")

                # Apply margin constraints if needed
                if max_feasible_tokens < target_tokens_per_shoulder:
                    self.logger.info(f"Adjusting after transfers: {target_tokens_per_shoulder:.4f} → {max_feasible_tokens:.4f} tokens/shoulder")
                    spot_change = max_feasible_tokens - current_spot_tokens
                    perp_change = max_feasible_tokens - current_perp_tokens
                    spot_change_usd = abs(spot_change) * current_price
                    perp_change_usd = abs(perp_change) * current_price

            except Exception as e:
                self.logger.warning(f"Margin validation after transfers failed: {e}. Proceeding with original sizes.")

            # Phase 4: ATOMIC EXECUTE - Execute coordinated orders  
            from src.atomic import orders

            # Prepare orders for atomic execution (checking min_order_usd)
            spot_order = None
            perp_order = None

            # Calculate limit order prices with slippage
            # For buy orders, add slippage; for sell orders, subtract slippage
            slippage_multiplier = 1 + self.max_slippage_pct / 100.0

            # Check if spot change meets minimum order size
            if spot_change_usd >= self.min_order_usd:
                spot_side = "buy" if spot_change > 0 else "sell"
                spot_price = current_price * slippage_multiplier if spot_side == "buy" else current_price / slippage_multiplier
                spot_order = OrderParams(
                    asset=self.asset,
                    side=spot_side,
                    size=abs(spot_change),
                    price=spot_price
                )
            else:
                self.logger.debug(f"Spot change ${spot_change_usd:.2f} below minimum ${self.min_order_usd}, skipping")

            # Check if perp change meets minimum order size
            if perp_change_usd >= self.min_order_usd:
                perp_side = "sell" if perp_change > 0 else "buy"  # Opposite side for short
                perp_price = current_price * slippage_multiplier if perp_side == "buy" else current_price / slippage_multiplier
                perp_order = OrderParams(
                    asset=self.asset,
                    side=perp_side,
                    size=abs(perp_change),
                    price=perp_price,
                    leverage=int(self.leverage)
                )
            else:
                self.logger.debug(f"Perp change ${perp_change_usd:.2f} below minimum ${self.min_order_usd}, skipping")

            # CRITICAL: For delta-neutral strategy, prevent DANGEROUS asymmetric execution
            # Only block if BOTH sides are significant (>$5) but one is below minimum
            # Allow small delta corrections where one side is tiny (<$5)
            spot_significant = spot_change_usd >= 5.0
            perp_significant = perp_change_usd >= 5.0

            if spot_significant and perp_significant and (not spot_order or not perp_order):
                # Both sides significant but one below minimum = dangerous asymmetric execution
                missing_orders = []
                if not spot_order:
                    missing_orders.append(f"spot ${spot_change_usd:.2f}")
                if not perp_order:
                    missing_orders.append(f"perp ${perp_change_usd:.2f}")

                self.logger.warning(f"Delta-neutral safety: Preventing dangerous asymmetric execution. Below minimum (${self.min_order_usd}): {', '.join(missing_orders)}")
                return RebalanceResult(
                    success=False,
                    decision=decision,
                    operation_time_ms=(time.time() * 1000) - start_time,
                    error=f"Delta-neutral safety: Dangerous asymmetric execution prevented. Below minimum: {', '.join(missing_orders)}"
                )

            # Handle cases where we have at least one valid order
            if not spot_order and not perp_order:
                # Neither side meets minimum - abort
                self.logger.warning(f"Both sides below minimum order size (${self.min_order_usd}), aborting rebalance")
                return RebalanceResult(
                    success=False,
                    decision=decision,
                    operation_time_ms=(time.time() * 1000) - start_time,
                    error=f"Both sides below minimum order size: spot ${spot_change_usd:.2f}, perp ${perp_change_usd:.2f}"
                )

            # Execute coordinated orders if we have both
            if spot_order and perp_order:
                self.logger.info("Executing coordinated spot/perp orders")
                coord_result = orders.create_coordinated_orders(spot_order, perp_order)

                if not coord_result.success:
                    self.logger.warning(f"Coordination reported failure: {coord_result.error}")
                    self.logger.info("Checking final position state regardless of coordination result...")
                    # Don't exit immediately - check if position was actually established

            # Execute single order if only one side needs adjustment
            elif spot_order:
                self.logger.info("Executing spot-only order")
                result = orders.create_spot_order(
                    asset=spot_order.asset,
                    side=spot_order.side,
                    size=spot_order.size,
                    price=spot_order.price
                )
                if not result.success:
                    return RebalanceResult(
                        success=False,
                        decision=decision,
                        operation_time_ms=(time.time() * 1000) - start_time,
                        error=f"Spot order failed: {result.error}"
                    )

            elif perp_order:
                self.logger.info("Executing perp-only order")
                result = orders.create_perp_order(
                    asset=perp_order.asset,
                    side=perp_order.side,
                    size=perp_order.size,
                    price=perp_order.price,
                    leverage=self.leverage
                )
                if not result.success:
                    return RebalanceResult(
                        success=False,
                        decision=decision,
                        operation_time_ms=(time.time() * 1000) - start_time,
                        error=f"Perp order failed: {result.error}"
                    )

            # Phase 4: VERIFY & LOG - Check if targets achieved
            final_position_state = get_position_status(self.asset)
            final_liquidation_info = helpers.get_liquidation_info(self.asset)
            final_liquidation_pct = final_liquidation_info.distance_pct

            # Check delta neutrality
            is_neutral, final_delta_metrics = check_delta_neutrality(self.asset, self.delta_threshold_pct)

            operation_time = (time.time() * 1000) - start_time

            # Reset timer if this was an increase operation
            if decision.reset_timer and decision.action == "INCREASE":
                self._reset_timer()

            # Log results
            self.logger.info(
                f"Rebalancing complete: liquidation {decision.current_liquidation_pct:.1f}% → {final_liquidation_pct:.1f}%, "
                f"delta {final_delta_metrics.delta_pct:.3f}%, time {operation_time:.0f}ms"
            )

            # Send enhanced Telegram notification
            if self.telegram:
                try:
                    await self._send_rebalance_notification(
                        decision, final_liquidation_pct, final_delta_metrics.delta_pct, operation_time
                    )
                except Exception as e:
                    self.logger.warning(f"Failed to send Telegram notification: {e}")

            # Consolidate excess funds to perp wallet for optimal capital efficiency
            try:
                from src.positions.fund_management import consolidate_funds_to_perp
                consolidation_result = consolidate_funds_to_perp(self.asset, telegram=self.telegram)
                if consolidation_result and consolidation_result.success:
                    self.logger.info(f"Post-operation fund consolidation: ${consolidation_result.amount:.2f} moved to perp wallet")
            except Exception as e:
                self.logger.warning(f"Failed to consolidate funds after rebalancing: {e}")

            return RebalanceResult(
                success=True,
                decision=decision,
                final_position_state=final_position_state,
                final_liquidation_pct=final_liquidation_pct,
                final_delta_pct=final_delta_metrics.delta_pct,
                operation_time_ms=operation_time
            )

        except Exception as e:
            operation_time = (time.time() * 1000) - start_time
            self.logger.error(f"Failed to execute rebalance for {self.asset}: {e}")
            
            # Send critical rebalancing failure notification
            if self.telegram:
                try:
                    import asyncio
                    asyncio.create_task(self.telegram.send_message(
                        f"🚨 **REBALANCING FAILED - {self.asset}**\n"
                        f"❌ Error: {str(e)}\n"
                        f"💰 Target: ${decision.position_change_usd:+.2f}\n"
                        f"⚠️ Position may be at risk\n"
                        f"🔧 Manual review recommended",
                        level="critical"
                    ))
                except Exception as notify_error:
                    self.logger.warning(f"Failed to send rebalance failure notification: {notify_error}")
            
            return RebalanceResult(
                success=False,
                decision=decision,
                operation_time_ms=operation_time,
                error=str(e)
            )

    def _calculate_transfers_needed(self, spot_increase_usd: float, perp_increase_usd: float) -> Optional[List[TransferPlan]]:
        """
        Calculate wallet transfers needed for rebalancing.
        Only handles increases - decreases free up capital automatically.
        """
        try:
            # Only need transfers for increases (decreases free up capital)
            if spot_increase_usd <= 0 and perp_increase_usd <= 0:
                return None

            # Get current balances
            spot_balance = helpers.get_spot_available_balance("USDC")
            perp_balance = helpers.get_perp_balance()

            transfers = []

            # For spot increase, need full amount plus fee buffer
            if spot_increase_usd > 0:
                # Add 1% buffer for trading fees
                spot_needed_with_fees = spot_increase_usd * 1.01
                if spot_balance < spot_needed_with_fees:
                    # Need to transfer from perp to spot
                    transfer_amount = spot_needed_with_fees - spot_balance
                    min_transfer = self.config.get_value('intelligent_rebalancing.min_transfer_usd', 0.5)
                    # Ensure perp wallet keeps buffer for fees/slippage (1% of transfer or $1 minimum)
                    perp_buffer = max(transfer_amount * 0.01, 1.0)
                    if transfer_amount > min_transfer and perp_balance >= (transfer_amount + perp_buffer):
                        transfers.append(TransferPlan(
                            from_wallet="perp",
                            to_wallet="spot",
                            amount=transfer_amount,
                            asset="USDC",
                            priority=1,
                            reason=f"Fund spot for {self.asset} rebalancing"
                        ))

            # For perp increase, need margin (position_size / leverage)
            if perp_increase_usd > 0:
                perp_margin_needed = perp_increase_usd / self.leverage
                if perp_balance < perp_margin_needed:
                    # Need to transfer from spot to perp
                    transfer_amount = perp_margin_needed - perp_balance
                    # Make sure spot has enough after its own needs (including fee buffer)
                    spot_reserved = (spot_increase_usd * 1.01) if spot_increase_usd > 0 else 0
                    available_in_spot = spot_balance - spot_reserved
                    min_transfer = self.config.get_value('intelligent_rebalancing.min_transfer_usd', 0.5)
                    if transfer_amount > min_transfer and available_in_spot >= transfer_amount:
                        transfers.append(TransferPlan(
                            from_wallet="spot",
                            to_wallet="perp",
                            amount=transfer_amount,
                            asset="USDC",
                            priority=1,
                            reason=f"Fund perp margin for {self.asset} rebalancing"
                        ))

            return transfers if transfers else None

        except Exception as e:
            self.logger.error(f"Failed to calculate transfers: {e}")
            return None

    async def _send_rebalance_notification(self, decision: RebalanceDecision, final_liquidation_pct: float, final_delta_pct: float, operation_time_ms: float):
        """Send enhanced Telegram notification using proper built-in methods."""
        
        # Use appropriate built-in notification method based on trigger type
        if decision.trigger == "DANGER":
            # Use liquidation warning for danger situations
            severity = "CRITICAL" if final_liquidation_pct < 10 else "WARNING"
            margin_ratio = final_liquidation_pct / 100.0  # Convert to ratio for display
            await self.telegram.send_liquidation_warning(
                self.asset, final_liquidation_pct, severity, margin_ratio
            )
            
        elif decision.trigger == "DELTA_CORRECTION":
            # Use delta correction method
            await self.telegram.send_delta_correction(
                self.asset, 
                decision.current_liquidation_pct,  # Using liquidation as proxy for old delta
                final_delta_pct,
                abs(decision.position_change_usd)
            )
            
        else:
            # Use position rebalanced for other triggers (OPPORTUNITY, DEPOSIT, TIMER)
            reason_map = {
                "OPPORTUNITY": "Liquidation opportunity detected",
                "DEPOSIT": "New deposit detected", 
                "TIMER": "Scheduled rebalancing"
            }
            reason = reason_map.get(decision.trigger, decision.trigger)
            
            await self.telegram.send_position_rebalanced(
                self.asset,
                abs(decision.position_change_usd),
                decision.target_position_usd,
                final_delta_pct,
                reason,
                final_liquidation_pct
            )

    def _check_position_opening_opportunity(self) -> Optional[RebalanceDecision]:
        """Check if conditions are favorable to open initial position.

        Uses existing liquidation_target framework for elegant, configurable position opening.
        Only opens when: funding rate meets threshold + sufficient capital available.
        """
        try:
            # Check funding rate if enabled - must meet threshold to be profitable
            funding_rate = helpers.get_funding_rate(self.asset)  # Always get for logging

            if self.config.get_value('intelligent_rebalancing.enable_funding_check', True):
                funding_threshold = self.config.get_value('intelligent_rebalancing.funding_rate_threshold', 0.00001)

                if abs(funding_rate) < funding_threshold:
                    self.logger.debug(f"Funding rate {funding_rate*100:.4f}% below threshold {funding_threshold*100:.4f}%")
                    return None
            else:
                funding_threshold = 0.0  # Default when check is disabled
                self.logger.debug(f"Funding rate check disabled - proceeding with position opening (rate: {funding_rate*100:.4f}%)")

            # Check available capital - need sufficient funds for minimum position
            spot_balance = helpers.get_spot_available_balance('USDC')
            perp_balance = helpers.get_perp_balance()
            total_available = spot_balance + perp_balance

            # Need enough for BOTH orders in delta-neutral strategy:
            # - Spot order: min_order_usd worth of USDC in spot wallet
            # - Perp order: min_order_usd worth of USDC / leverage in perp wallet as margin
            # Total minimum = spot_needed + perp_margin_needed
            spot_needed = self.min_order_usd
            perp_margin_needed = self.min_order_usd / self.leverage
            min_required = spot_needed + perp_margin_needed

            self.logger.debug(f"Capital check: spot=${spot_balance:.2f}, perp=${perp_balance:.2f}, total=${total_available:.2f}, min_required=${min_required:.2f} (${spot_needed:.2f} spot + ${perp_margin_needed:.2f} margin)")

            if total_available < min_required:
                self.logger.info(f"Insufficient capital for delta-neutral position: ${total_available:.2f} < ${min_required:.2f} (need ${spot_needed:.2f} spot + ${perp_margin_needed:.2f} margin)")
                return None

            # Use existing liquidation target logic - start at target distance (25%)
            target_liquidation_pct = self.target_liquidation
            target_position_usd = self.calculate_target_position_for_liquidation(target_liquidation_pct)

            # Ensure we don't exceed available capital (use all available funds safely)
            final_position_usd = min(target_position_usd, total_available)

            if final_position_usd < min_required:
                self.logger.debug(f"Calculated position ${final_position_usd:.2f} below minimum ${min_required:.2f}")
                return None

            self.logger.info(
                f"OPPORTUNITY: Opening initial position - funding={funding_rate*100:.4f}%, "
                f"size=${final_position_usd:.2f}, target_liq_dist={target_liquidation_pct:.1f}%"
            )

            return RebalanceDecision(
                action="INCREASE",
                trigger="INITIAL_ENTRY",
                target_liquidation_pct=target_liquidation_pct,
                current_liquidation_pct=100.0,  # No liquidation risk with no position
                target_position_usd=final_position_usd,
                current_position_usd=0.0,  # Starting from zero
                position_change_usd=final_position_usd,  # Opening from zero
                reset_timer=True,  # Start fresh timer for new position
                delta_correction_needed=False,  # Not a delta correction
                delta_imbalance_usd=0.0,  # No imbalance with zero position
                reasoning=f"Initial entry: funding={funding_rate*100:.4f}% > {funding_threshold*100:.4f}%"
            )

        except Exception as e:
            self.logger.error(f"Failed to check position opening opportunity: {e}")
            return None