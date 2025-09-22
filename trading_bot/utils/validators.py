"""Input validation utilities - Level 0 Foundation."""

from typing import Optional
from src.models.data_models import ValidationResult


def validate_asset(asset: str) -> ValidationResult:
    """Validate asset symbol."""
    if not asset or not isinstance(asset, str):
        return ValidationResult(
            valid=False,
            error_message="Asset must be a non-empty string"
        )

    if len(asset) < 2 or len(asset) > 10:
        return ValidationResult(
            valid=False,
            error_message="Asset symbol must be 2-10 characters"
        )

    # Check for valid characters (alphanumeric only)
    if not asset.isalnum():
        return ValidationResult(
            valid=False,
            error_message="Asset symbol must contain only letters and numbers"
        )

    return ValidationResult(valid=True)


def validate_amount(amount: float, min_amount: float = 0.0) -> ValidationResult:
    """Validate amount value."""
    if not isinstance(amount, (int, float)):
        return ValidationResult(
            valid=False,
            error_message="Amount must be a number"
        )

    if amount < min_amount:
        return ValidationResult(
            valid=False,
            error_message=f"Amount must be >= {min_amount}"
        )

    return ValidationResult(valid=True)


def validate_order_params(asset: str, side: str, size: float, price: float) -> ValidationResult:
    """Validate order parameters."""
    # Validate asset
    asset_result = validate_asset(asset)
    if not asset_result.valid:
        return asset_result

    # Validate side
    if side not in ["buy", "sell"]:
        return ValidationResult(
            valid=False,
            error_message="Side must be 'buy' or 'sell'"
        )

    # Validate size
    size_result = validate_amount(size, 0.0001)  # Minimum size
    if not size_result.valid:
        return ValidationResult(
            valid=False,
            error_message=f"Invalid size: {size_result.error_message}"
        )

    # Validate price
    price_result = validate_amount(price, 0.0001)  # Minimum price
    if not price_result.valid:
        return ValidationResult(
            valid=False,
            error_message=f"Invalid price: {price_result.error_message}"
        )

    return ValidationResult(valid=True)