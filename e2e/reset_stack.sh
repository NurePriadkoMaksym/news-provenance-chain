#!/usr/bin/env bash
# Starts a clean local stack: Hardhat node -> deploy -> register model -> oracle -> backend -> frontend (production build).
# Logs: /tmp/stack-*.log. Stop with: pkill -f "hardhat node|oracle.service|uvicorn backend|vite preview"
set -euo pipefail
cd "$(dirname "$0")/.."
export SOLC_LOCAL=1
ADMIN_KEY=0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80   # public Hardhat development keys
ORACLE_KEY=0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d
pkill -f "hardhat node|oracle.service|uvicorn backend|vite preview" 2>/dev/null || true
sleep 1
rm -rf offchain-data oracle/state.json oracle/logs deployments/localhost.json
nohup npx hardhat node > /tmp/stack-node.log 2>&1 &
for _ in $(seq 1 60); do (echo > /dev/tcp/127.0.0.1/8545) 2>/dev/null && break; sleep 0.5; done
npx hardhat run scripts/deploy.js --network localhost > /tmp/stack-deploy.log
ADMIN_PRIVATE_KEY=$ADMIN_KEY python3 -m oracle.register_model --network localhost
ORACLE_PRIVATE_KEY=$ORACLE_KEY nohup python3 -m oracle.service --network localhost --poll 2 > /tmp/stack-oracle.log 2>&1 &
nohup python3 -m uvicorn backend.app:app --port 8000 > /tmp/stack-api.log 2>&1 &
(cd frontend && [ -d dist ] || npx vite build >/dev/null; nohup npx vite preview --host 127.0.0.1 > /tmp/stack-ui.log 2>&1 &)
for _ in $(seq 1 40); do curl -sf localhost:5173/api/health >/dev/null && break; sleep 0.5; done
curl -s localhost:5173/api/health; echo
