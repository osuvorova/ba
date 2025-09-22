"""State persistence - Level 0 Foundation."""

import json
from pathlib import Path
from typing import Dict, Any, Optional
from datetime import datetime

from src.models.exceptions import ConfigurationError


class StateManager:
    """State persistence manager."""

    def __init__(self, state_file: str = "data/state/bot_state.json"):
        self.state_file = Path(state_file)
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self._state: Dict[str, Any] = self._load_state()

    def _load_state(self) -> Dict[str, Any]:
        """Load state from file."""
        try:
            if self.state_file.exists():
                with open(self.state_file, 'r') as f:
                    return json.load(f)
            return {}
        except Exception as e:
            raise ConfigurationError(f"Failed to load state: {e}")

    def load_state(self) -> Dict[str, Any]:
        """Load and return current state."""
        return self._state.copy()

    def save_state(self, state_data: Optional[Dict[str, Any]] = None) -> bool:
        """Save state to file."""
        try:
            if state_data is not None:
                self._state.update(state_data)
            self._state['last_updated'] = datetime.utcnow().isoformat()
            with open(self.state_file, 'w') as f:
                json.dump(self._state, f, indent=2)
            return True
        except Exception:
            return False

    def get(self, key: str, default: Any = None) -> Any:
        """Get value from state."""
        return self._state.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """Set value in state."""
        self._state[key] = value

    def update(self, data: Dict[str, Any]) -> None:
        """Update multiple state values."""
        self._state.update(data)

    def clear(self) -> None:
        """Clear all state."""
        self._state.clear()