"""CoreWriter Client - HyperEVM to HyperCore Actions

Minimal implementation for sending actions from EVM to Core via CoreWriter contract.
Integrates with existing bot infrastructure and configuration system.
"""

import time
from typing import Dict, Any, Optional
from web3 import Web3
import eth_account
from eth_account.signers.local import LocalAccount

from src.utils.logger import get_logger

logger = get_logger(__name__)


class CoreWriterClient:
    """Client for sending actions to HyperCore via CoreWriter contract."""

    def __init__(self, web3_instance: Web3, private_key: str, config_manager=None):
        self.w3 = web3_instance
        self.config_manager = config_manager

        # Core Writer contract address (fixed)
        self.CORE_WRITER_ADDRESS = "0x3333333333333333333333333333333333333333"

        # Account setup
        self.account: LocalAccount = eth_account.Account.from_key(private_key)

        # Action encoding constants
        self.ENCODING_VERSION = 0x01
        self.ACTION_IDS = {
            'spot_trade': 0x000001,
            'internal_transfer': 0x000002,
            'limit_order': 0x000003,
            'cancel_order': 0x000004,
        }

        logger.info(f"🏗️ CoreWriter client initialized for {self.account.address}")

    def convert_usdt_to_usdc_via_corewriter(self, amount: float, slippage_pct: float) -> Dict[str, Any]:
        """Convert USDT to USDC using CoreWriter instead of direct API call."""
        try:
            logger.info(f"🏗️ CoreWriter USDT→USDC conversion: {amount} @ {slippage_pct*100:.4f}% slippage")

            # Encode spot trade action for USDT→USDC
            action_data = self._encode_spot_trade_action(
                market_symbol="@166",  # USDT0/USDC market
                is_buy=False,          # Sell USDT for USDC
                size=amount,
                slippage_pct=slippage_pct
            )

            # Send via CoreWriter
            tx_result = self._send_core_writer_action(action_data)

            if tx_result.get('success'):
                return {
                    "success": True,
                    "method": "CoreWriter",
                    "tx_hash": tx_result['tx_hash'],
                    "amount_usdt": amount,
                    "expected_usdc": amount * 0.9999,  # Approximate conversion
                    "gas_used": tx_result.get('gas_used'),
                    "status": "submitted"
                }
            else:
                return {"success": False, "error": tx_result.get('error'), "method": "CoreWriter"}

        except Exception as e:
            logger.error(f"CoreWriter conversion failed: {e}")
            return {"success": False, "error": str(e), "method": "CoreWriter"}

    def internal_transfer_via_corewriter(self, from_wallet: str, to_wallet: str, amount: float) -> Dict[str, Any]:
        """Execute internal transfer via CoreWriter."""
        try:
            logger.info(f"🏗️ CoreWriter transfer: {amount} USDC from {from_wallet} to {to_wallet}")

            # Encode USD class transfer action
            action_data = self._encode_internal_transfer_action(from_wallet, to_wallet, amount)

            # Send via CoreWriter
            tx_result = self._send_core_writer_action(action_data)

            if tx_result.get('success'):
                return {
                    "success": True,
                    "method": "CoreWriter",
                    "tx_hash": tx_result['tx_hash'],
                    "amount": amount,
                    "from_wallet": from_wallet,
                    "to_wallet": to_wallet
                }
            else:
                return {"success": False, "error": tx_result.get('error'), "method": "CoreWriter"}

        except Exception as e:
            logger.error(f"CoreWriter transfer failed: {e}")
            return {"success": False, "error": str(e), "method": "CoreWriter"}

    def _encode_spot_trade_action(self, market_symbol: str, is_buy: bool, size: float, slippage_pct: float) -> bytes:
        """Encode spot trade action for CoreWriter."""
        try:
            # Get current market price for slippage calculation
            # This is a simplified encoding - real implementation needs proper action format

            # Basic action structure:
            # Byte 1: Encoding version (0x01)
            # Bytes 2-4: Action ID (spot_trade = 0x000001)
            # Remaining: Action-specific data

            action_header = bytes([self.ENCODING_VERSION]) + self.ACTION_IDS['spot_trade'].to_bytes(3, 'big')

            # Simplified action data (real implementation needs proper market API integration)
            # This is a placeholder - actual encoding depends on Hyperliquid's action format
            action_data = {
                'market': market_symbol,
                'side': 'sell' if not is_buy else 'buy',
                'size': size,
                'slippage': slippage_pct
            }

            # Convert to bytes (simplified - real implementation needs proper serialization)
            import json
            action_bytes = json.dumps(action_data).encode('utf-8')

            return action_header + action_bytes

        except Exception as e:
            logger.error(f"Error encoding spot trade action: {e}")
            raise

    def _encode_internal_transfer_action(self, from_wallet: str, to_wallet: str, amount: float) -> bytes:
        """Encode internal transfer action for CoreWriter."""
        try:
            # Action header
            action_header = bytes([self.ENCODING_VERSION]) + self.ACTION_IDS['internal_transfer'].to_bytes(3, 'big')

            # Transfer data
            to_perp = (to_wallet == "perp")
            transfer_amount = amount if to_perp else -amount

            # Simplified encoding
            action_data = {
                'amount': abs(amount),
                'to_perp': to_perp
            }

            import json
            action_bytes = json.dumps(action_data).encode('utf-8')

            return action_header + action_bytes

        except Exception as e:
            logger.error(f"Error encoding transfer action: {e}")
            raise

    def _send_core_writer_action(self, action_data: bytes) -> Dict[str, Any]:
        """Send action to CoreWriter contract."""
        try:
            # Get gas price and nonce
            gas_price = self.w3.eth.gas_price
            nonce = self.w3.eth.get_transaction_count(self.account.address)

            # Build transaction to CoreWriter
            transaction = {
                'to': self.CORE_WRITER_ADDRESS,
                'data': action_data,
                'gas': 100000,  # CoreWriter typically burns ~25k gas
                'gasPrice': gas_price,
                'nonce': nonce,
                'from': self.account.address
            }

            # Sign and send
            signed_txn = self.w3.eth.account.sign_transaction(transaction, self.account.key)
            tx_hash = self.w3.eth.send_raw_transaction(signed_txn.raw_transaction)

            logger.info(f"🏗️ CoreWriter action sent: {tx_hash.hex()}")

            # Wait for confirmation
            receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=30)

            if receipt.status == 1:
                return {
                    "success": True,
                    "tx_hash": tx_hash.hex(),
                    "gas_used": receipt.gasUsed,
                    "block_number": receipt.blockNumber
                }
            else:
                return {"success": False, "error": "Transaction failed", "tx_hash": tx_hash.hex()}

        except Exception as e:
            logger.error(f"Error sending CoreWriter action: {e}")
            return {"success": False, "error": str(e)}

    def get_gas_estimate(self, action_data: bytes) -> int:
        """Estimate gas for CoreWriter action."""
        try:
            transaction = {
                'to': self.CORE_WRITER_ADDRESS,
                'data': action_data,
                'from': self.account.address
            }

            return self.w3.eth.estimate_gas(transaction)

        except Exception as e:
            logger.warning(f"Gas estimation failed: {e}")
            return 100000  # Default gas limit