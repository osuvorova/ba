"""Custom exceptions for the funding arbitrage bot."""


class FundingArbitrageError(Exception):
    """Base exception for all funding arbitrage bot errors."""
    pass


class InsufficientFundsError(FundingArbitrageError):
    """Raised when there are insufficient funds for an operation."""
    pass


class OrderExecutionError(FundingArbitrageError):
    """Raised when order execution fails."""
    pass


class DeltaNeutralityError(FundingArbitrageError):
    """Raised when delta neutrality cannot be maintained."""
    pass


class HealthCheckError(FundingArbitrageError):
    """Raised when health check fails."""
    pass


class ConfigurationError(FundingArbitrageError):
    """Raised when configuration is invalid."""
    pass