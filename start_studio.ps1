# AI Commercial Drama Studio - One-Click Launcher (PowerShell 5.1 safe)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$BackendDir = Join-Path $Root "backend"
$FrontendDir = Join-Path $Root "frontend"

Write-Host "=== 1. Seeding demo data and Toonflow sample canvas ===" -ForegroundColor Cyan
& (Join-Path $BackendDir ".venv\Scripts\python.exe") (Join-Path $BackendDir "scripts\seed_demo.py")

Write-Host "=== 2. Starting Backend FastAPI (http://127.0.0.1:8000) ===" -ForegroundColor Green
Start-Process powershell -ArgumentList @(
    "-NoExit",
    "-Command",
    "Set-Location '$BackendDir'; .\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000 --reload"
)

Write-Host "=== 3. Starting Frontend Studio (http://localhost:5173) ===" -ForegroundColor Green
Start-Process powershell -ArgumentList @(
    "-NoExit",
    "-Command",
    "Set-Location '$FrontendDir'; npm run dev"
)

Write-Host ""
Write-Host "Studio started! Open browser: http://localhost:5173" -ForegroundColor Yellow
Write-Host "Backend Swagger Docs: http://127.0.0.1:8000/docs" -ForegroundColor Yellow
