# Windows version of e2e/reset_stack.sh: clean local stack for manual testing.
# Hardhat node -> deploy -> register model -> seed demo articles -> oracle -> backend -> frontend (Vite dev).
# Each long-running part opens in its own PowerShell window; close the windows to stop the stack.
#
# Usage (from the project root):
#   powershell -ExecutionPolicy Bypass -File e2e\start_stack.ps1
#   powershell -ExecutionPolicy Bypass -File e2e\start_stack.ps1 -Python C:\path\to\venv\Scripts\python.exe -VotingPeriod 120
param(
    [string]$Python = "python",
    [int]$VotingPeriod = 120,        # seconds; the contract minimum is 60
    [string]$MinStake = "0.001"      # ETH
)
$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $Root

# Public Hardhat development keys (accounts #0 and #1). Never use them on a real network.
$AdminKey  = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
$OracleKey = "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d"

function Test-Port($port) {
    try { $c = New-Object Net.Sockets.TcpClient; $c.Connect("127.0.0.1", $port); $c.Close(); return $true } catch { return $false }
}
foreach ($p in 8545, 8000, 5173) {
    if (Test-Port $p) { throw "Port $p is busy. Close the previous stack windows first." }
}

# Explicit values win over .env (hardhat.config.js loads .env without overriding existing variables).
$env:SOLC_LOCAL = "1"
$env:PYTHONUTF8 = "1"
$env:VOTING_PERIOD = "$VotingPeriod"
$env:MIN_STAKE = $MinStake

Remove-Item -Recurse -Force -ErrorAction SilentlyContinue offchain-data, oracle\state.json, oracle\logs, deployments\localhost.json

function Start-Window($title, $command) {
    $full = "`$Host.UI.RawUI.WindowTitle='$title'; Set-Location '$Root'; `$env:SOLC_LOCAL='1'; `$env:PYTHONUTF8='1'; $command"
    Start-Process powershell -ArgumentList "-NoExit", "-NoProfile", "-Command", $full | Out-Null
}

Write-Host "1/6 Hardhat node (http://127.0.0.1:8545, chainId 31337)"
Start-Window "hardhat node" "npx hardhat node"
for ($i = 0; $i -lt 120 -and -not (Test-Port 8545); $i++) { Start-Sleep -Milliseconds 500 }
if (-not (Test-Port 8545)) { throw "Hardhat node did not start" }

Write-Host "2/6 Deploy contracts (voting period $VotingPeriod s, min stake $MinStake ETH)"
npx hardhat run scripts/deploy.js --network localhost
if ($LASTEXITCODE) { throw "deploy failed" }

Write-Host "3/6 Register model version on chain"
$env:ADMIN_PRIVATE_KEY = $AdminKey
& $Python -m oracle.register_model --network localhost
if ($LASTEXITCODE) { throw "register_model failed" }
Remove-Item Env:ADMIN_PRIVATE_KEY

Write-Host "4/6 Seed demo publisher and articles"
npx hardhat run scripts/seed.js --network localhost
if ($LASTEXITCODE) { throw "seed failed" }

Write-Host "5/6 Oracle service and backend API (http://127.0.0.1:8000)"
Start-Window "oracle" "`$env:ORACLE_PRIVATE_KEY='$OracleKey'; & '$Python' -m oracle.service --network localhost --poll 2"
Start-Window "api" "& '$Python' -m uvicorn backend.app:app --port 8000"

Write-Host "6/6 Frontend (http://localhost:5173)"
Start-Window "frontend" "npm --prefix frontend run dev"
for ($i = 0; $i -lt 120 -and -not (Test-Port 5173); $i++) { Start-Sleep -Milliseconds 500 }

Write-Host ""
Write-Host "Ready: open http://localhost:5173"
Write-Host "MetaMask: network RPC http://127.0.0.1:8545, chain id 31337, currency ETH."
Write-Host "Verifier accounts: Hardhat #3 0x90F79bf6EB2c4f870365E785982E1f101E93b906, #4 0x15d34AAf54267DB7D7c367839AAf71A00a2C6A65"
Write-Host "(their private keys are printed in the 'hardhat node' window)."
