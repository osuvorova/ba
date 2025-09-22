# Vault Contracts Documentation

## Overview

The **DHYPE vault system** implements ERC-4626 compatible vaults with sophisticated token economics, oracle integration, and access controls for delta-neutral yield strategies on Basis Protocol. This system enables users to deposit USDT0 and receive dHYPE tokens representing their share of the funding arbitrage vault.

## Architecture

The vault system consists of several interconnected contracts:

- **DHYPEToken.sol** - Core token with controlled minting/burning
- **DHYPEMinter.sol** - Handles user deposits and token issuance
- **USDT0ArbitrageVaultV2.sol** - ERC-4626 vault for arbitrage strategies
- **DHYPEOracle.sol** - Price feed integration
- **DHYPERedeemerFixed.sol** - Token redemption system
- **Supporting infrastructure** - Access control, math libraries, etc.

## DHYPEToken.sol

### Purpose
Delta-Neutral HYPE token with controlled minting/burning and comprehensive access controls for the Basis Protocol ecosystem.

### Key Features

- 📊 **ERC-20 Upgradeable**: Future-proof token implementation with proxy pattern
- 🔐 **Role-Based Access**: Granular permissions via BasisAccessControl
- ⏸️ **Pausable Operations**: Emergency stop capabilities for system protection
- 🔄 **Controlled Supply**: Authorized minting/burning only through designated contracts

### Access Control System

#### Roles and Permissions

| Role | Purpose | Authorized Contracts |
|------|---------|---------------------|
| `TOKEN_CREATOR_ROLE` | Mint new tokens | Vault contracts, minter contracts |
| `TOKEN_DESTROYER_ROLE` | Burn existing tokens | Redemption contracts, emergency contracts |
| `PAUSE_MANAGER_ROLE` | Emergency pause controls | Guardian contracts, admin |
| `DEFAULT_ADMIN_ROLE` | System administration | Protocol governance |

### Core Functions

#### Token Creation
```solidity
function create(address to, uint256 amount) external onlyRole(TOKEN_CREATOR_ROLE)
```
- **Purpose**: Mint new dHYPE tokens to specified address
- **Access**: Restricted to TOKEN_CREATOR_ROLE
- **Events**: Emits `TokensCreated(to, amount, msg.sender)`
- **Validation**: Checks for valid address and non-zero amount

#### Token Destruction
```solidity
function destroy(address from, uint256 amount) external onlyRole(TOKEN_DESTROYER_ROLE)
```
- **Purpose**: Burn dHYPE tokens from specified address
- **Access**: Restricted to TOKEN_DESTROYER_ROLE
- **Events**: Emits `TokensDestroyed(from, amount, msg.sender)`
- **Validation**: Ensures sufficient balance before burning

#### Emergency Controls
```solidity
function pause() external onlyRole(PAUSE_MANAGER_ROLE)
function unpause() external onlyRole(PAUSE_MANAGER_ROLE)
```
- **Purpose**: Emergency system pause/unpause
- **Access**: Restricted to PAUSE_MANAGER_ROLE
- **Events**: Emits `PausedStateChanged(bool state, address operator)`

### Administrative Functions

```solidity
function setAccessControl(address newAccessControl) external onlyAdmin
function getAccessControl() external view returns (address)
function hasRole(bytes32 role, address account) external view returns (bool)
function getCurrentSupply() external view returns (uint256)
```

### Events

```solidity
event TokensCreated(address indexed to, uint256 amount, address indexed operator);
event TokensDestroyed(address indexed from, uint256 amount, address indexed operator);
event PausedStateChanged(bool paused, address indexed operator);
event AccessControlUpdated(address indexed oldAccessControl, address indexed newAccessControl);
```

## DHYPEMinter.sol

### Purpose
Handles user deposits of USDT0 and manages dHYPE token issuance with proper access controls, fee management, and deposit limits.

### Key Features

- 💰 **USDT0 Deposits**: Primary deposit asset for vault entry
- 📈 **Oracle Pricing**: Dynamic price feeds for accurate token valuation
- 🎯 **Daily Limits**: Configurable deposit limits for risk management
- 💸 **Fee Structure**: Configurable deposit fees (currently 0%)
- 🔐 **Reentrancy Protection**: Comprehensive attack prevention

### Configuration Parameters

```solidity
contract DHYPEMinter {
    // Core contracts
    IBasisAccessControl public accessControl;
    IDHYPEToken public dhypeToken;
    IDHYPEOracle public priceOracle;
    IERC20 public usdt0Token;

    // Configuration
    address public tradingWallet;        // Receives funds for trading
    address public feeReceiver;          // Receives deposit fees

    uint256 public minDepositAmount;     // Minimum deposit threshold
    uint256 public maxDepositAmount;     // Maximum single deposit
    uint256 public depositFee;           // Fee in basis points (0 = 0%)

    bool public purchaseEnabled;         // Global purchase toggle
    uint256 public totalDeposited;       // Total USDT0 deposited
    uint256 public totalTokensMinted;    // Total dHYPE minted

    // Daily limits
    mapping(uint256 => uint256) public dailyDeposits; // day => total deposited
    uint256 public maxDailyDeposit;      // Daily aggregate limit

    // User tracking
    mapping(address => uint256) public userTotalDeposited;
    mapping(address => uint256) public userTotalTokens;
}
```

