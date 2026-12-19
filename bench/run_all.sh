#!/usr/bin/env bash
# ЛР 4: відтворення всіх експериментів. Сирі результати -> reports/lr4/raw, графіки -> reports/lr4/fig.
# Потрібно: npm install, pip install -r requirements.txt, вільні порти 8545, 8546, 8000, 8001, 8100.
# Тривалість: ~1,5 год (найдовші — ML-експерименти і замір із 12-секундними блоками).
set -euo pipefail
cd "$(dirname "$0")/.."
export SOLC_LOCAL=1 PYTHONUTF8=1
PY=${PY:-python}
ADMIN_KEY=0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80   # public Hardhat development keys
ORACLE_KEY=0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d
wait_port() { for _ in $(seq 1 120); do (echo > /dev/tcp/127.0.0.1/$1) 2>/dev/null && return; sleep 1; done; echo "port $1 not ready"; exit 1; }
PIDS=()
trap 'kill ${PIDS[@]} 2>/dev/null || true' EXIT

# --- E2 gas (in-process network), attacks on contracts, public networks, costs
HH_ACCOUNTS=80 npx hardhat run bench/gas-scaling.js
HH_ACCOUNTS=40 npx hardhat run bench/attacks.js
$PY bench/public_networks.py
$PY bench/costs_lr4.py

# --- stack on :8545 (automine)
rm -rf offchain-data oracle/state.json oracle/logs deployments/localhost.json
HH_ACCOUNTS=260 npx hardhat node > /tmp/lr4-node.log 2>&1 & PIDS+=($!); wait_port 8545
npx hardhat run scripts/deploy.js --network localhost
ADMIN_PRIVATE_KEY=$ADMIN_KEY $PY -m oracle.register_model --network localhost
ORACLE_PRIVATE_KEY=$ORACLE_KEY $PY -m oracle.service --network localhost --poll 1 > /tmp/lr4-oracle.log 2>&1 & ORACLE=$!; PIDS+=($ORACLE)
$PY -m uvicorn backend.app:app --port 8000 --log-level warning > /tmp/lr4-api.log 2>&1 & PIDS+=($!); wait_port 8000

# --- E1 latency, E3 load, NFR 5, E4 end-to-end
REPS=30 LABEL=local-automine npx hardhat run bench/latency.js --network localhost
$PY bench/load.py scenario --levels 10 50 100 200 --reps 5
$PY bench/load.py components --levels 1 10 50 100 --reps 5
$PY bench/load.py rounds --rounds 100 --reps 5
$PY bench/e2e_timing.py --n 20 --label automine

# --- attacks on oracle/API/storage and failures (the script runs its own oracle)
kill $ORACLE
$PY bench/offchain_attacks.py

# --- E1/E4 on a chain with 12 s blocks (:8546)
HH_INTERVAL=12000 npx hardhat node --port 8546 > /tmp/lr4-node12.log 2>&1 & PIDS+=($!); wait_port 8546
REPS=20 JITTER_MS=12000 LABEL=local-12s LOCAL_RPC_URL=http://127.0.0.1:8546 npx hardhat run bench/latency.js --network localhost
npx hardhat run scripts/deploy.js --network local12
ADMIN_PRIVATE_KEY=$ADMIN_KEY $PY -m oracle.register_model --network local12 --rpc-url http://127.0.0.1:8546
ORACLE_PRIVATE_KEY=$ORACLE_KEY $PY -m oracle.service --network local12 --rpc-url http://127.0.0.1:8546 --poll 1 --state oracle/state12.json --log oracle/logs/oracle12.jsonl > /tmp/lr4-oracle12.log 2>&1 & PIDS+=($!)
NETWORK=local12 RPC_URL=http://127.0.0.1:8546 $PY -m uvicorn backend.app:app --port 8001 --log-level warning > /tmp/lr4-api12.log 2>&1 & PIDS+=($!); wait_port 8001
$PY bench/e2e_timing.py --n 10 --label 12s --rpc http://127.0.0.1:8546 --api http://127.0.0.1:8001 --network local12 --oracle-log oracle/logs/oracle12.jsonl

# --- centralized baseline (:8100)
rm -f centralized/central.db*
$PY -m uvicorn centralized.app:app --port 8100 --log-level warning > /tmp/lr4-central.log 2>&1 & PIDS+=($!); wait_port 8100
$PY bench/centralized_bench.py latency --n 100
$PY bench/centralized_bench.py tamper
$PY bench/centralized_bench.py load

# --- model experiments (CPU, ~40 min)
for m in compare robust curve adversarial; do $PY bench/ml_experiments.py $m; done
ADMIN_PRIVATE_KEY=$ADMIN_KEY $PY bench/model_versions.py

$PY bench/plots.py
echo "done: reports/lr4/raw, reports/lr4/fig"
