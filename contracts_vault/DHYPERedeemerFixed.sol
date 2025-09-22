// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

import "@openzeppelin/contracts-upgradeable/proxy/utils/Initializable.sol";
import "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import "@openzeppelin/contracts-upgradeable/utils/ReentrancyGuardUpgradeable.sol";
import "../interfaces/IDHYPERedeemer.sol";
import "../interfaces/IDHYPEToken.sol";
import "../interfaces/IDHYPEOracle.sol";
import "../interfaces/IBasisAccessControl.sol";
import "../core/BasisAccessControl.sol";
import "../libraries/DHYPEMath.sol";

/**
 * @title DHYPERedeemerFixed
 * @notice Fixed version of DHYPERedeemer that properly handles liquidity from provider
 * @dev Manages dHYPE burning and USDT0 withdrawals with proper liquidity management
 */
contract DHYPERedeemerFixed is Initializable, ReentrancyGuardUpgradeable, IDHYPERedeemer {
    using SafeERC20 for IERC20;
    using DHYPEMath for uint256;

    // Core contracts
    IBasisAccessControl public accessControl;
    IDHYPEToken public dhypeToken;
    IDHYPEOracle public priceOracle;
    IERC20 public usdt0Token;

    // Configuration
    address public liquidityProvider;
    address public feeReceiver;
    
    uint256 public minRedemptionAmount;
    uint256 public maxDailyRedemption;
    uint256 public redemptionFee; // In basis points (e.g., 50 = 0.5%)
    
    bool public redemptionEnabled;
    uint256 public totalRedeemed; // Track total dHYPE redeemed
    uint256 public totalUsdt0Withdrawn; // Track total USDT0 withdrawn

    // Daily limits
    mapping(uint256 => uint256) public dailyRedemptions; // day => total redeemed
    
    // User tracking
    mapping(address => uint256) public userTotalRedeemed;
    mapping(address => uint256) public userTotalWithdrawn;

    // Liquidity management
    uint256 public emergencyReserveRatio; // Basis points (e.g., 1000 = 10%)
    uint256 public liquidityBuffer; // Additional USDT0 buffer
    
    // Constants
    uint256 public constant MAX_REDEMPTION_FEE = 1000; // 10% max fee
    uint256 public constant PRICE_STALENESS_THRESHOLD = 24 hours;
    uint256 public constant MAX_EMERGENCY_RESERVE = 5000; // 50% max reserve

    // Events
    event RedemptionEnabledChanged(bool enabled, address indexed operator);
    event EmergencyReserveRatioChanged(uint256 newRatio, uint256 oldRatio);
    event LiquidityBufferChanged(uint256 newBuffer, uint256 oldBuffer);

    // Modifiers
    modifier onlyAdmin() {
        if (!accessControl.hasRole(BasisAccessControl(address(accessControl)).DEFAULT_ADMIN_ROLE(), msg.sender)) {
            revert InvalidLiquidityProvider();
        }
        _;
    }

    modifier onlyLiquidityProvider() {
        if (msg.sender != liquidityProvider && 
            !accessControl.hasRole(BasisAccessControl(address(accessControl)).DEFAULT_ADMIN_ROLE(), msg.sender)) {
            revert InvalidLiquidityProvider();
        }
        _;
    }

    modifier whenRedemptionEnabled() {
        if (!redemptionEnabled) revert RedemptionPaused();
        _;
    }

    /// @custom:oz-upgrades-unsafe-allow constructor
    constructor() {
        // _disableInitializers(); // Commented out for testing
    }

    /**
     * @notice Initialize the redeemer contract
     * @param _accessControl Address of access control contract
     * @param _dhypeToken Address of dHYPE token contract
     * @param _priceOracle Address of price oracle contract
     * @param _usdt0Token Address of USDT0 token contract
     * @param _liquidityProvider Address that provides USDT0 liquidity
     * @param _feeReceiver Address that receives fees
     */
    function initialize(
        address _accessControl,
        address _dhypeToken,
        address _priceOracle,
        address _usdt0Token,
        address _liquidityProvider,
        address _feeReceiver
    ) public initializer {
        if (_accessControl == address(0) || _dhypeToken == address(0) || 
            _priceOracle == address(0) || _usdt0Token == address(0) ||
            _liquidityProvider == address(0) || _feeReceiver == address(0)) {
            revert InvalidLiquidityProvider();
        }

        __ReentrancyGuard_init();

        accessControl = IBasisAccessControl(_accessControl);
        dhypeToken = IDHYPEToken(_dhypeToken);
        priceOracle = IDHYPEOracle(_priceOracle);
        usdt0Token = IERC20(_usdt0Token);
        liquidityProvider = _liquidityProvider;
        feeReceiver = _feeReceiver;

        // Set default configuration
        minRedemptionAmount = 1e18; // 1 dHYPE minimum
        maxDailyRedemption = 5000000e6; // 5M USDT0 daily (using 6 decimals for USDT0)
        redemptionFee = 50; // 0.5%
        emergencyReserveRatio = 1000; // 10%
        redemptionEnabled = true;
    }

    /**
     * @inheritdoc IDHYPERedeemer
     */
    function redeemTokens(
        uint256 dhypeAmount,
        uint256 minUsdt0Amount
    ) external override nonReentrant whenRedemptionEnabled returns (uint256 usdt0Amount) {
        if (dhypeAmount < minRedemptionAmount) {
            revert InvalidRedemptionAmount(dhypeAmount, minRedemptionAmount, type(uint256).max);
        }

        // Check user balance
        if (dhypeToken.balanceOf(msg.sender) < dhypeAmount) {
            revert InsufficientTokenBalance(dhypeAmount, dhypeToken.balanceOf(msg.sender));
        }

        // Get current price from oracle
        (uint256 navPrice, uint256 priceTimestamp) = priceOracle.getCurrentPrice();
        if (block.timestamp - priceTimestamp > PRICE_STALENESS_THRESHOLD) {
            revert PriceStale();
        }

        // Calculate USDT0 amount and fees
        uint256 grossUsdt0 = dhypeAmount.calculateUsdt0ToReturn(navPrice);
        uint256 feeAmount = grossUsdt0.calculateFee(redemptionFee);
        usdt0Amount = grossUsdt0 - feeAmount;

        // Check slippage protection
        if (usdt0Amount < minUsdt0Amount) {
            revert InvalidRedemptionAmount(usdt0Amount, minUsdt0Amount, type(uint256).max);
        }

        // Check daily limits (in USDT0 terms)
        uint256 today = block.timestamp / 1 days;
        if (dailyRedemptions[today] + grossUsdt0 > maxDailyRedemption) {
            revert DailyLimitExceeded(grossUsdt0, maxDailyRedemption - dailyRedemptions[today]);
        }

        // Check liquidity availability (from liquidity provider)
        uint256 availableLiquidity = getAvailableLiquidity();
        if (availableLiquidity < usdt0Amount + feeAmount) {
            revert InsufficientLiquidity(usdt0Amount + feeAmount, availableLiquidity);
        }

        // First transfer dHYPE from user to this contract
        require(
            IERC20(address(dhypeToken)).transferFrom(msg.sender, address(this), dhypeAmount),
            "dHYPE transfer failed"
        );

        // Then burn the dHYPE tokens
        dhypeToken.destroy(address(this), dhypeAmount);

        // Transfer USDT0 from liquidity provider to user
        usdt0Token.safeTransferFrom(liquidityProvider, msg.sender, usdt0Amount);

        // Transfer fee from liquidity provider to fee receiver
        if (feeAmount > 0) {
            usdt0Token.safeTransferFrom(liquidityProvider, feeReceiver, feeAmount);
        }

        // Update tracking
        dailyRedemptions[today] += grossUsdt0;
        totalRedeemed += dhypeAmount;
        totalUsdt0Withdrawn += usdt0Amount;
        userTotalRedeemed[msg.sender] += dhypeAmount;
        userTotalWithdrawn[msg.sender] += usdt0Amount;

        emit TokensRedeemed(msg.sender, dhypeAmount, usdt0Amount, feeAmount, navPrice, block.timestamp);
        
        return usdt0Amount;
    }

    /**
     * @inheritdoc IDHYPERedeemer
     */
    function previewRedemption(uint256 dhypeAmount) 
        external 
        view 
        override 
        returns (uint256 usdt0Amount, uint256 feeAmount, uint256 priceUsed) 
    {
        (priceUsed,) = priceOracle.getCurrentPrice();
        
        uint256 grossUsdt0 = dhypeAmount.calculateUsdt0ToReturn(priceUsed);
        feeAmount = grossUsdt0.calculateFee(redemptionFee);
        usdt0Amount = grossUsdt0 - feeAmount;
        
        return (usdt0Amount, feeAmount, priceUsed);
    }

    /**
     * @inheritdoc IDHYPERedeemer
     */
    function getRedemptionLimits() external view override returns (uint256, uint256) {
        return (minRedemptionAmount, maxDailyRedemption);
    }

    /**
     * @inheritdoc IDHYPERedeemer
     */
    function getRedemptionFee() external view override returns (uint256) {
        return redemptionFee;
    }

    /**
     * @inheritdoc IDHYPERedeemer
     */
    function getAvailableLiquidity() public view override returns (uint256) {
        // Check liquidity provider's balance and allowance
        uint256 providerBalance = usdt0Token.balanceOf(liquidityProvider);
        uint256 providerAllowance = usdt0Token.allowance(liquidityProvider, address(this));
        
        // Available liquidity is the minimum of balance and allowance
        uint256 availableFromProvider = providerBalance < providerAllowance ? providerBalance : providerAllowance;
        
        // Also consider any USDT0 held directly by this contract
        uint256 contractBalance = usdt0Token.balanceOf(address(this));
        
        return availableFromProvider + contractBalance;
    }

    /**
     * @inheritdoc IDHYPERedeemer
     */
    function getDailyRedemptionUsage() external view override returns (uint256 todayRedeemed, uint256 remainingToday) {
        uint256 today = block.timestamp / 1 days;
        todayRedeemed = dailyRedemptions[today];
        remainingToday = maxDailyRedemption > todayRedeemed ? maxDailyRedemption - todayRedeemed : 0;
    }

    /**
     * @inheritdoc IDHYPERedeemer
     */
    function getLiquidityProvider() external view override returns (address) {
        return liquidityProvider;
    }

    /**
     * @inheritdoc IDHYPERedeemer
     */
    function isRedemptionEnabled() external view override returns (bool) {
        return redemptionEnabled;
    }

    /**
     * @inheritdoc IDHYPERedeemer
     */
    function setLiquidityProvider(address newProvider) external override onlyAdmin {
        if (newProvider == address(0)) revert InvalidLiquidityProvider();
        
        address oldProvider = liquidityProvider;
        liquidityProvider = newProvider;
        
        emit LiquidityProviderUpdated(oldProvider, newProvider);
    }

    /**
     * @inheritdoc IDHYPERedeemer
     */
    function setRedemptionLimits(uint256 minAmount, uint256 maxDailyAmount) external override onlyAdmin {
        if (minAmount == 0 || maxDailyAmount == 0) {
            revert InvalidRedemptionAmount(minAmount, 1, maxDailyAmount);
        }
        
        minRedemptionAmount = minAmount;
        maxDailyRedemption = maxDailyAmount;
        
        emit RedemptionLimitsUpdated(minAmount, maxDailyAmount);
    }

    /**
     * @inheritdoc IDHYPERedeemer
     */
    function setRedemptionFee(uint256 feeInBasisPoints) external override onlyAdmin {
        if (feeInBasisPoints > MAX_REDEMPTION_FEE) {
            revert InvalidRedemptionAmount(feeInBasisPoints, 0, MAX_REDEMPTION_FEE);
        }
        
        redemptionFee = feeInBasisPoints;
        
        emit FeesUpdated(feeInBasisPoints);
    }

    /**
     * @inheritdoc IDHYPERedeemer
     */
    function setRedemptionEnabled(bool enabled) external override onlyAdmin {
        redemptionEnabled = enabled;
        emit RedemptionEnabledChanged(enabled, msg.sender);
    }

    /**
     * @inheritdoc IDHYPERedeemer
     */
    function addLiquidity(uint256 amount) external override onlyLiquidityProvider {
        if (amount == 0) revert InvalidRedemptionAmount(amount, 1, type(uint256).max);
        
        usdt0Token.safeTransferFrom(msg.sender, address(this), amount);
        liquidityBuffer += amount;
        
        emit LiquidityAdded(amount, msg.sender);
    }

    /**
     * @inheritdoc IDHYPERedeemer
     */
    function removeLiquidity(uint256 amount, address recipient) external override onlyAdmin {
        if (amount == 0 || recipient == address(0)) {
            revert InvalidLiquidityProvider();
        }
        
        uint256 contractBalance = usdt0Token.balanceOf(address(this));
        if (amount > contractBalance) {
            revert InsufficientLiquidity(amount, contractBalance);
        }
        
        usdt0Token.safeTransfer(recipient, amount);
        
        if (liquidityBuffer >= amount) {
            liquidityBuffer -= amount;
        }
        
        emit LiquidityRemoved(amount, recipient);
    }

    /**
     * @notice Set emergency reserve ratio (only admin)
     * @param newRatio New reserve ratio in basis points
     */
    function setEmergencyReserveRatio(uint256 newRatio) external onlyAdmin {
        if (newRatio > MAX_EMERGENCY_RESERVE) {
            revert InvalidRedemptionAmount(newRatio, 0, MAX_EMERGENCY_RESERVE);
        }
        
        uint256 oldRatio = emergencyReserveRatio;
        emergencyReserveRatio = newRatio;
        
        emit EmergencyReserveRatioChanged(newRatio, oldRatio);
    }

    /**
     * @notice Get user statistics
     * @param user User address
     * @return userRedeemed Total dHYPE redeemed by user
     * @return userWithdrawn Total USDT0 withdrawn by user
     */
    function getUserStats(address user) external view returns (uint256 userRedeemed, uint256 userWithdrawn) {
        userRedeemed = userTotalRedeemed[user];
        userWithdrawn = userTotalWithdrawn[user];
    }

    /**
     * @notice Get overall contract statistics
     * @return totalDHYPE Total dHYPE tokens redeemed
     * @return totalUSDT0 Total USDT0 withdrawn
     * @return currentLiquidity Current liquidity balance
     */
    function getContractStats() external view returns (uint256 totalDHYPE, uint256 totalUSDT0, uint256 currentLiquidity) {
        totalDHYPE = totalRedeemed;
        totalUSDT0 = totalUsdt0Withdrawn;
        currentLiquidity = getAvailableLiquidity();
    }

    /**
     * @notice Emergency withdrawal function (only admin)
     * @dev Should only be used in extreme circumstances
     * @param amount Amount to withdraw
     * @param recipient Address to receive the funds
     */
    function emergencyWithdraw(uint256 amount, address recipient) external onlyAdmin {
        if (recipient == address(0)) revert InvalidLiquidityProvider();
        
        uint256 balance = usdt0Token.balanceOf(address(this));
        uint256 withdrawAmount = amount > balance ? balance : amount;
        
        usdt0Token.safeTransfer(recipient, withdrawAmount);
        
        emit LiquidityRemoved(withdrawAmount, recipient);
    }

    /**
     * @dev This empty reserved space is put in place to allow future versions to add new
     * variables without shifting down storage in the inheritance chain.
     */
    uint256[35] private __gap;
}