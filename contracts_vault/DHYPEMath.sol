// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

/**
 * @title DHYPEMath
 * @notice Math utilities for dHYPE token calculations
 * @dev Provides safe math operations for price calculations, fees, and token amounts
 */
library DHYPEMath {
    // Constants
    uint256 public constant PRECISION = 1e18;
    uint256 public constant BASIS_POINTS = 10000; // 100.00%
    uint256 public constant PERCENTAGE_PRECISION = 1e18; // For percentage calculations

    // Custom errors
    error DivisionByZero();
    error InvalidPercentage();
    error Overflow();
    error InvalidBasisPoints();

    /**
     * @notice Calculate dHYPE tokens to mint based on USDT0 amount and price
     * @param usdt0Amount Amount of USDT0 being deposited (6 decimals)
     * @param navPrice Current NAV price per token (18 decimals)
     * @return dhypeAmount Amount of dHYPE tokens to mint (18 decimals)
     */
    function calculateTokensToMint(
        uint256 usdt0Amount,
        uint256 navPrice
    ) internal pure returns (uint256 dhypeAmount) {
        if (navPrice == 0) revert DivisionByZero();
        
        // Scale USDT0 from 6 decimals to 18 decimals, then calculate dHYPE amount
        // dHYPE amount = (USDT0 amount * 1e12 * PRECISION) / NAV price
        dhypeAmount = (usdt0Amount * 1e12 * PRECISION) / navPrice;
    }

    /**
     * @notice Calculate USDT0 to return based on dHYPE amount and price
     * @param dhypeAmount Amount of dHYPE tokens being redeemed (18 decimals)
     * @param navPrice Current NAV price per token (18 decimals)
     * @return usdt0Amount Amount of USDT0 to return (6 decimals)
     */
    function calculateUsdt0ToReturn(
        uint256 dhypeAmount,
        uint256 navPrice
    ) internal pure returns (uint256 usdt0Amount) {
        // USDT0 amount = (dHYPE amount * NAV price) / PRECISION / 1e12
        // Scale down from 18 decimals to 6 decimals
        usdt0Amount = (dhypeAmount * navPrice) / PRECISION / 1e12;
    }

    /**
     * @notice Calculate fee amount based on principal and fee rate
     * @param principal The principal amount
     * @param feeInBasisPoints Fee rate in basis points (e.g., 50 = 0.5%)
     * @return feeAmount The calculated fee amount
     */
    function calculateFee(
        uint256 principal,
        uint256 feeInBasisPoints
    ) internal pure returns (uint256 feeAmount) {
        if (feeInBasisPoints > BASIS_POINTS) revert InvalidBasisPoints();
        
        feeAmount = (principal * feeInBasisPoints) / BASIS_POINTS;
    }

    /**
     * @notice Calculate percentage change between two prices
     * @param oldPrice The original price
     * @param newPrice The new price
     * @return percentageChange Signed percentage change (18 decimals)
     */
    function calculatePercentageChange(
        uint256 oldPrice,
        uint256 newPrice
    ) internal pure returns (int256 percentageChange) {
        if (oldPrice == 0) revert DivisionByZero();
        
        if (newPrice >= oldPrice) {
            // Positive change
            uint256 increase = newPrice - oldPrice;
            percentageChange = int256((increase * PERCENTAGE_PRECISION) / oldPrice);
        } else {
            // Negative change
            uint256 decrease = oldPrice - newPrice;
            percentageChange = -int256((decrease * PERCENTAGE_PRECISION) / oldPrice);
        }
    }

    /**
     * @notice Check if price change is within allowed deviation
     * @param oldPrice The original price
     * @param newPrice The proposed new price
     * @param maxDeviationPercent Maximum allowed deviation (18 decimals, e.g., 35e18 = 35%)
     * @return isWithinLimits True if change is within limits
     */
    function isWithinDeviationLimits(
        uint256 oldPrice,
        uint256 newPrice,
        uint256 maxDeviationPercent
    ) internal pure returns (bool isWithinLimits) {
        if (oldPrice == 0) return true; // First price update
        
        int256 change = calculatePercentageChange(oldPrice, newPrice);
        uint256 absChange = change >= 0 ? uint256(change) : uint256(-change);
        
        isWithinLimits = absChange <= maxDeviationPercent;
    }

    /**
     * @notice Calculate safe multiplication with overflow protection
     * @param a First number
     * @param b Second number
     * @return result The multiplication result
     */
    function safeMul(uint256 a, uint256 b) internal pure returns (uint256 result) {
        if (a == 0) return 0;
        
        result = a * b;
        if (result / a != b) revert Overflow();
    }

    /**
     * @notice Calculate safe division with zero protection
     * @param a Dividend
     * @param b Divisor
     * @return result The division result
     */
    function safeDiv(uint256 a, uint256 b) internal pure returns (uint256 result) {
        if (b == 0) revert DivisionByZero();
        result = a / b;
    }

    /**
     * @notice Convert basis points to percentage (18 decimals)
     * @param basisPoints Value in basis points (e.g., 50 = 0.5%)
     * @return percentage Percentage in 18 decimals
     */
    function basisPointsToPercentage(uint256 basisPoints) internal pure returns (uint256 percentage) {
        if (basisPoints > BASIS_POINTS) revert InvalidBasisPoints();
        percentage = (basisPoints * PERCENTAGE_PRECISION) / BASIS_POINTS;
    }

    /**
     * @notice Convert percentage to basis points
     * @param percentage Percentage in 18 decimals
     * @return basisPoints Value in basis points
     */
    function percentageToBasisPoints(uint256 percentage) internal pure returns (uint256 basisPoints) {
        if (percentage > PERCENTAGE_PRECISION) revert InvalidPercentage();
        basisPoints = (percentage * BASIS_POINTS) / PERCENTAGE_PRECISION;
    }

    /**
     * @notice Calculate compound interest approximation
     * @param principal Principal amount
     * @param rate Annual rate (18 decimals, e.g., 0.185e18 = 18.5%)
     * @param timeInSeconds Time period in seconds
     * @return finalAmount Amount after compound interest
     */
    function calculateCompoundInterest(
        uint256 principal,
        uint256 rate,
        uint256 timeInSeconds
    ) internal pure returns (uint256 finalAmount) {
        if (rate == 0 || timeInSeconds == 0) return principal;
        
        // Simple approximation: A = P * (1 + r * t)
        // For more accurate compound interest, use exponential functions
        uint256 interest = (principal * rate * timeInSeconds) / (365 days * PRECISION);
        finalAmount = principal + interest;
    }

    /**
     * @notice Calculate minimum of two numbers
     * @param a First number
     * @param b Second number
     * @return result The minimum value
     */
    function min(uint256 a, uint256 b) internal pure returns (uint256 result) {
        result = a < b ? a : b;
    }

    /**
     * @notice Calculate maximum of two numbers
     * @param a First number
     * @param b Second number
     * @return result The maximum value
     */
    function max(uint256 a, uint256 b) internal pure returns (uint256 result) {
        result = a > b ? a : b;
    }
}