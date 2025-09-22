// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

import "./interfaces/ICoreWriter.sol";
import "./PositionMonitor.sol";

/**
 * @title FundingArbitrageBot
 * @dev Minimal automated funding arbitrage using CoreWriter
 * Sends rebalancing actions to HyperCore when delta neutrality is broken
 */
contract FundingArbitrageBot {
    // CoreWriter contract address
    address constant CORE_WRITER = 0x3333333333333333333333333333333333333333;

    // Position monitor contract
    PositionMonitor public immutable monitor;

    // Owner of the bot
    address public owner;

    // Events
    event RebalanceExecuted(address indexed user, uint16 perpIndex, bytes action);
    event EmergencyStopExecuted(address indexed user, uint16 perpIndex);
    event USDTConversionExecuted(uint256 amount);

    // Modifiers
    modifier onlyOwner() {
        require(msg.sender == owner, "Only owner");
        _;
    }

    constructor(address _monitor) {
        owner = msg.sender;
        monitor = PositionMonitor(_monitor);
    }

    /**
     * @dev Convert USDT to USDC using CoreWriter
     * @param amount Amount of USDT to convert
     * @param slippageBps Slippage tolerance in basis points
     */
    function convertUSDTtoUSDC(uint256 amount, uint16 slippageBps) external onlyOwner {
        // Encode spot trade action for USDT→USDC
        bytes memory action = _encodeSpotTradeAction(
            166,  // @166 market index for USDT0/USDC
            false, // sell USDT for USDC
            amount,
            slippageBps
        );

        // Send action via CoreWriter
        ICoreWriter(CORE_WRITER).sendRawAction(action);

        emit USDTConversionExecuted(amount);
    }

    /**
     * @dev Execute internal transfer between wallets
     * @param amount Amount to transfer
     * @param toPerp True for spot→perp, false for perp→spot
     */
    function executeInternalTransfer(uint64 amount, bool toPerp) external onlyOwner {
        // Encode USD class transfer action
        bytes memory action = _encodeInternalTransferAction(amount, toPerp);

        // Send action via CoreWriter
        ICoreWriter(CORE_WRITER).sendRawAction(action);
    }

    /**
     * @dev Check and rebalance position if needed
     * @param perpIndex The perpetual asset index
     * @param tokenIndex The spot token index
     */
    function checkAndRebalance(uint16 perpIndex, uint64 tokenIndex) external onlyOwner {
        // Check delta using monitor contract
        (bool isNeutral, uint256 deltaPercent) = monitor.checkDeltaNeutrality(
            owner,
            perpIndex,
            tokenIndex
        );

        if (!isNeutral) {
            // Calculate rebalancing needed
            bytes memory rebalanceAction = _calculateRebalanceAction(
                perpIndex,
                tokenIndex,
                deltaPercent
            );

            // Execute rebalance via CoreWriter
            ICoreWriter(CORE_WRITER).sendRawAction(rebalanceAction);

            emit RebalanceExecuted(owner, perpIndex, rebalanceAction);
        }
    }

    /**
     * @dev Emergency stop-loss trigger
     * @param perpIndex The perpetual asset index
     */
    function emergencyStopLoss(uint16 perpIndex) external onlyOwner {
        // Check liquidation risk
        (uint256 marginRatio, bool isAtRisk) = monitor.checkLiquidationRisk(owner, perpIndex);

        require(isAtRisk, "Not at risk");

        // Encode emergency close action
        bytes memory closeAction = _encodeEmergencyCloseAction(perpIndex);

        // Execute via CoreWriter
        ICoreWriter(CORE_WRITER).sendRawAction(closeAction);

        emit EmergencyStopExecuted(owner, perpIndex);
    }

    /**
     * @dev Encode spot trade action for CoreWriter
     */
    function _encodeSpotTradeAction(
        uint16 marketIndex,
        bool isBuy,
        uint256 size,
        uint16 slippageBps
    ) private pure returns (bytes memory) {
        // Action structure:
        // Byte 1: Encoding version (0x01)
        // Bytes 2-4: Action ID (0x000001 for spot trade)
        // Remaining: Action-specific data

        bytes memory action = new bytes(32);
        action[0] = 0x01; // Version
        action[1] = 0x00;
        action[2] = 0x00;
        action[3] = 0x01; // Spot trade action ID

        // Pack market index (2 bytes)
        action[4] = bytes1(uint8(marketIndex >> 8));
        action[5] = bytes1(uint8(marketIndex));

        // Pack side (1 byte)
        action[6] = isBuy ? 0x01 : 0x00;

        // Pack size (8 bytes)
        uint64 size64 = uint64(size);
        for (uint i = 0; i < 8; i++) {
            action[7 + i] = bytes1(uint8(size64 >> (56 - i * 8)));
        }

        // Pack slippage (2 bytes)
        action[15] = bytes1(uint8(slippageBps >> 8));
        action[16] = bytes1(uint8(slippageBps));

        return action;
    }

    /**
     * @dev Encode internal transfer action
     */
    function _encodeInternalTransferAction(uint64 amount, bool toPerp) private pure returns (bytes memory) {
        bytes memory action = new bytes(16);
        action[0] = 0x01; // Version
        action[1] = 0x00;
        action[2] = 0x00;
        action[3] = 0x02; // Internal transfer action ID

        // Pack amount (8 bytes)
        for (uint i = 0; i < 8; i++) {
            action[4 + i] = bytes1(uint8(amount >> (56 - i * 8)));
        }

        // Pack direction (1 byte)
        action[12] = toPerp ? 0x01 : 0x00;

        return action;
    }

    /**
     * @dev Calculate rebalancing action based on delta
     */
    function _calculateRebalanceAction(
        uint16 perpIndex,
        uint64 tokenIndex,
        uint256 deltaPercent
    ) private view returns (bytes memory) {
        // Simplified rebalancing logic
        // In production, this would calculate exact sizes needed

        // For now, just return a placeholder action
        return _encodeInternalTransferAction(1000000, true); // Transfer $1 to perp
    }

    /**
     * @dev Encode emergency close action
     */
    function _encodeEmergencyCloseAction(uint16 perpIndex) private pure returns (bytes memory) {
        bytes memory action = new bytes(8);
        action[0] = 0x01; // Version
        action[1] = 0x00;
        action[2] = 0x00;
        action[3] = 0x05; // Close position action ID

        // Pack perp index (2 bytes)
        action[4] = bytes1(uint8(perpIndex >> 8));
        action[5] = bytes1(uint8(perpIndex));

        return action;
    }
}