### Deposit Flow

#### 1. Deposit Validation
```solidity
function depositUSDT0(uint256 amount) external nonReentrant
```
**Validation Checks**:
- Purchase enabled globally
- Amount within min/max bounds
- Daily limits not exceeded
- User has sufficient USDT0 balance
- Contract not paused

#### 2. Price Calculation
```solidity
function calculateTokensToMint(uint256 usdtAmount) public view returns (uint256)
```
- Retrieves current dHYPE price from oracle
- Accounts for any applicable fees
- Returns exact token amount to mint

#### 3. Fee Processing
```solidity
function calculateFee(uint256 amount) public view returns (uint256)
```
- Calculates fee based on `depositFee` (basis points)
- Currently set to 0% for user acquisition
- Fees sent to designated `feeReceiver`

#### 4. Token Minting
- Transfers USDT0 from user to contract
- Calls `dhypeToken.create()` to mint tokens
- Updates user and global tracking metrics
- Transfers funds to trading wallet for deployment

### Administrative Functions

```solidity
function setConfiguration(
    uint256 _minDeposit,
    uint256 _maxDeposit,
    uint256 _maxDailyDeposit,
    uint256 _depositFee
) external onlyRole(CONFIG_MANAGER_ROLE)

function setPurchaseEnabled(bool enabled) external onlyRole(PAUSE_MANAGER_ROLE)
function setTradingWallet(address wallet) external onlyRole(CONFIG_MANAGER_ROLE)
function emergencyWithdraw() external onlyRole(EMERGENCY_MANAGER_ROLE)
```

### Events

```solidity
event USDT0Deposited(
    address indexed user,
    uint256 usdtAmount,
    uint256 dhypeAmount,
    uint256 fee,
    uint256 price
);
event ConfigurationUpdated(
    uint256 minDeposit,
    uint256 maxDeposit,
    uint256 maxDailyDeposit,
    uint256 depositFee
);
event PurchaseStatusChanged(bool enabled, address indexed operator);
```

## USDT0ArbitrageVaultV2.sol

### Purpose
ERC-4626 compatible vault for USDT0 arbitrage strategies with sophisticated asset management, performance tracking, and risk controls.

### Key Features

- 🏦 **ERC-4626 Standard**: Standardized vault interface for DeFi composability
- 💼 **Asset Management**: USDT0 deposits with precise share accounting
- ⚖️ **Risk Management**: Position limits and emergency controls
- 📊 **Performance Tracking**: Real-time P&L and share price updates

### Vault Parameters

```solidity
contract USDT0ArbitrageVaultV2 is ERC20, Ownable, ReentrancyGuard {
    IERC20 public immutable USDT0;
    address public manager;                           // Authorized trading manager

    uint256 public totalAssets;                       // Total USDT0 in vault
    uint256 public totalDeployed;                     // Funds deployed for arbitrage

    // Risk limits
    uint256 public constant INITIAL_SHARE_PRICE = 1e6;        // 1.0 USDT0 (6 decimals)
    uint256 public constant MAX_TOTAL_ASSETS = 100_000_000 * 1e6;  // 100M USDT0
    uint256 public constant MAX_SINGLE_DEPOSIT = 1_000_000 * 1e6;  // 1M USDT0
    uint256 public constant MIN_ARBITRAGE_AMOUNT = 25 * 1e6;       // $25 minimum

    // Operational state
    bool public paused = false;
    bool public emergencyMode = false;
    bool public autoDeployEnabled = false;
    uint256 public lastUpdateTime;
}
```

### Core Operations

#### Deposits (ERC-4626 Compatible)
```solidity
function deposit(uint256 assets, address receiver) external returns (uint256 shares)
function mint(uint256 shares, address receiver) external returns (uint256 assets)
```
- **Share Calculation**: `shares = assets * totalSupply() / totalAssets`
- **First Deposit**: Uses `INITIAL_SHARE_PRICE` for bootstrapping
- **Validation**: Checks deposit limits and vault capacity

#### Withdrawals (ERC-4626 Compatible)
```solidity
function withdraw(uint256 assets, address receiver, address owner) external returns (uint256 shares)
function redeem(uint256 shares, address receiver, address owner) external returns (uint256 assets)
```
- **Asset Calculation**: `assets = shares * totalAssets / totalSupply()`
- **Liquidity Check**: Ensures sufficient undeployed assets
- **Fee Structure**: Configurable withdrawal fees for early exits

