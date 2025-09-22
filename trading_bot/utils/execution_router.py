"""Execution Router - Smart routing between API and CoreWriter

Routes operations between traditional API calls and CoreWriter based on configuration.
Provides A/B testing, fallback mechanisms, and performance monitoring.
"""

import random
import time
from typing import Dict, Any, Callable, Optional

from src.utils.logger import get_logger

logger = get_logger(__name__)


class ExecutionRouter:
    """Smart router for API vs CoreWriter execution with A/B testing capabilities."""

    def __init__(self, config_manager, api_client, core_writer_client):
        self.config = config_manager
        self.api_client = api_client
        self.core_writer = core_writer_client

        # Performance tracking
        self.performance_stats = {
            'api': {'count': 0, 'total_time': 0, 'errors': 0},
            'corewriter': {'count': 0, 'total_time': 0, 'errors': 0}
        }

    async def route_operation(self, operation_name: str, **kwargs) -> Dict[str, Any]:
        """Route operation between API and CoreWriter based on configuration."""
        try:
            # Get operation-specific configuration
            cw_enabled = self.config.get_value(f'corewriter.operations.{operation_name}.enabled', False)
            cw_percentage = self.config.get_value(f'corewriter.operations.{operation_name}.percentage', 0)
            fallback_enabled = self.config.get_value(f'corewriter.operations.{operation_name}.fallback_on_error', True)

            # Global CoreWriter toggle
            global_enabled = self.config.get_value('corewriter.enabled', False)

            if not global_enabled or not cw_enabled:
                logger.debug(f"📡 Routing {operation_name} via API (CoreWriter disabled)")
                return await self._execute_via_api(operation_name, **kwargs)

            # A/B testing logic
            use_corewriter = (cw_percentage >= 100) or (random.randint(1, 100) <= cw_percentage)

            if use_corewriter:
                logger.info(f"🏗️ Routing {operation_name} via CoreWriter ({cw_percentage}% traffic)")

                # Attempt CoreWriter execution
                start_time = time.time()
                try:
                    result = await self._execute_via_corewriter(operation_name, **kwargs)
                    execution_time = time.time() - start_time

                    # Track performance
                    self._update_performance_stats('corewriter', execution_time, success=result.get('success', False))

                    # Add method metadata
                    result['method'] = 'CoreWriter'
                    result['execution_time'] = execution_time

                    # If successful, return result
                    if result.get('success'):
                        return result
                    else:
                        logger.warning(f"🏗️ CoreWriter {operation_name} failed: {result.get('error')}")

                        # Fallback to API if enabled
                        if fallback_enabled:
                            logger.info(f"📡 Falling back to API for {operation_name}")
                            return await self._execute_via_api(operation_name, fallback_reason="corewriter_failed", **kwargs)
                        else:
                            return result

                except Exception as e:
                    execution_time = time.time() - start_time
                    self._update_performance_stats('corewriter', execution_time, success=False)

                    logger.error(f"🏗️ CoreWriter {operation_name} exception: {e}")

                    # Fallback to API if enabled
                    if fallback_enabled:
                        logger.info(f"📡 Falling back to API for {operation_name} (exception)")
                        return await self._execute_via_api(operation_name, fallback_reason="corewriter_exception", **kwargs)
                    else:
                        return {"success": False, "error": str(e), "method": "CoreWriter"}

            else:
                logger.debug(f"📡 Routing {operation_name} via API (A/B test)")
                return await self._execute_via_api(operation_name, **kwargs)

        except Exception as e:
            logger.error(f"Error in execution routing for {operation_name}: {e}")
            return {"success": False, "error": f"Routing error: {str(e)}"}

    async def _execute_via_api(self, operation_name: str, fallback_reason: str = None, **kwargs) -> Dict[str, Any]:
        """Execute operation via traditional API."""
        start_time = time.time()

        try:
            # Map operation names to API client methods
            method_map = {
                'convert_usdt_to_usdc': self.api_client.convert_usdt_to_usdc,
                'internal_transfer': self.api_client.internal_transfer,
                'place_spot_order': self.api_client.place_spot_order,
                'place_perp_order': self.api_client.place_perp_order,
                'place_stop_loss': self.api_client.place_stop_loss_order,
            }

            if operation_name not in method_map:
                return {"success": False, "error": f"Unknown operation: {operation_name}"}

            # Execute via API method
            api_method = method_map[operation_name]
            result = api_method(**kwargs)

            execution_time = time.time() - start_time
            self._update_performance_stats('api', execution_time, success=result.get('success', False))

            # Add method metadata
            result['method'] = 'API'
            result['execution_time'] = execution_time
            if fallback_reason:
                result['fallback_reason'] = fallback_reason

            return result

        except Exception as e:
            execution_time = time.time() - start_time
            self._update_performance_stats('api', execution_time, success=False)

            logger.error(f"API execution failed for {operation_name}: {e}")
            return {"success": False, "error": str(e), "method": "API"}

    async def _execute_via_corewriter(self, operation_name: str, **kwargs) -> Dict[str, Any]:
        """Execute operation via CoreWriter."""
        # Map operation names to CoreWriter methods
        method_map = {
            'convert_usdt_to_usdc': self.core_writer.convert_usdt_to_usdc_via_corewriter,
            'internal_transfer': self.core_writer.internal_transfer_via_corewriter,
            # Add more operations as they're implemented
        }

        if operation_name not in method_map:
            return {"success": False, "error": f"CoreWriter operation not implemented: {operation_name}"}

        # Execute via CoreWriter method
        cw_method = method_map[operation_name]
        return cw_method(**kwargs)

    def _update_performance_stats(self, method: str, execution_time: float, success: bool):
        """Update performance statistics."""
        stats = self.performance_stats[method]
        stats['count'] += 1
        stats['total_time'] += execution_time
        if not success:
            stats['errors'] += 1

    def get_performance_summary(self) -> Dict[str, Any]:
        """Get performance comparison between API and CoreWriter."""
        summary = {}

        for method, stats in self.performance_stats.items():
            if stats['count'] > 0:
                avg_time = stats['total_time'] / stats['count']
                error_rate = stats['errors'] / stats['count']
                summary[method] = {
                    'operations': stats['count'],
                    'avg_execution_time': round(avg_time, 3),
                    'error_rate': round(error_rate * 100, 2),
                    'total_time': round(stats['total_time'], 2)
                }
            else:
                summary[method] = {'operations': 0, 'avg_execution_time': 0, 'error_rate': 0}

        # Calculate performance improvement if both methods have data
        if summary.get('api', {}).get('operations', 0) > 0 and summary.get('corewriter', {}).get('operations', 0) > 0:
            api_time = summary['api']['avg_execution_time']
            cw_time = summary['corewriter']['avg_execution_time']

            if api_time > 0:
                improvement = ((api_time - cw_time) / api_time) * 100
                summary['improvement'] = {
                    'speed_improvement_pct': round(improvement, 1),
                    'faster_method': 'CoreWriter' if improvement > 0 else 'API'
                }

        return summary

    def reset_performance_stats(self):
        """Reset performance tracking."""
        for method in self.performance_stats:
            self.performance_stats[method] = {'count': 0, 'total_time': 0, 'errors': 0}