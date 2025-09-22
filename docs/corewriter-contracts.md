# CoreWriter Contracts Documentation

## Overview

**CoreWriter contracts** enable **native Hyperliquid Core integration** via precompiles and action encoding, providing the most efficient execution path for funding arbitrage strategies on Basis Protocol.

## Architecture

The CoreWriter system consists of three main contracts that work together to provide automated, on-chain funding arbitrage execution:

- **FundingArbitrageBot.sol** - Main orchestration contract
- **PositionMonitor.sol** - Real-time position monitoring via precompiles
- **Interface contracts** - ICoreWriter and IL1Read for Core integration

## FundingArbitrageBot.sol

### Purpose
Automated funding arbitrage orchestration via CoreWriter integration, enabling direct execution of trades on Hyperliquid Core from smart contracts.

### Key Features

- ⚡ **Direct Core Access**: Uses CoreWriter at `0x3333333333333333333333333333333333333333` for native execution
- 🔄 **Delta Rebalancing**: Automated position correction when delta exceeds thresholds
- 🚨 **Emergency Procedures**: Liquidation risk monitoring with emergency stop-loss
- 💱 **USDT/USDC Conversion**: Automated spot trading for asset management

### Core Functions

#### Asset Conversion
```solidity
function convertUSDTtoUSDC(uint256 amount, uint16 slippageBps) external onlyOwner
```
- Converts USDT to USDC using CoreWriter spot trading
- Uses market index @166 for USDT0/USDC pair
- Configurable slippage protection in basis points

#### Internal Transfers
```solidity
function executeInternalTransfer(uint64 amount, bool toPerp) external onlyOwner
```
- Executes transfers between spot and perpetual wallets
- Essential for capital allocation and rebalancing
- Direct Core-level execution for minimal fees

#### Delta Rebalancing
```solidity
function checkAndRebalance(uint16 perpIndex, uint64 tokenIndex) external onlyOwner
```
- Monitors delta neutrality via PositionMonitor contract
- Automatically executes rebalancing trades when needed
- Maintains target delta within configured thresholds

#### Emergency Controls
```solidity
function emergencyStopLoss(uint16 perpIndex) external onlyOwner
```
- Emergency position closure for liquidation protection
- Validates liquidation risk before execution
- Immediate Core-level position closure

### Action Encoding System

The contract implements Hyperliquid's native action encoding format:

#### Spot Trade Actions (32 bytes)
```
Byte 1: Encoding version (0x01)
Bytes 2-4: Action ID (0x000001 for spot trade)
Bytes 5-6: Market index
Byte 7: Side (0x01 for buy, 0x00 for sell)
Bytes 8-15: Size (8 bytes)
Bytes 16-17: Slippage tolerance (basis points)
```

#### Internal Transfer Actions (16 bytes)
```
Byte 1: Encoding version (0x01)
Bytes 2-4: Action ID (0x000002 for transfer)
Bytes 5-12: Amount (8 bytes)
Byte 13: Direction (0x01 for spot→perp, 0x00 for perp→spot)
```

#### Emergency Close Actions (8 bytes)
```
Byte 1: Encoding version (0x01)
Bytes 2-4: Action ID (0x000005 for close)
Bytes 5-6: Perpetual index
```

### Events

```solidity
event RebalanceExecuted(address indexed user, uint16 perpIndex, bytes action);
event EmergencyStopExecuted(address indexed user, uint16 perpIndex);
event USDTConversionExecuted(uint256 amount);
```

## PositionMonitor.sol

### Purpose
Real-time position monitoring using L1Read precompiles to provide accurate, low-latency position and risk data.

### Precompile Integration

The contract leverages multiple Hyperliquid precompiles for comprehensive monitoring:

- **0x800**: Position data (size, entry, leverage, isolation status)
- **0x801**: Spot balances (total, hold, entry notional)
- **0x806**: Mark prices for real-time valuations
- **0x807**: Oracle prices for accurate pricing
- **0x80F**: Account margin summaries for risk assessment

### Core Functions

#### Delta Neutrality Assessment
```solidity
function checkDeltaNeutrality(
    address user,
    uint16 perpIndex,
    uint64 tokenIndex
) external view returns (bool isNeutral, uint256 deltaPercent)
```

**Algorithm**:
1. Retrieve perpetual position via position precompile
2. Get spot balance via spot balance precompile
3. Calculate delta: `|spot_size + perp_size| / spot_size * 10000`
4. Compare against threshold (10 basis points = 0.1%)