#### Manager Operations

```solidity
function initiateSpotDeposit(uint256 amount) external onlyManager
```
- **Purpose**: Deploy vault funds to Hyperliquid for arbitrage
- **Tracking**: Updates `totalDeployed` for accurate accounting
- **Integration**: Works with CoreWriter for actual deployment

```solidity
function updateVaultAfterArbitrage(int256 pnl, string calldata positionId) external onlyManager
```
- **Purpose**: Update vault assets based on arbitrage performance
- **P&L Handling**: Positive P&L increases `totalAssets`, negative decreases
- **Share Price Impact**: Performance directly affects share price
- **Events**: Emits detailed arbitrage completion events

### Advanced Features

#### Auto-Deploy System
```solidity
function enableAutoDeploy(bool enabled) external onlyOwner
```
- **Purpose**: Automatically deploy new deposits for arbitrage
- **Threshold**: Only deploys amounts above `MIN_ARBITRAGE_AMOUNT`
- **Efficiency**: Maximizes capital utilization

#### Emergency Controls
```solidity
function pauseVault() external onlyOwner
function enableEmergencyMode() external onlyOwner
function emergencyWithdraw() external onlyOwner
```
- **Pause**: Stops new deposits/withdrawals
- **Emergency Mode**: Allows emergency asset recovery
- **Guardian**: Additional safety layer for extreme scenarios

### Performance Tracking

```solidity
function getSharePrice() public view returns (uint256)
function getTotalAssets() public view returns (uint256)
function getAvailableAssets() public view returns (uint256)
function getDeployedAssets() public view returns (uint256)
```

### Events

```solidity
event Deposit(address indexed user, uint256 assets, uint256 shares, uint256 sharePrice);
event Withdraw(address indexed user, uint256 assets, uint256 shares, uint256 sharePrice);
event VaultUpdated(uint256 totalAssets, uint256 sharePrice, int256 pnl);
event SpotDepositInitiated(uint256 amount, address indexed handler, bytes32 depositId);
event ArbitrageCompleted(uint256 usdtAmount, uint256 usdcAmount, int256 pnl, string positionId);
```

## Supporting Infrastructure

### DHYPEOracle.sol
**Purpose**: Price feed integration for accurate token valuations

**Features**:
- Multiple price source aggregation
- Chainlink oracle integration
- Price deviation protection
- Emergency price overrides

### DHYPERedeemerFixed.sol
**Purpose**: Token redemption with fixed exchange rates

**Features**:
- Fixed-rate redemption during specific periods
- Emergency redemption capabilities
- Anti-manipulation protections
- Configurable redemption fees

### DHYPEMath.sol
**Purpose**: Mathematical utilities for vault calculations

**Features**:
- High-precision arithmetic
- Overflow/underflow protection
- Complex financial calculations
- Gas-optimized operations

### BasisAccessControl.sol
**Purpose**: Role-based access control system

**Features**:
- Hierarchical role management
- Time-locked admin operations
- Multi-signature requirements
- Emergency access revocation

## Integration Flow

### User Deposit Journey
1. **USDT0 Approval**: User approves DHYPEMinter to spend USDT0
2. **Deposit Call**: User calls `depositUSDT0(amount)`
3. **Price Calculation**: Oracle provides current dHYPE price
4. **Fee Processing**: Calculate and deduct any applicable fees
5. **Token Minting**: Mint dHYPE tokens to user
6. **Fund Deployment**: Transfer USDT0 to trading wallet
7. **Vault Update**: Update vault accounting and share prices

### Arbitrage Execution Flow
1. **Fund Deployment**: Manager deploys vault funds via `initiateSpotDeposit()`
2. **CoreWriter Integration**: Funds transferred to Hyperliquid via CoreWriter
3. **Arbitrage Execution**: Python bot executes delta-neutral strategies
4. **Performance Update**: Manager updates vault with P&L via `updateVaultAfterArbitrage()`
5. **Share Price Update**: Vault performance reflected in share prices
6. **User Benefit**: Users benefit from arbitrage profits through higher share prices

## Security Features

### Access Control
- Role-based permissions for all critical functions
- Multi-signature requirements for admin operations
- Time-locked configuration changes
- Emergency pause capabilities

### Economic Security
- Deposit limits prevent excessive concentration
- Daily limits manage operational risk
- Price oracles prevent manipulation
- Withdrawal fees discourage hot money

### Technical Security
- Reentrancy protection on all external calls
- Integer overflow/underflow protection
- Comprehensive input validation
- Emergency recovery mechanisms

## Conclusion

The vault contracts represent a sophisticated DeFi infrastructure enabling seamless user participation in funding arbitrage strategies. By combining ERC-4626 compatibility with advanced risk management and CoreWriter integration, Basis Protocol offers institutional-grade yield products accessible to all users while maintaining full transparency and security.