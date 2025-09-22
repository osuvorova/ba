// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

import "@openzeppelin/contracts-upgradeable/proxy/utils/Initializable.sol";
import "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import "@openzeppelin/contracts-upgradeable/utils/ReentrancyGuardUpgradeable.sol";
import "../interfaces/IDHYPEMinter.sol";
import "../interfaces/IDHYPEToken.sol";
import "../interfaces/IDHYPEOracle.sol";
import "../interfaces/IBasisAccessControl.sol";
import "../core/BasisAccessControl.sol";
import "../libraries/DHYPEMath.sol";

/**
 * @title DHYPEMinter
 * @notice Handles dHYPE token minting (user purchases)
 * @dev Manages USDT0 deposits and dHYPE token creation with proper access controls
 */
contract DHYPEMinter is Initializable, ReentrancyGuardUpgradeable, IDHYPEMinter {
    using SafeERC20 for IERC20;
    using DHYPEMath for uint256;

    // Core contracts
    IBasisAccessControl public accessControl;
    IDHYPEToken public dhypeToken;
    IDHYPEOracle public priceOracle;
    IERC20 public usdt0Token;

    // Configuration
    address public tradingWallet;
    address public feeReceiver;
    
    uint256 public minDepositAmount;
    uint256 public maxDepositAmount;
    uint256 public depositFee; // In basis points (e.g., 0 = 0%)
    
    bool public purchaseEnabled;
    uint256 public totalDeposited; // Track total USDT0 deposited
    uint256 public totalTokensMinted; // Track total dHYPE minted

    // Daily limits
    mapping(uint256 => uint256) public dailyDeposits; // day => total deposited
    uint256 public maxDailyDeposit;

    // User tracking
    mapping(address => uint256) public userTotalDeposited;
    mapping(address => uint256) public userTotalTokens;

    // Constants
    uint256 public constant MAX_DEPOSIT_FEE = 1000; // 10% max fee
    uint256 public constant PRICE_STALENESS_THRESHOLD = 24 hours;

    // Events
    event PurchaseEnabledChanged(bool enabled, address indexed operator);
    event TradingWalletChanged(address indexed oldWallet, address indexed newWallet);
    event FeeReceiverChanged(address indexed oldReceiver, address indexed newReceiver);
    event MaxDailyDepositChanged(uint256 newLimit, uint256 oldLimit);

    // Modifiers
    modifier onlyAdmin() {
        if (!accessControl.hasRole(BasisAccessControl(address(accessControl)).DEFAULT_ADMIN_ROLE(), msg.sender)) {
            revert InvalidTradingWallet();
        }
        _;
    }

    modifier whenPurchaseEnabled() {
        if (!purchaseEnabled) revert PurchasePaused();
        _;
    }

    /// @custom:oz-upgrades-unsafe-allow constructor
    constructor() {
        // _disableInitializers(); // Commented out for testing
    }

    /**
     * @notice Initialize the minter contract
     * @param _accessControl Address of access control contract
     * @param _dhypeToken Address of dHYPE token contract
     * @param _priceOracle Address of price oracle contract
     * @param _usdt0Token Address of USDT0 token contract
     * @param _tradingWallet Address where deposited funds go
     * @param _feeReceiver Address that receives fees
     */
    function initialize(
        address _accessControl,
        address _dhypeToken,
        address _priceOracle,
        address _usdt0Token,
        address _tradingWallet,
        address _feeReceiver
    ) public initializer {
        if (_accessControl == address(0) || _dhypeToken == address(0) || 
            _priceOracle == address(0) || _usdt0Token == address(0) ||
            _tradingWallet == address(0) || _feeReceiver == address(0)) {
            revert InvalidTradingWallet();
        }

        __ReentrancyGuard_init();

        accessControl = IBasisAccessControl(_accessControl);
        dhypeToken = IDHYPEToken(_dhypeToken);
        priceOracle = IDHYPEOracle(_priceOracle);
        usdt0Token = IERC20(_usdt0Token);
        tradingWallet = _tradingWallet;
        feeReceiver = _feeReceiver;

        // Set default limits
        minDepositAmount = 25e18; // 25 USDT0
        maxDepositAmount = 1000000e18; // 1M USDT0
        maxDailyDeposit = 5000000e18; // 5M USDT0 daily
        depositFee = 0; // 0% initially
        purchaseEnabled = true;
    }

    /**
     * @inheritdoc IDHYPEMinter
     */
    function purchaseTokens(
        uint256 usdt0Amount,
        uint256 minDhypeAmount
    ) external override nonReentrant whenPurchaseEnabled returns (uint256 dhypeAmount) {
        if (usdt0Amount < minDepositAmount || usdt0Amount > maxDepositAmount) {
            revert InvalidDepositAmount(usdt0Amount, minDepositAmount, maxDepositAmount);
        }

        // Check daily limits
        uint256 today = block.timestamp / 1 days;
        if (dailyDeposits[today] + usdt0Amount > maxDailyDeposit) {
            revert InvalidDepositAmount(usdt0Amount, 0, maxDailyDeposit - dailyDeposits[today]);
        }

        // Check user balance
        if (usdt0Token.balanceOf(msg.sender) < usdt0Amount) {
            revert InsufficientBalance(usdt0Amount, usdt0Token.balanceOf(msg.sender));
        }

        // Get current price from oracle
        (uint256 navPrice, uint256 priceTimestamp) = priceOracle.getCurrentPrice();
        if (block.timestamp - priceTimestamp > PRICE_STALENESS_THRESHOLD) {
            revert PriceStale();
        }

        // Calculate dHYPE amount and fees
        uint256 feeAmount = usdt0Amount.calculateFee(depositFee);
        uint256 netAmount = usdt0Amount - feeAmount;
        dhypeAmount = netAmount.calculateTokensToMint(navPrice);

        // Check slippage protection
        if (dhypeAmount < minDhypeAmount) {
            revert InvalidDepositAmount(dhypeAmount, minDhypeAmount, type(uint256).max);
        }

        // Transfer USDT0 from user
        usdt0Token.safeTransferFrom(msg.sender, tradingWallet, netAmount);
        
        // Transfer fee if applicable
        if (feeAmount > 0) {
            usdt0Token.safeTransferFrom(msg.sender, feeReceiver, feeAmount);
        }

        // Mint dHYPE tokens to user
        dhypeToken.create(msg.sender, dhypeAmount);

        // Update tracking
        dailyDeposits[today] += usdt0Amount;
        totalDeposited += usdt0Amount;
        totalTokensMinted += dhypeAmount;
        userTotalDeposited[msg.sender] += usdt0Amount;
        userTotalTokens[msg.sender] += dhypeAmount;

        emit TokensPurchased(msg.sender, usdt0Amount, dhypeAmount, navPrice, block.timestamp);
    }

    /**
     * @inheritdoc IDHYPEMinter
     */
    function previewPurchase(uint256 usdt0Amount) 
        external 
        view 
        override 
        returns (uint256 dhypeAmount, uint256 priceUsed) 
    {
        (priceUsed,) = priceOracle.getCurrentPrice();
        
        uint256 feeAmount = usdt0Amount.calculateFee(depositFee);
        uint256 netAmount = usdt0Amount - feeAmount;
        dhypeAmount = netAmount.calculateTokensToMint(priceUsed);
    }

    /**
     * @inheritdoc IDHYPEMinter
     */
    function getDepositLimits() external view override returns (uint256, uint256) {
        return (minDepositAmount, maxDepositAmount);
    }

    /**
     * @inheritdoc IDHYPEMinter
     */
    function getDepositFee() external view override returns (uint256) {
        return depositFee;
    }

    /**
     * @inheritdoc IDHYPEMinter
     */
    function getTradingWallet() external view override returns (address) {
        return tradingWallet;
    }

    /**
     * @inheritdoc IDHYPEMinter
     */
    function isPurchaseEnabled() external view override returns (bool) {
        return purchaseEnabled;
    }

    /**
     * @inheritdoc IDHYPEMinter
     */
    function setTradingWallet(address newTradingWallet) external override onlyAdmin {
        if (newTradingWallet == address(0)) revert InvalidTradingWallet();
        
        address oldWallet = tradingWallet;
        tradingWallet = newTradingWallet;
        
        emit TradingWalletChanged(oldWallet, newTradingWallet);
        emit TradingWalletUpdated(oldWallet, newTradingWallet);
    }

    /**
     * @inheritdoc IDHYPEMinter
     */
    function setDepositLimits(uint256 minAmount, uint256 maxAmount) external override onlyAdmin {
        if (minAmount == 0 || maxAmount == 0 || minAmount >= maxAmount) {
            revert InvalidDepositAmount(minAmount, 0, maxAmount);
        }
        
        minDepositAmount = minAmount;
        maxDepositAmount = maxAmount;
        
        emit DepositLimitsUpdated(minAmount, maxAmount);
    }

    /**
     * @inheritdoc IDHYPEMinter
     */
    function setDepositFee(uint256 feeInBasisPoints) external override onlyAdmin {
        if (feeInBasisPoints > MAX_DEPOSIT_FEE) {
            revert InvalidDepositAmount(feeInBasisPoints, 0, MAX_DEPOSIT_FEE);
        }
        
        depositFee = feeInBasisPoints;
        
        emit FeesUpdated(feeInBasisPoints);
    }

    /**
     * @inheritdoc IDHYPEMinter
     */
    function setPurchaseEnabled(bool enabled) external override onlyAdmin {
        purchaseEnabled = enabled;
        emit PurchaseEnabledChanged(enabled, msg.sender);
    }

    /**
     * @notice Set maximum daily deposit limit (only admin)
     * @param newLimit New daily deposit limit
     */
    function setMaxDailyDeposit(uint256 newLimit) external onlyAdmin {
        uint256 oldLimit = maxDailyDeposit;
        maxDailyDeposit = newLimit;
        
        emit MaxDailyDepositChanged(newLimit, oldLimit);
    }

    /**
     * @notice Set fee receiver address (only admin)
     * @param newFeeReceiver New fee receiver address
     */
    function setFeeReceiver(address newFeeReceiver) external onlyAdmin {
        if (newFeeReceiver == address(0)) revert InvalidTradingWallet();
        
        address oldReceiver = feeReceiver;
        feeReceiver = newFeeReceiver;
        
        emit FeeReceiverChanged(oldReceiver, newFeeReceiver);
    }

    /**
     * @notice Get daily deposit statistics
     * @return todayDeposited Amount deposited today
     * @return remainingToday Remaining deposit capacity for today
     */
    function getDailyDepositUsage() external view returns (uint256 todayDeposited, uint256 remainingToday) {
        uint256 today = block.timestamp / 1 days;
        todayDeposited = dailyDeposits[today];
        remainingToday = maxDailyDeposit > todayDeposited ? maxDailyDeposit - todayDeposited : 0;
    }

    /**
     * @notice Get user statistics
     * @param user User address
     * @return userDeposited Total USDT0 deposited by user
     * @return userTokens Total dHYPE tokens received by user
     */
    function getUserStats(address user) external view returns (uint256 userDeposited, uint256 userTokens) {
        userDeposited = userTotalDeposited[user];
        userTokens = userTotalTokens[user];
    }

    /**
     * @notice Get overall contract statistics
     * @return totalUSDT0 Total USDT0 processed
     * @return totalDHYPE Total dHYPE tokens minted
     */
    function getContractStats() external view returns (uint256 totalUSDT0, uint256 totalDHYPE) {
        totalUSDT0 = totalDeposited;
        totalDHYPE = totalTokensMinted;
    }

    /**
     * @dev This empty reserved space is put in place to allow future versions to add new
     * variables without shifting down storage in the inheritance chain.
     */
    uint256[35] private __gap;
}