// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import "@openzeppelin/contracts/access/Ownable.sol";
import "@openzeppelin/contracts/utils/ReentrancyGuard.sol";

/**
 * @title USDT0ArbitrageVaultV2
 * @dev Updated vault that properly handles spot account deposits
 * 
 * Key Updates:
 * - Maintains USDT0 in vault until needed
 * - Manager triggers spot deposit when ready for trading
 * - Proper accounting with totalDeployed tracking
 */
contract USDT0ArbitrageVaultV2 is ERC20, Ownable, ReentrancyGuard {
    IERC20 public immutable USDT0;
    address public manager;
    // USDT0 system address - but we'll transfer to user's address instead
    uint256 public totalAssets;
    uint256 public totalDeployed; // Tracks funds sent for arbitrage
    
    uint256 public constant INITIAL_SHARE_PRICE = 1e6; // 1.0 USDT0 (6 decimals)
    uint256 public constant MAX_TOTAL_ASSETS = 100_000_000 * 1e6; // 100M USDT0
    uint256 public constant MAX_SINGLE_DEPOSIT = 1_000_000 * 1e6; // 1M USDT0
    uint256 public constant MIN_ARBITRAGE_AMOUNT = 25 * 1e6; // $25 USDT0 minimum
    
    bool public paused = false;
    bool public emergencyMode = false;
    bool public autoDeployEnabled = false; // Changed from autoArbitrageEnabled
    uint256 public lastUpdateTime;
    
    // Track pending spot deposits
    mapping(bytes32 => bool) public pendingDeposits;
    
    event Deposit(address indexed user, uint256 assets, uint256 shares, uint256 sharePrice);
    event Withdraw(address indexed user, uint256 assets, uint256 shares, uint256 sharePrice);
    event VaultUpdated(uint256 totalAssets, uint256 sharePrice, int256 pnl);
    event SpotDepositInitiated(uint256 amount, address indexed handler, bytes32 depositId);
    event SpotDepositConfirmed(bytes32 depositId, uint256 amount);
    event ArbitrageCompleted(uint256 usdtAmount, uint256 usdcAmount, int256 pnl, string positionId);
    
    modifier onlyManager() {
        require(msg.sender == manager, "Not manager");
        _;
    }
    
    modifier whenNotPaused() {
        require(!paused, "Vault paused");
        _;
    }
    
    modifier notEmergency() {
        require(!emergencyMode, "Emergency mode active");
        _;
    }
    
    constructor(
        address _usdt0,
        address _manager,
        string memory _name,
        string memory _symbol
    ) ERC20(_name, _symbol) Ownable(msg.sender) {
        require(_usdt0 != address(0), "Invalid USDT0");
        require(_manager != address(0), "Invalid manager");
        
        USDT0 = IERC20(_usdt0);
        manager = _manager;
        totalAssets = 0;
        totalDeployed = 0;
        lastUpdateTime = block.timestamp;
    }
    
    /**
     * @dev Get total effective assets (vault balance + deployed balance)
     */
    function totalEffectiveAssets() public view returns (uint256) {
        return totalAssets + totalDeployed;
    }
    
    /**
     * @dev Get current share price (6 decimal precision)
     * Uses total effective assets to maintain stable price during deployment
     */
    function sharePrice() public view returns (uint256) {
        if (totalSupply() == 0) {
            return INITIAL_SHARE_PRICE;
        }
        return (totalEffectiveAssets() * 1e18) / totalSupply();
    }
    
    /**
     * @dev Deposit USDT0 to vault and receive shares
     */
    function deposit(uint256 assets) 
        external 
        nonReentrant 
        whenNotPaused 
        notEmergency 
        returns (uint256 shares) 
    {
        require(assets > 0, "Cannot deposit 0");
        require(assets <= MAX_SINGLE_DEPOSIT, "Exceeds max deposit");
        require(totalAssets + assets <= MAX_TOTAL_ASSETS, "Vault full");
        
        // Calculate shares to mint
        shares = previewDeposit(assets);
        require(shares > 0, "Too small");
        
        // Transfer USDT0 from user
        require(
            USDT0.transferFrom(msg.sender, address(this), assets),
            "Transfer failed"
        );
        
        // Update accounting
        totalAssets += assets;
        
        // Mint shares to user
        _mint(msg.sender, shares);
        
        emit Deposit(msg.sender, assets, shares, sharePrice());
        
        // Do NOT auto-deploy in V2 - manager controls when to deploy
    }
    
    /**
     * @dev Initiate spot deposit to user's Hyperliquid L1 spot account
     * Transfers USDT0 to manager's address to bridge to their HL spot
     */
    function initiateSpotDeposit(uint256 amount) external onlyManager returns (bytes32) {
        require(amount > 0, "Cannot deploy 0");
        require(amount >= MIN_ARBITRAGE_AMOUNT, "Below minimum");
        require(USDT0.balanceOf(address(this)) >= amount, "Insufficient balance");
        
        // Generate unique deposit ID
        bytes32 depositId = keccak256(
            abi.encodePacked(block.timestamp, amount, address(this))
        );
        
        require(!pendingDeposits[depositId], "Duplicate deposit");
        pendingDeposits[depositId] = true;
        
        // Transfer to manager's address - this will bridge to manager's HL spot account
        require(
            USDT0.transfer(manager, amount),
            "Bridge transfer failed"
        );
        
        totalDeployed += amount;
        
        emit SpotDepositInitiated(amount, manager, depositId);
        
        return depositId;
    }
    
    /**
     * @dev Confirm spot deposit was processed
     */
    function confirmSpotDeposit(bytes32 depositId) external onlyManager {
        require(pendingDeposits[depositId], "Invalid deposit ID");
        delete pendingDeposits[depositId];
        
        emit SpotDepositConfirmed(depositId, 0);
    }
    
    /**
     * @dev Record arbitrage completion and P&L
     */
    function recordArbitrageCompletion(
        uint256 usdtAmount,
        uint256 usdcAmount, 
        int256 pnl,
        string memory positionId
    ) external onlyManager {
        require(usdtAmount <= totalDeployed, "Invalid deployed amount");
        
        // Update deployed tracking
        totalDeployed -= usdtAmount;
        
        // Update total assets with P&L
        if (pnl >= 0) {
            totalAssets += uint256(pnl);
        } else {
            uint256 loss = uint256(-pnl);
            if (loss <= totalAssets) {
                totalAssets -= loss;
            } else {
                totalAssets = 0;
            }
        }
        
        lastUpdateTime = block.timestamp;
        
        emit ArbitrageCompleted(usdtAmount, usdcAmount, pnl, positionId);
        emit VaultUpdated(totalAssets, sharePrice(), pnl);
    }
    
    /**
     * @dev Withdraw USDT0 by burning shares
     */
    function withdraw(uint256 shares) 
        external 
        nonReentrant 
        whenNotPaused 
        notEmergency 
        returns (uint256 assets) 
    {
        require(shares > 0, "Cannot withdraw 0");
        require(balanceOf(msg.sender) >= shares, "Insufficient shares");
        
        // Calculate assets to return
        assets = previewRedeem(shares);
        require(assets > 0, "Too small");
        
        // Check vault has enough USDT0
        uint256 vaultBalance = USDT0.balanceOf(address(this));
        require(vaultBalance >= assets, "Insufficient liquidity");
        
        // Update accounting
        totalAssets -= assets;
        
        // Burn shares
        _burn(msg.sender, shares);
        
        // Transfer USDT0 to user
        require(USDT0.transfer(msg.sender, assets), "Transfer failed");
        
        emit Withdraw(msg.sender, assets, shares, sharePrice());
    }
    
    /**
     * @dev Preview functions for share calculations
     */
    function previewDeposit(uint256 assets) public view returns (uint256) {
        if (totalSupply() == 0) {
            return (assets * 1e18) / INITIAL_SHARE_PRICE;
        }
        return (assets * totalSupply()) / totalEffectiveAssets();
    }
    
    function previewRedeem(uint256 shares) public view returns (uint256) {
        if (totalSupply() == 0) {
            return 0;
        }
        return (shares * totalEffectiveAssets()) / totalSupply();
    }
    
    /**
     * @dev Update manager
     */
    function updateManager(address newManager) external onlyOwner {
        require(newManager != address(0), "Invalid manager");
        manager = newManager;
    }
    
    /**
     * @dev Get vault status
     */
    function getVaultStatus() external view returns (
        uint256 _totalAssets,
        uint256 _totalDeployed,
        uint256 _vaultBalance,
        uint256 _sharePrice,
        bool _autoDeployEnabled,
        address _manager
    ) {
        return (
            totalAssets,
            totalDeployed,
            USDT0.balanceOf(address(this)),
            sharePrice(),
            autoDeployEnabled,
            manager
        );
    }
    
    /**
     * @dev Emergency functions
     */
    function setPaused(bool _paused) external onlyOwner {
        paused = _paused;
    }
    
    function setEmergencyMode(bool _emergency) external onlyOwner {
        emergencyMode = _emergency;
    }
    
    function emergencyWithdrawAll() external onlyOwner {
        require(emergencyMode, "Must be in emergency mode");
        uint256 balance = USDT0.balanceOf(address(this));
        require(USDT0.transfer(owner(), balance), "Emergency withdrawal failed");
    }
}