// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "@openzeppelin/contracts/security/ReentrancyGuard.sol";
import "./DataTrustToken.sol";

/// @title DatasetMarketplace
/// @notice Marketplace registry and access-control layer for datasets.
/// @dev Dataset files are stored off-chain. Blockchain stores file hash, price, owner, AI quality score and purchase rights.
contract DatasetMarketplace is ReentrancyGuard {
    struct Dataset {
        uint256 id;
        address owner;
        string metadataURI;
        bytes32 fileHash;
        uint256 price;
        uint8 aiScore;
        bool exists;
        uint256 purchases;
        uint256 createdAt;
    }

    DataTrustToken public immutable token;
    address public platformWallet;

    uint256 public nextDatasetId;
    uint16 public platformFeeBps;
    uint16 public burnFeeBps;

    mapping(uint256 => Dataset) public datasets;
    mapping(uint256 => mapping(address => bool)) public hasAccess;
    mapping(uint256 => mapping(address => bool)) public hasReviewed;
    mapping(uint256 => uint256) public ratingSum;
    mapping(uint256 => uint256) public ratingCount;

    event DatasetRegistered(
        uint256 indexed datasetId,
        address indexed owner,
        bytes32 indexed fileHash,
        uint256 price,
        uint8 aiScore,
        string metadataURI
    );

    event DatasetPurchased(
        uint256 indexed datasetId,
        address indexed buyer,
        address indexed seller,
        uint256 price,
        uint256 sellerAmount,
        uint256 platformAmount,
        uint256 burnAmount
    );

    event DatasetReviewed(uint256 indexed datasetId, address indexed reviewer, uint8 rating);
    event FeesUpdated(uint16 platformFeeBps, uint16 burnFeeBps);
    event PlatformWalletUpdated(address indexed platformWallet);

    modifier onlyPlatform() {
        require(msg.sender == platformWallet, "Marketplace: only platform wallet");
        _;
    }

    constructor(
        address tokenAddress,
        address initialPlatformWallet,
        uint16 initialPlatformFeeBps,
        uint16 initialBurnFeeBps
    ) {
        require(tokenAddress != address(0), "Marketplace: zero token");
        require(initialPlatformWallet != address(0), "Marketplace: zero platform wallet");
        require(initialPlatformFeeBps <= 2_000, "Marketplace: platform fee too high");
        require(initialBurnFeeBps <= initialPlatformFeeBps, "Marketplace: burn fee cannot exceed platform fee");

        token = DataTrustToken(tokenAddress);
        platformWallet = initialPlatformWallet;
        platformFeeBps = initialPlatformFeeBps;
        burnFeeBps = initialBurnFeeBps;
    }

    function registerDataset(
        address owner,
        string calldata metadataURI,
        bytes32 fileHash,
        uint256 price,
        uint8 aiScore
    ) external onlyPlatform returns (uint256) {
        require(owner != address(0), "Marketplace: zero owner");
        require(bytes(metadataURI).length > 0, "Marketplace: metadata required");
        require(fileHash != bytes32(0), "Marketplace: file hash required");
        require(price > 0, "Marketplace: price required");
        require(aiScore <= 100, "Marketplace: bad AI score");

        nextDatasetId += 1;
        uint256 datasetId = nextDatasetId;

        datasets[datasetId] = Dataset({
            id: datasetId,
            owner: owner,
            metadataURI: metadataURI,
            fileHash: fileHash,
            price: price,
            aiScore: aiScore,
            exists: true,
            purchases: 0,
            createdAt: block.timestamp
        });

        hasAccess[datasetId][owner] = true;

        emit DatasetRegistered(datasetId, owner, fileHash, price, aiScore, metadataURI);
        return datasetId;
    }

    function purchaseDataset(uint256 datasetId) external nonReentrant {
        Dataset storage ds = datasets[datasetId];
        require(ds.exists, "Marketplace: dataset not found");
        require(msg.sender != ds.owner, "Marketplace: owner already has access");
        require(!hasAccess[datasetId][msg.sender], "Marketplace: already purchased");

        uint256 burnAmount = (ds.price * burnFeeBps) / 10_000;
        uint256 platformAmount = (ds.price * (platformFeeBps - burnFeeBps)) / 10_000;
        uint256 sellerAmount = ds.price - burnAmount - platformAmount;

        require(token.transferFrom(msg.sender, ds.owner, sellerAmount), "Marketplace: seller transfer failed");

        if (platformAmount > 0) {
            require(token.transferFrom(msg.sender, platformWallet, platformAmount), "Marketplace: fee transfer failed");
        }

        if (burnAmount > 0) {
            require(token.transferFrom(msg.sender, address(this), burnAmount), "Marketplace: burn transfer failed");
            token.burn(burnAmount);
        }

        hasAccess[datasetId][msg.sender] = true;
        ds.purchases += 1;

        emit DatasetPurchased(
            datasetId,
            msg.sender,
            ds.owner,
            ds.price,
            sellerAmount,
            platformAmount,
            burnAmount
        );
    }

    function reviewDataset(uint256 datasetId, uint8 rating) external {
        require(datasets[datasetId].exists, "Marketplace: dataset not found");
        require(hasAccess[datasetId][msg.sender], "Marketplace: no access");
        require(msg.sender != datasets[datasetId].owner, "Marketplace: owner cannot review");
        require(!hasReviewed[datasetId][msg.sender], "Marketplace: already reviewed");
        require(rating >= 1 && rating <= 5, "Marketplace: rating must be 1..5");

        hasReviewed[datasetId][msg.sender] = true;
        ratingSum[datasetId] += rating;
        ratingCount[datasetId] += 1;

        emit DatasetReviewed(datasetId, msg.sender, rating);
    }

    function averageRating(uint256 datasetId) external view returns (uint256) {
        if (ratingCount[datasetId] == 0) {
            return 0;
        }
        return (ratingSum[datasetId] * 100) / ratingCount[datasetId];
    }

    function setFees(uint16 newPlatformFeeBps, uint16 newBurnFeeBps) external onlyPlatform {
        require(newPlatformFeeBps <= 2_000, "Marketplace: platform fee too high");
        require(newBurnFeeBps <= newPlatformFeeBps, "Marketplace: burn fee cannot exceed platform fee");
        platformFeeBps = newPlatformFeeBps;
        burnFeeBps = newBurnFeeBps;
        emit FeesUpdated(newPlatformFeeBps, newBurnFeeBps);
    }

    function setPlatformWallet(address newPlatformWallet) external onlyPlatform {
        require(newPlatformWallet != address(0), "Marketplace: zero platform wallet");
        platformWallet = newPlatformWallet;
        emit PlatformWalletUpdated(newPlatformWallet);
    }
}
