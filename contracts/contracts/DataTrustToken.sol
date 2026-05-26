// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import "@openzeppelin/contracts/token/ERC20/extensions/ERC20Burnable.sol";
import "@openzeppelin/contracts/access/Ownable.sol";

/// @title DataTrustToken
/// @notice Utility-token for the DataTrust AI marketplace.
/// @dev Local educational ERC-20 token. In production, minting policy would be DAO-governed.
contract DataTrustToken is ERC20, ERC20Burnable, Ownable {
    uint256 public constant MAX_SUPPLY = 10_000_000 * 10 ** 18;
    uint256 public constant INITIAL_SUPPLY = 1_000_000 * 10 ** 18;

    event Minted(address indexed to, uint256 amount);

    constructor(address initialOwner) ERC20("DataTrust AI Token", "DTAI") {
        _transferOwnership(initialOwner);
        _mint(initialOwner, INITIAL_SUPPLY);
    }

    /// @notice Demo mint function with hard maximum supply.
    /// @dev Left for local testing and roadmap scenarios. In real project this must be governed by DAO/vesting rules.
    function mint(address to, uint256 amount) external onlyOwner {
        require(totalSupply() + amount <= MAX_SUPPLY, "DTAI: max supply exceeded");
        _mint(to, amount);
        emit Minted(to, amount);
    }
}
