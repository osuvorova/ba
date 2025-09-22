"""Level 2 Atomic Operations: Transfer Management.

Provides atomic operations for wallet transfers and fund management.
Includes both basic transfers and advanced transfer planning for optimal fund distribution.
"""

import time
from typing import Dict, List
from src.models.atomic_models import TransferResult, TransferPlan
from src.atomic.helpers import _get_exchange, get_spot_available_balance, get_perp_balance
from src.utils.logger import get_logger

logger = get_logger(__name__)


# === BASIC TRANSFER OPERATIONS ===

def transfer_between_wallets(from_wallet: str, to_wallet: str, amount: float, asset: str = "USDC") -> TransferResult:
    """Execute transfer between spot and perp wallets with validation."""
    try:
        # Validate wallets
        if from_wallet not in ["spot", "perp"] or to_wallet not in ["spot", "perp"]:
            return TransferResult(
                success=False,
                error="Invalid wallet names. Use 'spot' or 'perp'"
            )

        if from_wallet == to_wallet:
            return TransferResult(
                success=False,
                error="Source and destination wallets cannot be the same"
            )

        if amount <= 0:
            return TransferResult(
                success=False,
                error=f"Invalid amount: {amount}"
            )

        # Check feasibility
        if not validate_transfer_feasibility(from_wallet, to_wallet, amount, asset):
            return TransferResult(
                success=False,
                error=f"Insufficient balance in {from_wallet} wallet"
            )

        # Execute transfer
        exchange = _get_exchange()
        result = exchange.internal_transfer(from_wallet, to_wallet, amount, asset)

        if result.get('success'):
            return TransferResult(
                success=True,
                transfer_id=result.get('transfer_id'),  # May be None for immediate transfers
                amount=result.get('amount', amount),
                from_wallet=result.get('from_wallet', from_wallet),
                to_wallet=result.get('to_wallet', to_wallet),
                asset=asset
            )
        else:
            return TransferResult(
                success=False,
                error=result.get('error', 'Transfer failed')
            )

    except Exception as e:
        logger.error(f"Failed to transfer {amount} {asset} from {from_wallet} to {to_wallet}: {e}")
        return TransferResult(success=False, error=str(e))


def validate_transfer_feasibility(from_wallet: str, to_wallet: str, amount: float, asset: str = "USDC") -> bool:
    """Check if transfer is feasible based on available balances."""
    try:
        if amount <= 0:
            return False

        # Get available balance
        if from_wallet == "spot":
            available = get_spot_available_balance(asset)
        elif from_wallet == "perp":
            # For perp wallet, we check free margin (USD)
            if asset == "USDC":
                available = get_perp_balance()
            else:
                # Non-USDC assets not typically transferred from perp
                available = 0
        else:
            return False

        return available >= amount

    except Exception as e:
        logger.error(f"Failed to validate transfer feasibility: {e}")
        return False


def wait_for_transfer_completion(transfer_id: str, timeout_seconds: int = 60) -> bool:
    """Wait for transfer completion (for systems that have async transfers)."""
    try:
        # Hyperliquid transfers are typically immediate, but we can add a small delay
        # and verification by checking balance changes

        if transfer_id is None:
            # Immediate transfer, no need to wait
            return True

        # For future exchanges that might have async transfers
        start_time = time.time()
        while time.time() - start_time < timeout_seconds:
            # In a real implementation, we would check transfer status
            # For now, assume immediate completion for Hyperliquid
            time.sleep(1)
            return True  # Assume completed

        return False  # Timeout

    except Exception as e:
        logger.error(f"Failed to wait for transfer completion: {e}")
        return False


# === ADVANCED TRANSFER PLANNING ===

