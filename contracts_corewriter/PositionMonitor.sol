// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

import "./interfaces/IL1Read.sol";
import "./interfaces/ICoreWriter.sol";

/**
 * @title PositionMonitor
 * @dev Minimal contract for monitoring delta-neutral positions using precompiles
 * Uses L1Read precompiles to get real-time position data
 */
contract PositionMonitor {
    // L1Read precompile addresses
    address constant POSITION_PRECOMPILE = 0x0000000000000000000000000000000000000800;
    address constant SPOT_BALANCE_PRECOMPILE = 0x0000000000000000000000000000000000000801;
    address constant MARK_PX_PRECOMPILE = 0x0000000000000000000000000000000000000806;
    address constant ORACLE_PX_PRECOMPILE = 0x0000000000000000000000000000000000000807;

    // Events
    event DeltaCalculated(address indexed user, uint16 indexed perp, uint256 deltaPercent);
    event RebalanceNeeded(address indexed user, uint16 indexed perp, uint256 deltaPercent);
    event LiquidationWarning(address indexed user, uint16 indexed perp, uint256 marginRatio);

    // Delta neutrality threshold (0.1% = 10 basis points)
    uint256 public constant DELTA_THRESHOLD_BPS = 10;

    // Liquidation warning threshold (15% margin ratio)
    uint256 public constant LIQUIDATION_WARNING_PCT = 15;

    /**
     * @dev Check delta neutrality for a user's position
     * @param user The user's address
     * @param perpIndex The perpetual asset index
     * @param tokenIndex The spot token index
     * @return isNeutral Whether position is delta neutral
     * @return deltaPercent The delta percentage (basis points)
     */
    function checkDeltaNeutrality(
        address user,
        uint16 perpIndex,
        uint64 tokenIndex
    ) external view returns (bool isNeutral, uint256 deltaPercent) {
        // Get perpetual position via precompile
        IL1Read.Position memory perpPosition = IL1Read(POSITION_PRECOMPILE).position(user, perpIndex);
        int64 perpSize = perpPosition.szi;

        // Get spot balance via precompile
        IL1Read.SpotBalance memory spotBalance = IL1Read(SPOT_BALANCE_PRECOMPILE).spotBalance(user, tokenIndex);
        uint64 spotSize = spotBalance.total;

        // Calculate delta
        // Delta = |spot_size + perp_size| / spot_size * 10000 (basis points)
        if (spotSize == 0) {
            return (perpSize == 0, perpSize == 0 ? 0 : 1000000);
        }

        // Handle negative perp positions (shorts)
        uint256 absoluteDelta;
        if (perpSize < 0) {
            // Short position
            uint256 absPerpSize = uint256(uint64(-perpSize));
            if (spotSize >= absPerpSize) {
                absoluteDelta = spotSize - absPerpSize;
            } else {
                absoluteDelta = absPerpSize - spotSize;
            }
        } else {
            // Long position (shouldn't happen in delta-neutral)
            absoluteDelta = spotSize + uint256(uint64(perpSize));
        }

        deltaPercent = (absoluteDelta * 10000) / spotSize;
        isNeutral = deltaPercent <= DELTA_THRESHOLD_BPS;

        emit DeltaCalculated(user, perpIndex, deltaPercent);

        if (!isNeutral) {
            emit RebalanceNeeded(user, perpIndex, deltaPercent);
        }
    }

    /**
     * @dev Get current oracle price for an asset
     * @param priceIndex The price feed index
     * @return price The current price with 8 decimal precision
     */
    function getOraclePrice(uint32 priceIndex) external view returns (uint64 price) {
        price = IL1Read(ORACLE_PX_PRECOMPILE).oraclePx(priceIndex);
    }

    /**
     * @dev Monitor liquidation risk
     * @param user The user's address
     * @param perpIndex The perpetual asset index
     * @return marginRatio Current margin ratio percentage
     * @return isAtRisk Whether position is at liquidation risk
     */
    function checkLiquidationRisk(
        address user,
        uint16 perpIndex
    ) external returns (uint256 marginRatio, bool isAtRisk) {
        // Get account margin summary
        IL1Read.AccountMarginSummary memory marginSummary = IL1Read(0x000000000000000000000000000000000000080F)
            .accountMarginSummary(0, user);

        // Calculate margin ratio
        if (marginSummary.accountValue <= 0) {
            marginRatio = 100; // Max risk if no value
            isAtRisk = true;
        } else {
            marginRatio = (uint256(marginSummary.marginUsed) * 100) / uint256(uint64(marginSummary.accountValue));
            isAtRisk = marginRatio >= LIQUIDATION_WARNING_PCT;
        }

        if (isAtRisk) {
            emit LiquidationWarning(user, perpIndex, marginRatio);
        }

        return (marginRatio, isAtRisk);
    }
}