# Full Fused AI Commercial Drama Stack Launcher (RTX 4060 8GB)
# Starts:
#   1. ComfyUI-aki-v3.2 (--lowvram --listen 127.0.0.1 --port 8188)
#   2. Local 8GB Serial Drama Engine Backend (http://127.0.0.1:8000)
#   3. Actor Hub & Storyboard Workbench (http://localhost:5173)
#   4. Toonflow-app Infinite Canvas Studio (Bun)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$BackendDir = Join-Path $Root "backend"
$FrontendDir = Join-Path $Root "frontend"
$ToonflowDir = Join-Path $Root "third_party\Toonflow-app"
$ComfyRoot = "D:\ComfyUI-aki-v3.2\ComfyUI-aki-v3.2"
$ComfyPython = Join-Path $ComfyRoot "python\python.exe"
$ComfyMain = Join-Path $ComfyRoot "ComfyUI\main.py"

Write-Host "=== 1. Starting ComfyUI-aki-v3.2 (--lowvram on 127.0.0.1:8188) ===" -ForegroundColor Cyan
if ((Test-Path $ComfyPython) -and (Test-Path $ComfyMain)) {
    Start-Process powershell -ArgumentList @(
        "-NoExit",
        "-Command",
        "Set-Location '$ComfyRoot\ComfyUI'; & '$ComfyPython' '$ComfyMain' --lowvram --listen 127.0.0.1 --port 8188"
    )
} else {
    Write-Warning "ComfyUI-aki not found at $ComfyRoot; skipping ComfyUI auto-start."
}

Write-Host "=== 2. Seeding Demo Data & Starting 8GB Serial Backend (127.0.0.1:8000) ===" -ForegroundColor Green
& (Join-Path $BackendDir ".venv\Scripts\python.exe") (Join-Path $BackendDir "scripts\seed_demo.py")
Start-Process powershell -ArgumentList @(
    "-NoExit",
    "-Command",
    "Set-Location '$BackendDir'; .\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000 --reload"
)

Write-Host "=== 3. Starting Actor Hub & Storyboard Frontend (http://localhost:5173) ===" -ForegroundColor Green
Start-Process powershell -ArgumentList @(
    "-NoExit",
    "-Command",
    "Set-Location '$FrontendDir'; npm run dev"
)

Write-Host "=== 4. Starting Toonflow-app Studio (Bun) ===" -ForegroundColor Magenta
$BunExe = Join-Path $env:USERPROFILE ".bun\bin\bun.exe"
if (Test-Path $BunExe) {
    Start-Process powershell -ArgumentList @(
        "-NoExit",
        "-Command",
        "`$env:Path = '$env:USERPROFILE\.bun\bin;' + `$env:Path; Set-Location '$ToonflowDir'; bun run dev"
    )
} else {
    Write-Warning "Bun not found at $BunExe; skipping Toonflow-app auto-start."
}

Write-Host ""
Write-Host "All services launched!" -ForegroundColor Yellow
Write-Host "  - ComfyUI-aki (4060 8GB --lowvram): http://127.0.0.1:8188" -ForegroundColor Yellow
Write-Host "  - Local 8GB Drama Engine API:       http://127.0.0.1:8000/docs" -ForegroundColor Yellow
Write-Host "  - Actor Hub & Workbench UI:         http://localhost:5173" -ForegroundColor Yellow
Write-Host "  - Toonflow Provider Plugin:         $Root\toonflow_provider\localDramaStudioProvider.ts" -ForegroundColor Yellow
