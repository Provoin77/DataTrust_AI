const fs = require("fs");
const hre = require("hardhat");
const { ethers, artifacts } = hre;

const PRIVATE_KEYS = {
  platform: "0x1000000000000000000000000000000000000000000000000000000000000001",
  seller: "0x2000000000000000000000000000000000000000000000000000000000000002",
  buyer: "0x3000000000000000000000000000000000000000000000000000000000000003"
};

async function main() {
  const [platform, seller, buyer] = await ethers.getSigners();

  console.log("Deploying with platform wallet:", platform.address);
  console.log("Demo seller wallet:", seller.address);
  console.log("Demo buyer wallet:", buyer.address);

  const Token = await ethers.getContractFactory("DataTrustToken");
  const token = await Token.deploy(platform.address);
  await token.waitForDeployment();
  const tokenAddress = await token.getAddress();

  // 5% total marketplace fee, where 2% is burned and 3% goes to platform wallet.
  const Marketplace = await ethers.getContractFactory("DatasetMarketplace");
  const marketplace = await Marketplace.deploy(tokenAddress, platform.address, 500, 200);
  await marketplace.waitForDeployment();
  const marketplaceAddress = await marketplace.getAddress();

  const demoAmount = ethers.parseUnits("50000", 18);
  await (await token.transfer(seller.address, demoAmount)).wait();
  await (await token.transfer(buyer.address, demoAmount)).wait();

  const tokenArtifact = await artifacts.readArtifact("DataTrustToken");
  const marketplaceArtifact = await artifacts.readArtifact("DatasetMarketplace");

  const deployed = {
    project: "DataTrust AI",
    chainId: 31337,
    localRpcForBrowser: "http://localhost:8545",
    internalRpcForDocker: "http://blockchain:8545",
    contracts: {
      token: {
        name: "DataTrust AI Token",
        symbol: "DTAI",
        address: tokenAddress,
        abi: tokenArtifact.abi,
        initialSupply: "1000000",
        maxSupply: "10000000"
      },
      marketplace: {
        address: marketplaceAddress,
        abi: marketplaceArtifact.abi,
        platformFeeBps: 500,
        burnFeeBps: 200
      }
    },
    demoWallets: {
      platform: {
        label: "Platform / deployer",
        address: platform.address,
        privateKey: PRIVATE_KEYS.platform
      },
      seller: {
        label: "Demo data seller",
        address: seller.address,
        privateKey: PRIVATE_KEYS.seller
      },
      buyer: {
        label: "Demo data buyer",
        address: buyer.address,
        privateKey: PRIVATE_KEYS.buyer
      }
    },
    tokenomics: {
      utility: [
        "payment for dataset access",
        "platform commission accounting",
        "burning part of every purchase",
        "future DAO voting and seller staking"
      ],
      emission: "1,000,000 DTAI initial supply, 10,000,000 DTAI hard cap",
      purchaseSplit: "95% seller, 3% platform treasury, 2% burn in MVP",
      pricing: "Seller sets base price; backend AI recommends price based on quality, rows, columns, PII risk and duplicates."
    }
  };

  const outputPath = process.env.DEPLOYED_PATH || "/shared/deployed.json";
  fs.mkdirSync(require("path").dirname(outputPath), { recursive: true });
  fs.writeFileSync(outputPath, JSON.stringify(deployed, null, 2));

  console.log("DataTrustToken:", tokenAddress);
  console.log("DatasetMarketplace:", marketplaceAddress);
  console.log("Deployment JSON written to:", outputPath);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
