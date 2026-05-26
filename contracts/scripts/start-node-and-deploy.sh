#!/bin/sh
set -e

DEPLOY_FILE="${DEPLOYED_PATH:-/shared/deployed.json}"
HARDHAT="./node_modules/.bin/hardhat"

if [ ! -x "$HARDHAT" ]; then
  echo "[blockchain] ERROR: Local Hardhat binary not found at $HARDHAT"
  echo "[blockchain] node_modules was not installed correctly during Docker build. Rebuild with: docker compose build --no-cache blockchain"
  exit 1
fi

rm -f "$DEPLOY_FILE"
rm -rf artifacts cache

echo "[blockchain] Using local Hardhat: $($HARDHAT --version)"
echo "[blockchain] Compiling smart contracts with local solc-js..."
$HARDHAT compile

echo "[blockchain] Starting local Hardhat node..."
$HARDHAT node --hostname 0.0.0.0 > /tmp/hardhat-node.log 2>&1 &
NODE_PID=$!

for i in $(seq 1 60); do
  if curl -s -X POST http://127.0.0.1:8545 \
    -H "Content-Type: application/json" \
    --data '{"jsonrpc":"2.0","method":"eth_blockNumber","params":[],"id":1}' >/dev/null; then
    echo "[blockchain] Node is ready."
    break
  fi
  echo "[blockchain] Waiting for node... $i"
  sleep 1
  if [ "$i" = "60" ]; then
    echo "[blockchain] Node did not start in time. Hardhat log:"
    cat /tmp/hardhat-node.log || true
    exit 1
  fi
done

echo "[blockchain] Deploying contracts..."
$HARDHAT run scripts/deploy.js --network localhost

echo "[blockchain] Deployment file: $DEPLOY_FILE"
cat "$DEPLOY_FILE" || true

echo "[blockchain] Hardhat node log follows."
tail -f /tmp/hardhat-node.log &
wait $NODE_PID
