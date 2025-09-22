"""Telegram notifications - Level 0 Foundation."""

import os
import asyncio
from datetime import datetime
from typing import Optional
import aiohttp
from src.utils.logger import get_logger
from src.models.atomic_models import HealthMetrics

logger = get_logger(__name__)


def get_position_context_for_notifications(asset: str) -> tuple:
    """Helper function to get position context for notifications.
    
    Returns:
        tuple: (position_usd, liquidation_distance_pct)
    """
    try:
        from src.positions.lifecycle import get_position_status
        from src.atomic.helpers import get_liquidation_info
        
        position_state = get_position_status(asset)
        if position_state:
            total_position_usd = position_state.spot_value_usd + abs(position_state.perp_value_usd)
            liquidation_info = get_liquidation_info(asset)
            return total_position_usd, liquidation_info.distance_pct
        return 0, 0
    except Exception:
        return 0, 0  # Don't fail notifications on context errors


class TelegramNotifier:
    """Telegram notification manager with comprehensive event coverage."""

    def __init__(self, token: Optional[str] = None, chat_id: Optional[str] = None,
                 notification_level: str = "all", rate_limit_seconds: int = 2):
        self.token = token or os.getenv('TG_TOKEN')
        self.chat_id = chat_id or os.getenv('TG_CHAT_ID')
        self.enabled = bool(self.token and self.chat_id)
        self.notification_level = notification_level.lower()  # all, critical, errors

        # Rate limiting to prevent spam
        self._last_message_time = {}
        self._rate_limit_seconds = rate_limit_seconds

        if not self.enabled:
            logger.warning("Telegram notifications disabled - missing token or chat_id")

    def _should_send_notification(self, level: str) -> bool:
        """Check if notification should be sent based on level."""
        if self.notification_level == "all":
            return True
        elif self.notification_level == "critical":
            return level in ["critical", "emergency"]
        elif self.notification_level == "errors":
            return level in ["critical", "emergency", "error"]
        return False

    def _rate_limit_check(self, message_key: str) -> bool:
        """Check rate limiting to prevent spam."""
        now = datetime.now().timestamp()
        if message_key in self._last_message_time:
            if now - self._last_message_time[message_key] < self._rate_limit_seconds:
                return False
        self._last_message_time[message_key] = now
        return True

    async def send_message(self, message: str, level: str = "info",
                          rate_limit_key: Optional[str] = None) -> bool:
        """Send Telegram message with level filtering and rate limiting."""
        if not self.enabled:
            logger.info(f"Telegram disabled - would send [{level.upper()}]: {message}")
            return False

        # Check notification level
        if not self._should_send_notification(level):
            logger.debug(f"Telegram notification filtered out (level={level}): {message}")
            return False

        # Check rate limiting
        if rate_limit_key and not self._rate_limit_check(rate_limit_key):
            logger.debug(f"Telegram notification rate limited: {message}")
            return False

        try:
            if self.token and self.chat_id:
                # Use HTML formatting for reliable message parsing
                url = f"https://api.telegram.org/bot{self.token}/sendMessage"
                payload = {
                    "chat_id": self.chat_id,
                    "text": message,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True
                }

                async with aiohttp.ClientSession() as session:
                    async with session.post(url, json=payload, timeout=10) as response:
                        if response.status == 200:
                            logger.debug(f"Telegram sent [{level.upper()}]: {message}")
                            return True
                        else:
                            error_text = await response.text()
                            logger.error(f"Telegram API error {response.status}: {error_text}")
                            return False
            else:
                # Fallback for testing
                logger.info(f"Telegram [{level.upper()}]: {message}")
                return True

        except asyncio.TimeoutError:
            logger.error("Telegram API timeout")
            return False
        except Exception as e:
            logger.error(f"Telegram send error: {e}")
            return False

    # ========== POSITION LIFECYCLE EVENTS ==========

    async def send_position_opened(self, asset: str, spot_size: float, perp_size: float,
                                  spot_price: float, perp_price: float, total_usd: float,
                                  liquidation_distance: float = 0) -> bool:
        """Send detailed position opened notification."""
        liq_text = f"\n📉 Liquidation Distance: {liquidation_distance:.1f}%" if liquidation_distance > 0 else ""
        message = f"""🟢 <b>Position Opened - {asset}</b>
💰 Total: ${total_usd:.2f}
📈 Spot: {spot_size:.4f} @ ${spot_price:.4f}
📉 Perp: {perp_size:.4f} @ ${perp_price:.4f}
⚖️ Delta-neutral strategy active{liq_text}"""
        return await self.send_message(message, "info")

    async def send_position_closed(self, asset: str, pnl: float, duration_hours: float,
                                  funding_earned: float = 0) -> bool:
        """Send detailed position closed notification."""
        emoji = "🟢" if pnl >= 0 else "🔴"
        funding_text = f"\n💸 Funding: ${funding_earned:.2f}" if funding_earned != 0 else ""
        message = f"""{emoji} <b>Position Closed - {asset}</b>
💰 PnL: ${pnl:.2f}
⏱️ Duration: {duration_hours:.1f}h{funding_text}"""
        return await self.send_message(message, "info")

    async def send_position_rebalanced(self, asset: str, additional_usd: float,
                                      new_total_usd: float, delta_pct: float, reason: str,
                                      liquidation_distance: float = 0) -> bool:
        """Send position rebalancing notification."""
        liq_text = f"\n📉 Liquidation Distance: {liquidation_distance:.1f}%" if liquidation_distance > 0 else ""
        message = f"""📈 <b>Position Rebalanced - {asset}</b>
💰 Additional: +${additional_usd:.2f}
📊 New Total: ${new_total_usd:.2f}
⚖️ Delta: {delta_pct:.3f}%
📋 Reason: {reason}{liq_text}"""
        return await self.send_message(message, "info")

    # ========== RISK MANAGEMENT EVENTS ==========

    async def send_delta_correction(self, asset: str, delta_before: float, delta_after: float,
                                   correction_usd: float) -> bool:
        """Send delta correction notification."""
        emoji = "✅" if abs(delta_after) < 0.1 else "⚠️"
        message = f"""{emoji} <b>Delta Corrected - {asset}</b>
📊 Before: {delta_before:.3f}%
📊 After: {delta_after:.3f}%
💰 Correction: ${correction_usd:.2f}"""
        return await self.send_message(message, "info", f"delta_{asset}")

    async def send_liquidation_warning(self, asset: str, distance_pct: float,
                                      severity: str, margin_ratio: float) -> bool:
        """Send liquidation distance warning."""
        if severity == "EMERGENCY":
            emoji, level = "🚨", "critical"
        elif severity == "CRITICAL":
            emoji, level = "🔴", "critical"
        else:
            emoji, level = "⚠️", "error"

        message = f"""{emoji} <b>{severity} - {asset}</b>
📉 Liquidation Distance: {distance_pct:.1f}%
📊 Margin Ratio: {margin_ratio:.1%}"""
        return await self.send_message(message, level, f"liquidation_{asset}_{severity}")

    async def send_deleveraging(self, asset: str, current_level: int, target_level: int,
                               reduction_pct: float, reason: str) -> bool:
        """Send deleveraging notification."""
        level_emojis = {0: "🟢", 1: "🟡", 2: "🟠", 3: "🔴"}
        level_names = {0: "Healthy", 1: "Conservative", 2: "Aggressive", 3: "EMERGENCY"}

        current_emoji = level_emojis.get(current_level, "❓")
        target_emoji = level_emojis.get(target_level, "❓")
        current_name = level_names.get(current_level, f"Level {current_level}")
        target_name = level_names.get(target_level, f"Level {target_level}")

        message = f"""⚠️ <b>Deleveraging Executed - {asset}</b>
📊 Level: {current_emoji} {current_name} → {target_emoji} {target_name}
📉 Position Reduction: {reduction_pct:.1f}%
📝 Trigger: {reason}"""

        level = "critical" if target_level >= 3 else "error"
        return await self.send_message(message, level)

    async def send_deleveraging_warning(self, asset: str, risk_level: int,
                                       liquidation_distance: float, margin_ratio: float) -> bool:
        """Send deleveraging warning before execution."""
        level_names = {1: "Conservative", 2: "Aggressive", 3: "EMERGENCY"}
        level_name = level_names.get(risk_level, f"Level {risk_level}")

        if risk_level >= 3:
            emoji, level = "🚨", "critical"
        elif risk_level >= 2:
            emoji, level = "⚠️", "error"
        else:
            emoji, level = "🟡", "error"

        message = f"""{emoji} <b>Deleveraging Required - {asset}</b>
📊 Risk Level: {level_name}
📉 Liquidation Distance: {liquidation_distance:.1f}%
📊 Margin Ratio: {margin_ratio:.1%}
⏰ Position reduction imminent"""
        return await self.send_message(message, level, f"deleveraging_warning_{asset}_{risk_level}")

    async def send_deleveraging_failed(self, asset: str, level: int, error: str,
                                      retry_count: int = 0) -> bool:
        """Send deleveraging failure notification."""
        level_names = {1: "Conservative", 2: "Aggressive", 3: "EMERGENCY"}
        level_name = level_names.get(level, f"Level {level}")

        message = f"""🚨 <b>Deleveraging FAILED - {asset}</b>
⚠️ Level: {level_name}
❌ Error: {error}
🔄 Retry Count: {retry_count}
📞 Manual intervention may be required"""
        return await self.send_message(message, "critical")

    async def send_emergency_close(self, asset: str, reason: str, trigger: str,
                                  position_usd: float = 0, liquidation_distance: float = 0) -> bool:
        """Send emergency close notification with position context."""
        position_context = ""
        if position_usd > 0:
            position_context = f"\n💰 Position: ${position_usd:.2f}"
            if liquidation_distance > 0:
                position_context += f"\n📉 Liquidation: {liquidation_distance:.1f}%"
        
        message = f"""🚨 <b>EMERGENCY CLOSE - {asset}</b>
⚡ Trigger: {trigger}
📋 Reason: {reason}
🛑 All positions closing immediately{position_context}"""
        return await self.send_message(message, "emergency")

    # ========== OPERATIONAL EVENTS ==========

    async def send_funding_rate_change(self, asset: str, old_rate: float, new_rate: float,
                                       impact: str) -> bool:
        """Send funding rate change notification."""
        emoji = "🟢" if new_rate > 0 else "🔴" if new_rate < -0.0001 else "🟡"
        message = f"""{emoji} <b>Funding Rate Change - {asset}</b>
📊 Rate: {old_rate:.4%} → {new_rate:.4%}
💡 Impact: {impact}"""
        return await self.send_message(message, "info", f"funding_{asset}")

    async def send_transfer_complete(self, from_wallet: str, to_wallet: str,
                                    amount: float, currency: str) -> bool:
        """Send transfer completion notification."""
        message = f"""💱 <b>Transfer Complete</b>
🔄 Route: {from_wallet} → {to_wallet}
💰 Amount: ${amount:.2f} {currency}"""
        return await self.send_message(message, "info")

    async def send_api_error(self, error_type: str, details: str, retry_count: int = 0,
                            position_usd: float = 0, liquidation_distance: float = 0) -> bool:
        """Send API error notification with position context."""
        position_context = ""
        if position_usd > 0:
            position_context = f"\n💰 Position: ${position_usd:.2f}"
            if liquidation_distance > 0:
                position_context += f"\n📉 Liquidation: {liquidation_distance:.1f}%"
        
        message = f"""🔴 <b>API Error</b>
⚠️ Type: {error_type}
📋 Details: {details}
🔄 Retries: {retry_count}{position_context}"""
        return await self.send_message(message, "error", f"api_error_{error_type}")

    async def send_account_equity_warning(self, current_equity: float, min_equity: float,
                                         asset: str, position_usd: float = 0, 
                                         liquidation_distance: float = 0) -> bool:
        """Send account equity warning with position context."""
        position_context = ""
        if position_usd > 0:
            position_context = f"\n💰 Position: ${position_usd:.2f}"
            if liquidation_distance > 0:
                position_context += f"\n📉 Liquidation: {liquidation_distance:.1f}%"
        
        message = f"""⚠️ <b>Low Account Equity - {asset}</b>
💰 Current: ${current_equity:.2f}
📊 Minimum: ${min_equity:.2f}
🚨 Kill switch may trigger{position_context}"""
        return await self.send_message(message, "critical", f"equity_{asset}")

    async def send_health_summary(self, asset: str, health_metrics: HealthMetrics) -> bool:
        """Send periodic health summary."""
        # Determine health status based on metrics
        if health_metrics.kill_switch_triggered:
            status_emoji, status_text = "🚨", "CRITICAL"
        elif health_metrics.requires_deleveraging:
            status_emoji, status_text = "⚠️", "AT RISK"
        elif health_metrics.margin_ratio > 0.5:
            status_emoji, status_text = "🟢", "HEALTHY"
        else:
            status_emoji, status_text = "🟡", "MODERATE"

        message = f"""{status_emoji} <b>Health Check - {asset}</b>
📊 Status: {status_text}
💰 Margin: {health_metrics.margin_ratio:.1%}
📉 Liquidation: {health_metrics.liquidation_distance_pct:.1f}%
💰 Equity: ${health_metrics.account_equity:.2f}
📈 PnL: ${health_metrics.unrealized_pnl:.2f}"""
        return await self.send_message(message, "info", f"health_{asset}")

    async def send_api_recovery(self, service: str, downtime_minutes: float) -> bool:
        """Send API recovery notification."""
        message = f"""✅ <b>API Recovery - {service}</b>
🔄 Connection restored
⏱️ Downtime: {downtime_minutes:.1f} minutes
🟢 Bot operations resuming"""
        return await self.send_message(message, "info", f"api_recovery_{service}")

    async def send_position_danger_warning(self, asset: str, liquidation_distance: float, 
                                          action_needed: str) -> bool:
        """Send immediate danger warning for position."""
        message = f"""🚨 <b>IMMEDIATE ACTION REQUIRED - {asset}</b>
📉 Liquidation Distance: {liquidation_distance:.1f}%
⚡ Action: {action_needed}
⏰ Time critical - position at risk"""
        return await self.send_message(message, "critical", f"danger_{asset}")

    async def send_rebalance_blocked(self, asset: str, reason: str, 
                                    liquidation_distance: float) -> bool:
        """Send notification when rebalancing is blocked."""
        message = f"""⚠️ <b>Rebalancing Blocked - {asset}</b>
🚫 Reason: {reason}
📉 Liquidation Distance: {liquidation_distance:.1f}%
🔍 Manual review may be needed"""
        return await self.send_message(message, "error", f"blocked_{asset}")

    # ========== CONVENIENCE METHODS WITH AUTO-CONTEXT ==========
    
    async def send_error_with_context(self, asset: str, error_type: str, details: str) -> bool:
        """Send error notification with automatic position context."""
        position_usd, liquidation_distance = get_position_context_for_notifications(asset)
        return await self.send_api_error(error_type, details, 0, position_usd, liquidation_distance)
    
    async def send_critical_alert_with_context(self, asset: str, title: str, details: str) -> bool:
        """Send critical alert with automatic position context."""
        position_usd, liquidation_distance = get_position_context_for_notifications(asset)
        position_context = ""
        if position_usd > 0:
            position_context = f"\n💰 Position: ${position_usd:.2f}"
            if liquidation_distance > 0:
                position_context += f"\n📉 Liquidation: {liquidation_distance:.1f}%"
        
        message = f"""🚨 <b>{title} - {asset}</b>
❌ {details}{position_context}
🔧 Immediate attention required"""
        return await self.send_message(message, "critical")