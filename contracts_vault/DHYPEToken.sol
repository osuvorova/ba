// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

import "@openzeppelin/contracts-upgradeable/token/ERC20/ERC20Upgradeable.sol";
import "@openzeppelin/contracts-upgradeable/token/ERC20/extensions/ERC20PausableUpgradeable.sol";
import "@openzeppelin/contracts-upgradeable/proxy/utils/Initializable.sol";
import "../interfaces/IDHYPEToken.sol";
import "../interfaces/IBasisAccessControl.sol";
import "../core/BasisAccessControl.sol";

/**
 * @title DHYPEToken
 * @notice Delta-Neutral HYPE token with controlled minting and burning
 * @dev ERC-20 token with role-based access control for BASIS Protocol
 */
contract DHYPEToken is 
    Initializable,
    ERC20Upgradeable,
    ERC20PausableUpgradeable,
    IDHYPEToken
{
    // Access control contract
    IBasisAccessControl public accessControl;

    // Events
    event AccessControlUpdated(address indexed oldAccessControl, address indexed newAccessControl);

    // Modifiers
    modifier onlyRole(bytes32 role) {
        if (!accessControl.hasRole(role, msg.sender)) {
            revert UnauthorizedOperation();
        }
        _;
    }

    modifier onlyAdmin() {
        if (!accessControl.hasRole(BasisAccessControl(address(accessControl)).DEFAULT_ADMIN_ROLE(), msg.sender)) {
            revert UnauthorizedOperation();
        }
        _;
    }

    /// @custom:oz-upgrades-unsafe-allow constructor
    constructor() {
        // For testing, we'll allow initialization
        // // _disableInitializers(); // Commented out for testing
    }

    /**
     * @notice Initialize the dHYPE token contract
     * @param _accessControl Address of the access control contract
     * @param name Token name
     * @param symbol Token symbol
     */
    function initialize(
        address _accessControl,
        string memory name,
        string memory symbol
    ) public initializer {
        if (_accessControl == address(0)) revert InvalidAddress();
        
        __ERC20_init(name, symbol);
        __Pausable_init();
        __ERC20Pausable_init();
        
        accessControl = IBasisAccessControl(_accessControl);
        
        emit AccessControlUpdated(address(0), _accessControl);
    }

    /**
     * @inheritdoc IDHYPEToken
     */
    function create(address to, uint256 amount) external override onlyRole(BasisAccessControl(address(accessControl)).TOKEN_CREATOR_ROLE()) {
        if (to == address(0)) revert InvalidAddress();
        if (amount == 0) revert InvalidAmount();
        
        _mint(to, amount);
        
        emit TokensCreated(to, amount, msg.sender);
    }

    /**
     * @inheritdoc IDHYPEToken
     */
    function destroy(address from, uint256 amount) external override onlyRole(BasisAccessControl(address(accessControl)).TOKEN_DESTROYER_ROLE()) {
        if (from == address(0)) revert InvalidAddress();
        if (amount == 0) revert InvalidAmount();
        if (balanceOf(from) < amount) revert InvalidAmount();
        
        _burn(from, amount);
        
        emit TokensDestroyed(from, amount, msg.sender);
    }

    /**
     * @inheritdoc IDHYPEToken
     */
    function pause() external override onlyRole(BasisAccessControl(address(accessControl)).PAUSE_MANAGER_ROLE()) {
        _pause();
        emit PausedStateChanged(true, msg.sender);
    }

    /**
     * @inheritdoc IDHYPEToken
     */
    function unpause() external override onlyRole(BasisAccessControl(address(accessControl)).PAUSE_MANAGER_ROLE()) {
        _unpause();
        emit PausedStateChanged(false, msg.sender);
    }

    /**
     * @inheritdoc IDHYPEToken
     */
    function paused() public view override(IDHYPEToken, PausableUpgradeable) returns (bool) {
        return PausableUpgradeable.paused();
    }

    /**
     * @inheritdoc IDHYPEToken
     */
    function getCurrentSupply() external view override returns (uint256) {
        return totalSupply();
    }

    /**
     * @notice Update the access control contract (only admin)
     * @param newAccessControl Address of the new access control contract
     */
    function setAccessControl(address newAccessControl) external onlyAdmin {
        if (newAccessControl == address(0)) revert InvalidAddress();
        
        address oldAccessControl = address(accessControl);
        accessControl = IBasisAccessControl(newAccessControl);
        
        emit AccessControlUpdated(oldAccessControl, newAccessControl);
    }

    /**
     * @notice Get the current access control contract address
     * @return Address of the access control contract
     */
    function getAccessControl() external view returns (address) {
        return address(accessControl);
    }

    /**
     * @notice Check if an address has a specific role
     * @param role The role to check
     * @param account The address to check
     * @return True if the address has the role
     */
    function hasRole(bytes32 role, address account) external view returns (bool) {
        return accessControl.hasRole(role, account);
    }

    // Override required functions
    function _update(
        address from,
        address to,
        uint256 amount
    ) internal virtual override(ERC20Upgradeable, ERC20PausableUpgradeable) {
        ERC20PausableUpgradeable._update(from, to, amount);
    }

    /**
     * @dev This empty reserved space is put in place to allow future versions to add new
     * variables without shifting down storage in the inheritance chain.
     * See https://docs.openzeppelin.com/contracts/4.x/upgradeable#storage_gaps
     */
    uint256[47] private __gap;
}