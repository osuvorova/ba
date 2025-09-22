# Basis Protocol

> **The first Ethena-style funding-fee vault built natively on Hyperliquid Core**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.8+](https://img.shields.io/badge/python-3.8+-blue.svg)](https://www.python.org/downloads/)
[![Solidity 0.8.19](https://img.shields.io/badge/solidity-0.8.19-lightgrey.svg)](https://soliditylang.org/)

Basis Protocol integrates directly with **Hyperliquid Core** via CoreWriter and precompiles, creating the most native yield vault on Hyperliquid. Users deposit USDC into ERC-4626 vaults while yield is captured at Core-level efficiency through delta-neutral funding arbitrage strategies.

## 🌟 Key Features

- ⚡ **Native Core Integration** - Direct CoreWriter access for minimal fees and maximum efficiency
- 🏦 **ERC-4626 Vaults** - Standardized vault interface with tokenized ownership
- 🔄 **Delta-Neutral Strategies** - Automated funding arbitrage with risk management
- 📊 **On-Chain Transparency** - Full verification of performance, reserves, and operations
- 🤖 **Intelligent Automation** - 4-layer Python architecture with 1-minute execution cycles
- 🛡️ **Multi-Layer Security** - Smart contract + bot + precompile validation

## 🏗️ Architecture Overview

```
┌─────────────────────────────────────────────────────────────┐
│                    User Interface Layer                     │
│  ERC-4626 Vault │ dHYPE Tokens │ Deposit/Withdrawal Interface │
└─────────────────────────────────────────────────────────────┘
                                │
┌─────────────────────────────────────────────────────────────┐
│                  Smart Contract Layer                       │
│   Vault Contracts │ CoreWriter Integration │ Access Control  │
└─────────────────────────────────────────────────────────────┘
                                │
┌─────────────────────────────────────────────────────────────┐
│                     Bridge Layer                            │
│ CoreWriter (0x3333...3333) │ L1Read Precompiles │ Python ↔ EVM │
└─────────────────────────────────────────────────────────────┘
                                │
┌─────────────────────────────────────────────────────────────┐
│                 Hyperliquid Core Layer                      │
│    Spot Trading │ Perpetual Trading │ Native Fee Structure   │
└─────────────────────────────────────────────────────────────┘
                                │
┌─────────────────────────────────────────────────────────────┐
│                   Automation Layer                          │
│  Python Bot │ Risk Management │ 1-Minute Cycles │ Monitoring │
└─────────────────────────────────────────────────────────────┘
```

## 🚀 Quick Start

### Prerequisites

- Python 3.8+
- Node.js 16+ (for smart contract development)
- Access to Hyperliquid API
- Ethereum wallet with private key

### Installation

```bash
# Clone the repository
git clone https://github.com/basis-protocol/basisfi.git
cd basisfi

# Install Python dependencies
cd trading_bot
pip install -r requirements.txt

# Configure environment
cp .env.example .env
# Edit .env with your configuration
```

### Configuration

```yaml
# config/settings.yaml
trading:
  delta_threshold_pct: 0.1
  max_position_size: 1000000
  rebalance_cooldown_minutes: 5

risk_management:
  max_leverage: 5
  liquidation_buffer_pct: 15
  emergency_close_threshold_pct: 10

notifications:
  telegram_enabled: true
  telegram_bot_token: "YOUR_BOT_TOKEN"
  telegram_chat_id: "YOUR_CHAT_ID"
```

### Running the Bot

```bash
# Start the arbitrage bot
python trading_bot/bot.py --asset HYPE --config config/settings.yaml

# Monitor operations
tail -f logs/arbitrage_bot.log
```

## 📁 Project Structure

```
basisfi/
├── contracts_corewriter/          # CoreWriter integration contracts
│   ├── FundingArbitrageBot.sol    # Main arbitrage orchestration
│   ├── PositionMonitor.sol        # Real-time position monitoring
│   └── interfaces/                # Core integration interfaces
├── contracts_vault/               # Vault system contracts
│   ├── DHYPEToken.sol            # Core token with access control
│   ├── DHYPEMinter.sol           # User deposit handling
│   ├── USDT0ArbitrageVaultV2.sol # ERC-4626 vault implementation
│   └── DHYPEOracle.sol           # Price feed integration
├── trading_bot/                   # Python automation system
│   ├── bot.py                    # Main orchestration (Level 4)
│   ├── positions/                # Business logic (Level 3)
│   ├── atomic/                   # Exchange interactions (Level 2)
│   ├── exchanges/                # Hyperliquid SDK (Level 1)
│   ├── utils/                    # Foundation layer (Level 0)
│   └── models/                   # Data structures
└── docs/                         # Comprehensive documentation
    ├── corewriter-contracts.md
    ├── vault-contracts.md
    ├── arbitrage-bot.md
    └── system-integration.md
```

## 💡 How It Works

### User Journey

1. **Deposit** - Users deposit USDT0 into DHYPEMinter contract
2. **Token Issuance** - Receive dHYPE tokens representing vault shares
3. **Fund Deployment** - Funds transferred to trading wallet via CoreWriter
4. **Arbitrage Execution** - Python bot executes delta-neutral strategies
5. **Yield Distribution** - Funding fees captured and distributed to token holders

### Technical Flow

```mermaid
sequenceDiagram
    participant User
    participant Vault
    participant CoreWriter
    participant HyperliquidCore
    participant PythonBot

    User->>Vault: Deposit USDT0
    Vault->>User: Mint dHYPE tokens
    Vault->>CoreWriter: Deploy funds
    CoreWriter->>HyperliquidCore: Execute trades
    PythonBot->>HyperliquidCore: Monitor positions
    PythonBot->>CoreWriter: Rebalance if needed
    HyperliquidCore-->>Vault: Return profits
    Vault->>User: Higher share price
```

## 🔧 Core Components

### Smart Contracts

#### CoreWriter Integration
- **FundingArbitrageBot.sol** - Automated arbitrage orchestration
- **PositionMonitor.sol** - Real-time monitoring via precompiles
- **Direct Core Access** - Sub-second execution with minimal fees

#### Vault System
- **DHYPEToken.sol** - ERC-20 token with controlled minting
- **DHYPEMinter.sol** - User deposit and token issuance
- **USDT0ArbitrageVaultV2.sol** - ERC-4626 compatible vault

### Python Automation

#### 4-Layer Architecture
- **Level 4**: Bot Orchestration - Main coordination and cycles
- **Level 3**: Position Operations - Business logic and strategy
- **Level 2**: Atomic Operations - Exchange interactions
- **Level 1**: Exchange Implementation - Hyperliquid SDK
- **Level 0**: Foundation - Infrastructure and utilities

#### Key Features
- 1-minute execution cycles
- Priority-based operation scheduling
- Comprehensive risk management
- Real-time Telegram notifications

## 📊 Performance Metrics

### Target Performance
- **APY**: 15-30% based on funding rates
- **Delta Accuracy**: >99% time within 0.1% threshold
- **Capital Efficiency**: 80-95% deployment ratio
- **Funding Capture**: 85-95% of available opportunities
- **System Uptime**: >99.5% operational availability

### Risk Management
- **Liquidation Prevention**: 15% margin ratio warnings
- **Emergency Procedures**: Automated stop-loss mechanisms
- **Position Limits**: Configurable maximum exposure
- **Multi-layer Validation**: Contract + bot + precompile checks

## 🛡️ Security Features

### Access Control
- Role-based permissions for all critical functions
- Multi-signature requirements for admin operations
- Time-locked configuration changes
- Emergency pause capabilities

### Risk Controls
- Real-time liquidation risk monitoring
- Automated position rebalancing
- Kill-switch mechanisms
- Comprehensive audit trails

### Operational Security
- Secure private key management
- Encrypted configuration storage
- Rate limiting and retry logic
- Graceful failure handling

## 📚 Documentation

- **[CoreWriter Contracts](docs/corewriter-contracts.md)** - Smart contract integration details
- **[Vault Contracts](docs/vault-contracts.md)** - ERC-4626 vault system
- **[Arbitrage Bot](docs/arbitrage-bot.md)** - Python automation architecture
- **[System Integration](docs/system-integration.md)** - Complete integration overview

## 🚨 Risk Disclaimers

- **Smart Contract Risk**: Contracts are experimental and may contain bugs
- **Market Risk**: Funding rates can be volatile and unpredictable
- **Liquidation Risk**: Positions may be liquidated in extreme market conditions
- **Operational Risk**: Bot failures could impact performance
- **Regulatory Risk**: DeFi regulations are evolving and uncertain

## 🛠️ Development

### Smart Contract Development

```bash
# Install dependencies
npm install

# Compile contracts
npx hardhat compile

# Run tests
npx hardhat test

# Deploy to testnet
npx hardhat deploy --network testnet
```

### Bot Development

```bash
# Install development dependencies
pip install -r requirements-dev.txt

# Run tests
pytest tests/

# Code formatting
black trading_bot/
isort trading_bot/

# Type checking
mypy trading_bot/
```

### Environment Setup

```bash
# Required environment variables
export HYPERLIQUID_PRIVATE_KEY="your_private_key"
export TELEGRAM_BOT_TOKEN="your_telegram_token"
export TELEGRAM_CHAT_ID="your_chat_id"
export WEB3_PROVIDER_URL="your_web3_endpoint"
```

## 🤝 Contributing

We welcome contributions! Please see our [Contributing Guidelines](CONTRIBUTING.md) for details.

1. Fork the repository
2. Create your feature branch (`git checkout -b feature/AmazingFeature`)
3. Commit your changes (`git commit -m 'Add some AmazingFeature'`)
4. Push to the branch (`git push origin feature/AmazingFeature`)
5. Open a Pull Request

## 📄 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## 🔗 Links

- **Website**: [https://basis.finance](https://basis.finance)
- **Documentation**: [https://docs.basis.finance](https://docs.basis.finance)
- **Telegram**: [https://t.me/basisprotocol](https://t.me/basisprotocol)
- **Twitter**: [https://twitter.com/BasisProtocol](https://twitter.com/BasisProtocol)

## ⚡ Why Basis Protocol?

### Competitive Advantages

| Feature | Traditional EVM | Basis Protocol |
|---------|----------------|----------------|
| **Execution** | EVM → Wrapper → Core | Smart Contract → CoreWriter → Core |
| **Fees** | High (multiple layers) | Low (direct Core access) |
| **Latency** | Multiple network hops | Sub-second via precompiles |
| **Precision** | EVM limitations | Native Core mathematics |
| **Integration** | Limited composability | Full EVM + Core benefits |

### Market Opportunity

- **Hyperliquid Core**: $5B+ OI, $2-5B daily volume
- **Funding Fees**: $10-20M generated daily
- **APY Potential**: 100%+ during funding spikes
- **First Mover**: Native Core integration advantage
- **Scalability**: Growing HyperEVM ecosystem

---

**Basis Protocol** - Unlocking native Hyperliquid Core efficiency for institutional-grade DeFi yield strategies.

*Built with ❤️ for the Hyperliquid ecosystem*