**Return Values**:
- `isNeutral`: Whether position is within delta threshold
- `deltaPercent`: Actual delta in basis points

#### Liquidation Risk Evaluation
```solidity
function checkLiquidationRisk(
    address user,
    uint16 perpIndex
) external returns (uint256 marginRatio, bool isAtRisk)
```

**Risk Assessment**:
- Retrieves account margin summary from precompile 0x80F
- Calculates margin ratio: `(marginUsed * 100) / accountValue`
- Compares against liquidation warning threshold (15%)

#### Real-time Price Feeds
```solidity
function getOraclePrice(uint32 priceIndex) external view returns (uint64 price)
```
- Direct oracle price access via precompile 0x807
- 8 decimal precision pricing
- Sub-second update frequency

### Risk Parameters

| Parameter | Value | Description |
|-----------|-------|-------------|
| DELTA_THRESHOLD_BPS | 10 | Maximum delta deviation (0.1%) |
| LIQUIDATION_WARNING_PCT | 15 | Margin ratio warning threshold |

### Events

```solidity
event DeltaCalculated(address indexed user, uint16 indexed perp, uint256 deltaPercent);
event RebalanceNeeded(address indexed user, uint16 indexed perp, uint256 deltaPercent);
event LiquidationWarning(address indexed user, uint16 indexed perp, uint256 marginRatio);
```

## Interface Contracts

### ICoreWriter.sol
```solidity
interface ICoreWriter {
    function sendRawAction(bytes calldata action) external;
}
```
- Minimal interface for CoreWriter contract interaction
- Single function for sending encoded actions to Core
- Fixed contract address: `0x3333333333333333333333333333333333333333`

### IL1Read.sol
```solidity
interface IL1Read {
    struct Position {
        int64 szi;              // Position size
        uint64 entryNtl;        // Entry notional
        int64 isolatedRawUsd;   // Isolated margin
        uint32 leverage;        // Position leverage
        bool isIsolated;        // Isolation status
    }

    struct SpotBalance {
        uint64 total;           // Total balance
        uint64 hold;            // Held balance
        uint64 entryNtl;        // Entry notional
    }

    struct AccountMarginSummary {
        int64 accountValue;     // Total account value
        uint64 marginUsed;      // Used margin
        uint64 ntlPos;          // Notional position size
        int64 rawUsd;           // Raw USD balance
    }

    function position(address user, uint16 perp) external view returns (Position memory);
    function spotBalance(address user, uint64 token) external view returns (SpotBalance memory);
    function markPx(uint32 index) external view returns (uint64);
    function oraclePx(uint32 index) external view returns (uint64);
    function accountMarginSummary(uint32 perp_dex_index, address user) external view returns (AccountMarginSummary memory);
}
```

## Integration Benefits

### Performance Advantages
- **Lower Fees**: Direct precompile access vs. EVM wrappers
- **Faster Execution**: Sub-second trade execution via Core
- **Higher Precision**: Native Core math vs. EVM approximations
- **Real-time Data**: Sub-second position and price updates

### Security Features
- **Multi-layer Validation**: Smart contract + precompile verification
- **Emergency Controls**: Immediate position closure capabilities
- **Risk Monitoring**: Continuous liquidation risk assessment
- **Owner-only Access**: Restricted function access via modifiers

### Operational Efficiency
- **Automated Execution**: No manual intervention required
- **Delta Maintenance**: Continuous neutrality preservation
- **Capital Optimization**: Efficient allocation between spot/perp
- **Transparent Operations**: All actions recorded on-chain

## Usage Example

```solidity
// Deploy contracts
PositionMonitor monitor = new PositionMonitor();
FundingArbitrageBot bot = new FundingArbitrageBot(address(monitor));

// Check position delta
(bool isNeutral, uint256 deltaPercent) = monitor.checkDeltaNeutrality(
    userAddress,
    1, // HYPE perp index
    64 // HYPE spot token index
);

// Rebalance if needed
if (!isNeutral) {
    bot.checkAndRebalance(1, 64);
}

// Emergency stop if at risk
(uint256 marginRatio, bool isAtRisk) = monitor.checkLiquidationRisk(userAddress, 1);
if (isAtRisk) {
    bot.emergencyStopLoss(1);
}
```

## Conclusion

The CoreWriter contracts represent the first native integration between Ethereum smart contracts and Hyperliquid Core, enabling unprecedented efficiency and transparency in automated funding arbitrage strategies. By leveraging precompiles and direct Core access, Basis Protocol achieves performance characteristics impossible with traditional EVM-only approaches.