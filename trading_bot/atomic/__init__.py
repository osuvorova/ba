"""Level 2: Atomic Operations - Clean abstractions over Level 1 Exchange operations.

This module provides atomic, single-purpose operations that wrap the exchange layer
with standardized interfaces, comprehensive validation, and consistent error handling.

Architecture:
- atomic/helpers.py: Market data, account data, validation helpers
- atomic/orders.py: Order placement, monitoring, cancellation
- atomic/transfers.py: Wallet transfers and fund management

All operations use Level 1 exchange methods but provide:
- Standardized return types with consistent error handling
- Built-in validation and precision correction
- Enhanced functionality like coordinated orders and transfer planning
"""