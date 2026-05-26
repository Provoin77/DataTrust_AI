require("@nomicfoundation/hardhat-ethers");
const { subtask } = require("hardhat/config");
const { TASK_COMPILE_SOLIDITY_GET_SOLC_BUILD } = require("hardhat/builtin-tasks/task-names");

// В Docker/локальной сети Hardhat иногда не может скачать компилятор Solidity
// с binaries.soliditylang.org. Поэтому используем solc-js из npm-пакета `solc`,
// который устанавливается на этапе `npm install` вместе с остальными зависимостями.
// Так проект не зависит от отдельной загрузки компилятора во время старта контейнера.
subtask(TASK_COMPILE_SOLIDITY_GET_SOLC_BUILD, async (args, hre, runSuper) => {
  if (args.solcVersion === "0.8.20") {
    return {
      compilerPath: require.resolve("solc/soljson.js"),
      isSolcJs: true,
      version: "0.8.20",
      longVersion: "0.8.20+commit.a1b79de6"
    };
  }
  return runSuper();
});

const accounts = [
  {
    privateKey: "0x1000000000000000000000000000000000000000000000000000000000000001",
    balance: "1000000000000000000000000"
  },
  {
    privateKey: "0x2000000000000000000000000000000000000000000000000000000000000002",
    balance: "1000000000000000000000000"
  },
  {
    privateKey: "0x3000000000000000000000000000000000000000000000000000000000000003",
    balance: "1000000000000000000000000"
  }
];

module.exports = {
  solidity: {
    version: "0.8.20",
    settings: {
      optimizer: {
        enabled: true,
        runs: 200
      }
    }
  },
  networks: {
    hardhat: {
      chainId: 31337,
      accounts
    },
    localhost: {
      url: "http://127.0.0.1:8545",
      chainId: 31337
    }
  }
};
