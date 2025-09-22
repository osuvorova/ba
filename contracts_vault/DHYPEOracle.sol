// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

import "@openzeppelin/contracts-upgradeable/proxy/utils/Initializable.sol";
import "../interfaces/IDHYPEOracle.sol";
import "../interfaces/IBasisAccessControl.sol";
import "../core/BasisAccessControl.sol";
import "../libraries/DHYPEMath.sol";

/**
 * @title DHYPEOracle
 * @notice Price oracle for dHYPE token NAV management
 * @dev Handles secure price updates with deviation limits and cooldowns
 */
contract DHYPEOracle is Initializable, IDHYPEOracle {
    using DHYPEMath for uint256;

    // Access control
    IBasisAccessControl public accessControl;

    // Price data
    struct PriceData {
        uint256 price;
        uint256 timestamp;
        string reason;
    }

    PriceData public currentPriceData;
    PriceData public previousPriceData;

    // Configuration
    uint256 public maxDeviation; // Maximum price change percentage (18 decimals)
    uint256 public minPrice; // Minimum allowed price
    uint256 public maxPrice; // Maximum allowed price
    uint256 public updateCooldown; // Minimum time between updates
    uint256 public lastUpdateTime;

    // Constants
    uint256 public constant DEFAULT_MAX_DEVIATION = 35e18; // 35%
    uint256 public constant DEFAULT_MIN_PRICE = 1e15; // $0.001
    uint256 public constant DEFAULT_MAX_PRICE = 1000e18; // $1000
    uint256 public constant DEFAULT_COOLDOWN = 1 hours;

    // Events
    event PriceUpdateCooldownChanged(uint256 newCooldown, uint256 oldCooldown);

    // Modifiers
    modifier onlyPriceManager() {
        if (!accessControl.hasRole(BasisAccessControl(address(accessControl)).PRICE_MANAGER_ROLE(), msg.sender)) {
            revert UnauthorizedPriceUpdate();
        }
        _;
    }

    modifier onlyAdmin() {
        if (!accessControl.hasRole(BasisAccessControl(address(accessControl)).DEFAULT_ADMIN_ROLE(), msg.sender)) {
            revert UnauthorizedPriceUpdate();
        }
        _;
    }

    /// @custom:oz-upgrades-unsafe-allow constructor
    constructor() {
        // _disableInitializers(); // Commented out for testing
    }

    /**
     * @notice Initialize the oracle contract
     * @param _accessControl Address of access control contract
     * @param _initialPrice Initial NAV price (18 decimals)
     */
    function initialize(
        address _accessControl,
        uint256 _initialPrice
    ) public initializer {
        if (_accessControl == address(0)) revert InvalidPrice();
        if (_initialPrice == 0) revert InvalidPrice();
        
        accessControl = IBasisAccessControl(_accessControl);
        
        // Set initial price
        currentPriceData = PriceData({
            price: _initialPrice,
            timestamp: block.timestamp,
            reason: "Initial price setting"
        });
        
        // Set default configuration
        maxDeviation = DEFAULT_MAX_DEVIATION;
        minPrice = DEFAULT_MIN_PRICE;
        maxPrice = DEFAULT_MAX_PRICE;
        updateCooldown = DEFAULT_COOLDOWN;
        lastUpdateTime = block.timestamp;
        
        emit PriceUpdated(_initialPrice, 0, block.timestamp, msg.sender);
    }

    /**
     * @inheritdoc IDHYPEOracle
     */
    function updatePrice(uint256 newPrice, string calldata reason) external override onlyPriceManager {
        if (newPrice == 0) revert InvalidPrice();
        if (!_canUpdateNow()) {
            revert PriceUpdateTooSoon(getUpdateCooldownRemaining());
        }
        
        // Check price bounds
        if (newPrice < minPrice || newPrice > maxPrice) {
            revert InvalidPriceRange(newPrice, minPrice, maxPrice);
        }
        
        // Check deviation limits (skip for first update)
        if (currentPriceData.price != 0) {
            if (!DHYPEMath.isWithinDeviationLimits(currentPriceData.price, newPrice, maxDeviation)) {
                int256 change = DHYPEMath.calculatePercentageChange(currentPriceData.price, newPrice);
                uint256 absChange = change >= 0 ? uint256(change) : uint256(-change);
                revert PriceDeviationTooHigh(absChange, maxDeviation);
            }
        }
        
        // Store previous price
        previousPriceData = currentPriceData;
        
        // Update current price
        currentPriceData = PriceData({
            price: newPrice,
            timestamp: block.timestamp,
            reason: reason
        });
        
        lastUpdateTime = block.timestamp;
        
        emit PriceUpdated(newPrice, previousPriceData.price, block.timestamp, msg.sender);
    }

    /**
     * @inheritdoc IDHYPEOracle
     */
    function getCurrentPrice() external view override returns (uint256, uint256) {
        return (currentPriceData.price, currentPriceData.timestamp);
    }

    /**
     * @inheritdoc IDHYPEOracle
     */
    function getPreviousPrice() external view override returns (uint256, uint256) {
        return (previousPriceData.price, previousPriceData.timestamp);
    }

    /**
     * @inheritdoc IDHYPEOracle
     */
    function calculatePriceChange(uint256 newPrice) external view override returns (int256) {
        if (currentPriceData.price == 0) return 0;
        return DHYPEMath.calculatePercentageChange(currentPriceData.price, newPrice);
    }

    /**
     * @inheritdoc IDHYPEOracle
     */
    function canUpdatePrice(uint256 newPrice) external view override returns (bool) {
        if (newPrice == 0) return false;
        if (!_canUpdateNow()) return false;
        if (newPrice < minPrice || newPrice > maxPrice) return false;
        
        // Check deviation (skip for first update)
        if (currentPriceData.price != 0) {
            return DHYPEMath.isWithinDeviationLimits(currentPriceData.price, newPrice, maxDeviation);
        }
        
        return true;
    }

    /**
     * @inheritdoc IDHYPEOracle
     */
    function getMaxDeviation() external view override returns (uint256) {
        return maxDeviation;
    }

    /**
     * @inheritdoc IDHYPEOracle
     */
    function getPriceBounds() external view override returns (uint256, uint256) {
        return (minPrice, maxPrice);
    }

    /**
     * @inheritdoc IDHYPEOracle
     */
    function getUpdateCooldownRemaining() public view override returns (uint256) {
        if (!_canUpdateNow()) {
            return (lastUpdateTime + updateCooldown) - block.timestamp;
        }
        return 0;
    }

    /**
     * @inheritdoc IDHYPEOracle
     */
    function setMaxDeviation(uint256 newMaxDeviation) external override onlyAdmin {
        if (newMaxDeviation > 100e18) revert InvalidPrice(); // Max 100% deviation
        
        uint256 oldDeviation = maxDeviation;
        maxDeviation = newMaxDeviation;
        
        emit MaxDeviationUpdated(newMaxDeviation, oldDeviation);
    }

    /**
     * @inheritdoc IDHYPEOracle
     */
    function setPriceBounds(uint256 newMinPrice, uint256 newMaxPrice) external override onlyAdmin {
        if (newMinPrice == 0 || newMaxPrice == 0 || newMinPrice >= newMaxPrice) {
            revert InvalidPrice();
        }
        
        minPrice = newMinPrice;
        maxPrice = newMaxPrice;
        
        emit PriceBoundsUpdated(newMinPrice, newMaxPrice);
    }

    /**
     * @notice Set price update cooldown period (only admin)
     * @param newCooldown New cooldown period in seconds
     */
    function setUpdateCooldown(uint256 newCooldown) external onlyAdmin {
        if (newCooldown > 24 hours) revert InvalidPrice(); // Max 24 hour cooldown
        
        uint256 oldCooldown = updateCooldown;
        updateCooldown = newCooldown;
        
        emit PriceUpdateCooldownChanged(newCooldown, oldCooldown);
    }

    /**
     * @notice Get current price data with reason
     * @return price Current price
     * @return timestamp Last update timestamp
     * @return reason Reason for last update
     */
    function getCurrentPriceData() external view returns (uint256 price, uint256 timestamp, string memory reason) {
        return (currentPriceData.price, currentPriceData.timestamp, currentPriceData.reason);
    }

    /**
     * @notice Get previous price data with reason
     * @return price Previous price
     * @return timestamp Previous update timestamp
     * @return reason Reason for previous update
     */
    function getPreviousPriceData() external view returns (uint256 price, uint256 timestamp, string memory reason) {
        return (previousPriceData.price, previousPriceData.timestamp, previousPriceData.reason);
    }

    /**
     * @notice Emergency price update (bypasses cooldown, only admin)
     * @param newPrice New price to set
     * @param reason Reason for emergency update
     */
    function emergencyPriceUpdate(uint256 newPrice, string calldata reason) external onlyAdmin {
        if (newPrice == 0) revert InvalidPrice();
        if (newPrice < minPrice || newPrice > maxPrice) {
            revert InvalidPriceRange(newPrice, minPrice, maxPrice);
        }
        
        // Store previous price
        previousPriceData = currentPriceData;
        
        // Update current price
        currentPriceData = PriceData({
            price: newPrice,
            timestamp: block.timestamp,
            reason: string(abi.encodePacked("EMERGENCY: ", reason))
        });
        
        lastUpdateTime = block.timestamp;
        
        emit PriceUpdated(newPrice, previousPriceData.price, block.timestamp, msg.sender);
    }

    // Internal functions
    function _canUpdateNow() internal view returns (bool) {
        return block.timestamp >= lastUpdateTime + updateCooldown;
    }

    /**
     * @dev This empty reserved space is put in place to allow future versions to add new
     * variables without shifting down storage in the inheritance chain.
     */
    uint256[40] private __gap;
}