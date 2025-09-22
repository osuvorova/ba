"""Structured logging - Level 0 Foundation."""

import logging
import sys
from pathlib import Path


def safe_log_message(message: str) -> str:
    """Ensure log message is safe for all environments by handling Unicode properly."""
    try:
        # Try to encode/decode as UTF-8 to verify it's valid
        message.encode('utf-8').decode('utf-8')
        return message
    except UnicodeError:
        # Fallback: replace problematic characters
        return message.encode('ascii', 'replace').decode('ascii')


def get_logger(name: str, level: str = "INFO", log_dir: str = "data/logs") -> logging.Logger:
    """Get configured logger instance."""

    # Create logger
    logger = logging.getLogger(name)

    # Avoid duplicate handlers
    if logger.handlers:
        return logger

    logger.setLevel(getattr(logging, level.upper(), logging.INFO))

    # Create log directory
    log_path = Path(log_dir)
    log_path.mkdir(parents=True, exist_ok=True)

    # Create formatter
    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )

    # Console handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    # File handler with UTF-8 encoding for emoji support
    if name == "funding_arbitrage":
        file_handler = logging.FileHandler(
            log_path / "funding_arbitrage.log", 
            encoding='utf-8'  # Explicitly set UTF-8 for emoji support
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger