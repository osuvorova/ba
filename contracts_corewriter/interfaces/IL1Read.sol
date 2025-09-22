// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

/**
 * @title IL1Read
 * @dev Interface for L1Read precompiles from the provided L1Read.sol
 * Minimal subset needed for funding arbitrage bot
 */
interface IL1Read {
    struct Position {
        int64 szi;
        uint64 entryNtl;
        int64 isolatedRawUsd;
        uint32 leverage;
        bool isIsolated;
    }

    struct SpotBalance {
        uint64 total;
        uint64 hold;
        uint64 entryNtl;
    }

    struct AccountMarginSummary {
        int64 accountValue;
        uint64 marginUsed;
        uint64 ntlPos;
        int64 rawUsd;
    }

    function position(address user, uint16 perp) external view returns (Position memory);
    function spotBalance(address user, uint64 token) external view returns (SpotBalance memory);
    function markPx(uint32 index) external view returns (uint64);
    function oraclePx(uint32 index) external view returns (uint64);
    function accountMarginSummary(uint32 perp_dex_index, address user) external view returns (AccountMarginSummary memory);
}