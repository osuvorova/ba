// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

/**
 * @title ICoreWriter
 * @dev Interface for CoreWriter contract at 0x3333333333333333333333333333333333333333
 */
interface ICoreWriter {
    /**
     * @dev Send raw action to HyperCore
     * @param action Encoded action data following Hyperliquid action format
     */
    function sendRawAction(bytes calldata action) external;
}