def calculate_optimal_transfer_sequence(target_distribution: Dict[str, float]) -> List[TransferPlan]:
    """Calculate optimal sequence of transfers to achieve target wallet distribution.

    Args:
        target_distribution: Dict with 'spot' and 'perp' keys containing target USD amounts

    Returns:
        List of TransferPlan objects in optimal execution order
    """
    try:
        # Get current balances
        current_spot = get_spot_available_balance("USDC")
        current_perp = get_perp_balance()

        target_spot = target_distribution.get('spot', 0)
        target_perp = target_distribution.get('perp', 0)

        # Calculate required transfers
        plans = []

        # Calculate differences
        spot_diff = target_spot - current_spot  # Positive = need more in spot
        perp_diff = target_perp - current_perp  # Positive = need more in perp

        logger.info(f"Current balances - Spot: ${current_spot:.2f}, Perp: ${current_perp:.2f}")
        logger.info(f"Target balances - Spot: ${target_spot:.2f}, Perp: ${target_perp:.2f}")
        logger.info(f"Required changes - Spot: ${spot_diff:.2f}, Perp: ${perp_diff:.2f}")

        # Determine transfer direction and amount
        if abs(spot_diff) < 1 and abs(perp_diff) < 1:
            # Already balanced (within $1)
            return plans

        if spot_diff > 0 and perp_diff < 0:
            # Need to move from perp to spot
            transfer_amount = min(abs(spot_diff), abs(perp_diff))
            if transfer_amount >= 1.0:  # Minimum $1 transfer
                plans.append(TransferPlan(
                    from_wallet="perp",
                    to_wallet="spot",
                    amount=transfer_amount,
                    asset="USDC",
                    priority=1,
                    reason=f"Move ${transfer_amount:.2f} to achieve target spot balance"
                ))

        elif spot_diff < 0 and perp_diff > 0:
            # Need to move from spot to perp
            transfer_amount = min(abs(spot_diff), abs(perp_diff))
            if transfer_amount >= 1.0:  # Minimum $1 transfer
                plans.append(TransferPlan(
                    from_wallet="spot",
                    to_wallet="perp",
                    amount=transfer_amount,
                    asset="USDC",
                    priority=1,
                    reason=f"Move ${transfer_amount:.2f} to achieve target perp balance"
                ))

        # Log the plan
        if plans:
            plan = plans[0]
            logger.info(f"Transfer plan: {plan.from_wallet} → {plan.to_wallet}, ${plan.amount:.2f} ({plan.reason})")
        else:
            logger.info("No transfers needed - balances already optimal")

        return plans

    except Exception as e:
        logger.error(f"Failed to calculate optimal transfer sequence: {e}")
        return []


def execute_transfer_sequence(transfer_plans: List[TransferPlan]) -> List[TransferResult]:
    """Execute a sequence of transfers in priority order.

    Args:
        transfer_plans: List of TransferPlan objects sorted by priority

    Returns:
        List of TransferResult objects corresponding to each plan
    """
    try:
        results = []

        # Sort by priority (1 = highest priority)
        sorted_plans = sorted(transfer_plans, key=lambda p: p.priority)

        for plan in sorted_plans:
            logger.info(f"Executing transfer: {plan.from_wallet} → {plan.to_wallet}, ${plan.amount:.2f}")

            # Execute the transfer
            result = transfer_between_wallets(
                from_wallet=plan.from_wallet,
                to_wallet=plan.to_wallet,
                amount=plan.amount,
                asset=plan.asset
            )

            results.append(result)

            # If transfer failed, log and continue (or could choose to stop)
            if not result.success:
                logger.error(f"Transfer failed: {result.error}")
                # Continue with remaining transfers
            else:
                logger.info(f"Transfer successful: ${result.amount:.2f} {result.from_wallet} → {result.to_wallet}")

                # Add small delay between transfers
                time.sleep(1)

        return results

    except Exception as e:
        logger.error(f"Failed to execute transfer sequence: {e}")
        return [TransferResult(success=False, error=str(e))]


# === HELPER FUNCTIONS ===

def get_current_wallet_distribution() -> Dict[str, float]:
    """Get current wallet distribution in USD."""
    try:
        return {
            'spot': get_spot_available_balance("USDC"),
            'perp': get_perp_balance()
        }
    except Exception as e:
        logger.error(f"Failed to get current wallet distribution: {e}")
        return {'spot': 0.0, 'perp': 0.0}


def calculate_total_available_funds() -> float:
    """Calculate total available funds across both wallets."""
    try:
        distribution = get_current_wallet_distribution()
        return distribution['spot'] + distribution['perp']
    except Exception as e:
        logger.error(f"Failed to calculate total available funds: {e}")
        return 0.0


def suggest_optimal_distribution(total_funds: float, spot_ratio: float = 0.5) -> Dict[str, float]:
    """Suggest optimal fund distribution between wallets.

    Args:
        total_funds: Total available funds in USD
        spot_ratio: Ratio of funds to keep in spot wallet (0.0 to 1.0)

    Returns:
        Dict with suggested 'spot' and 'perp' amounts
    """
    try:
        if not 0 <= spot_ratio <= 1:
            spot_ratio = 0.5

        suggested_spot = total_funds * spot_ratio
        suggested_perp = total_funds * (1 - spot_ratio)

        return {
            'spot': suggested_spot,
            'perp': suggested_perp
        }

    except Exception as e:
        logger.error(f"Failed to suggest optimal distribution: {e}")
        return {'spot': 0.0, 'perp': 0.0}