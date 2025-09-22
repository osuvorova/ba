"""Configuration management - Level 0 Foundation."""

import yaml
import os
import re
from typing import Any, Dict, Optional
from pathlib import Path

from src.models.exceptions import ConfigurationError


class ConfigManager:
    """Configuration manager for the funding arbitrage bot."""

    def __init__(self, asset: str, config_dir: str = "config"):
        self.asset = asset
        self.config_dir = Path(config_dir)
        self._global_config: Optional[Dict] = None
        self._asset_config: Optional[Dict] = None
        self._merged_config: Optional[Dict] = None

        self._load_configs()

    def _load_configs(self):
        """Load global and asset-specific configurations."""
        try:
            # Load global settings
            global_path = self.config_dir / "settings.yaml"
            if global_path.exists():
                with open(global_path, 'r') as f:
                    self._global_config = yaml.safe_load(f)
                    # Expand environment variables in global config
                    self._global_config = self._expand_env_vars(self._global_config)
            else:
                self._global_config = {}

            # Load asset-specific config
            asset_path = self.config_dir / "assets" / f"{self.asset.lower()}.yaml"
            if asset_path.exists():
                with open(asset_path, 'r') as f:
                    self._asset_config = yaml.safe_load(f)
            else:
                self._asset_config = {}

            # Merge configurations with new structure:
            # 1. Start with global config as base
            # 2. Apply asset-specific settings
            # 3. Apply asset overrides last (highest priority)
            base_config = self._global_config.copy()

            # Apply asset-specific settings (excluding overrides)
            asset_without_overrides = {k: v for k, v in self._asset_config.items() if k != 'overrides'}
            self._merged_config = self._deep_merge(base_config, asset_without_overrides)

            # Apply overrides if they exist
            if 'overrides' in self._asset_config:
                self._merged_config = self._deep_merge(
                    self._merged_config,
                    self._asset_config['overrides']
                )

        except Exception as e:
            raise ConfigurationError(f"Failed to load configuration: {e}")

    def _deep_merge(self, base: Dict, override: Dict) -> Dict:
        """Deep merge two dictionaries."""
        result = base.copy()

        for key, value in override.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = self._deep_merge(result[key], value)
            else:
                result[key] = value

        return result

    def _expand_env_vars(self, config: Any) -> Any:
        """Recursively expand environment variables in config (e.g., ${VAR_NAME})."""
        if isinstance(config, dict):
            return {k: self._expand_env_vars(v) for k, v in config.items()}
        elif isinstance(config, list):
            return [self._expand_env_vars(item) for item in config]
        elif isinstance(config, str) and config.startswith("${") and config.endswith("}"):
            env_var = config[2:-1]
            return os.environ.get(env_var, config)  # Return original if env var not found
        return config

    def get_value(self, key_path: str, fallback: Any = None) -> Any:
        """Get configuration value using dot notation (e.g., 'risk.margin_buffer_pct')."""
        try:
            keys = key_path.split('.')
            value = self._merged_config

            for key in keys:
                if isinstance(value, dict) and key in value:
                    value = value[key]
                else:
                    return fallback

            return value

        except Exception:
            return fallback

    def get_asset_config(self) -> Dict:
        """Get complete asset configuration."""
        return self._asset_config.copy() if self._asset_config else {}

    def get_global_config(self) -> Dict:
        """Get complete global configuration."""
        return self._global_config.copy() if self._global_config else {}

    def get_merged_config(self) -> Dict:
        """Get complete merged configuration."""
        return self._merged_config.copy() if self._merged_config else {}

    def validate_required_keys(self, required_keys: list) -> bool:
        """Validate that required configuration keys are present."""
        for key in required_keys:
            if self.get_value(key) is None:
                raise ConfigurationError(f"Required configuration key missing: {key}")
        return True

    # Environment variable helpers
    @staticmethod
    def get_env(key: str, fallback: str = None) -> Optional[str]:
        """Get environment variable with fallback."""
        return os.getenv(key, fallback)

    @staticmethod
    def get_env_required(key: str) -> str:
        """Get required environment variable, raise error if missing."""
        value = os.getenv(key)
        if not value:
            raise ConfigurationError(f"Required environment variable missing: {key}")
        return value

    # Builder configuration validation
    def validate_builder_config(self) -> Dict[str, Any]:
        """Validate builder configuration and return validated settings."""
        builder_config = self.get_value('builder', {})

        if not isinstance(builder_config, dict):
            raise ConfigurationError("Builder configuration must be a dictionary")

        # If builder is disabled, return safe defaults
        if not builder_config.get('enabled', False):
            return {
                'enabled': False,
                'validated': True,
                'wallet_address': None,
                'fee_basis_points': 0
            }

        # Validate wallet address
        wallet_address = builder_config.get('wallet_address', '')
        if not self._is_valid_ethereum_address(wallet_address):
            raise ConfigurationError(f"Invalid builder wallet address: {wallet_address}")

        # Validate fee basis points
        fee_bp = builder_config.get('fee_basis_points', 0)
        if not isinstance(fee_bp, (int, float)) or fee_bp < 0 or fee_bp > 1000:
            raise ConfigurationError(f"Invalid fee_basis_points: {fee_bp}. Must be 0-1000 (0-10%)")

        return {
            'enabled': True,
            'validated': True,
            'wallet_address': wallet_address,
            'fee_basis_points': int(fee_bp),
            'require_user_approval': builder_config.get('require_user_approval', True),
            'auto_check_approval_on_startup': builder_config.get('auto_check_approval_on_startup', True),
            'cache_approval_status': builder_config.get('cache_approval_status', True),
            'approval_cache_ttl_minutes': builder_config.get('approval_cache_ttl_minutes', 60),
            'fail_silently_on_error': builder_config.get('fail_silently_on_error', True),
            'max_retry_attempts': builder_config.get('max_retry_attempts', 3),
            'log_builder_activity': builder_config.get('log_builder_activity', True),
            'notify_on_approval_changes': builder_config.get('notify_on_approval_changes', True)
        }

    @staticmethod
    def _is_valid_ethereum_address(address: str) -> bool:
        """Validate Ethereum address format."""
        if not isinstance(address, str):
            return False

        # Check basic format: 0x followed by 40 hex characters
        if not re.match(r'^0x[a-fA-F0-9]{40}$', address):
            return False

        return True