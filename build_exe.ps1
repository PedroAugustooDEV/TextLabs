$ErrorActionPreference = "Stop"

$baseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $baseDir

if (-not (Test-Path -LiteralPath ".\.venv\Scripts\python.exe")) {
    throw "Nao encontrei .\.venv\Scripts\python.exe. Crie a venv antes de compilar."
}

if (-not (Test-Path -LiteralPath ".\ffmpeg.exe")) {
    throw "Nao encontrei .\ffmpeg.exe. Copie o ffmpeg.exe para esta pasta antes de compilar."
}

.\.venv\Scripts\python.exe -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --noconsole `
    --name TextLabs `
    --collect-all customtkinter `
    --add-binary "ffmpeg.exe;." `
    app.py

Write-Host ""
Write-Host "Build finalizado."
Write-Host "Abra: $baseDir\dist\TextLabs\TextLabs.exe"
