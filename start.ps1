<#
  AI Game Art Studio - Windows launcher.
  Usage:  powershell -ExecutionPolicy Bypass -File .\start.ps1 [-Port 8870] [-Workspace D:\Art\ws] [-AssetsLocal "G:\My Drive\GameArt\assets_local"] [-ComfyUrl http://127.0.0.1:8188] [-NoBrowser]
  First run creates .venv and installs requirements. The studio works without ComfyUI.
#>
param(
  [int]$Port = 8870,
  [string]$Workspace = "",
  [string]$AssetsLocal = "",
  [string]$ComfyUrl = "",
  [switch]$NoBrowser
)
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

# Load .env (KEY=VALUE lines) if present
if (Test-Path ".env") {
  Get-Content ".env" -Encoding UTF8 | Where-Object { $_ -match '^\s*[A-Za-z_][A-Za-z0-9_]*=' } | ForEach-Object {
    $k, $v = $_ -split '=', 2
    $val = $v.Trim()
    if ($val.Length -ge 2 -and (($val.StartsWith('"') -and $val.EndsWith('"')) -or ($val.StartsWith("'") -and $val.EndsWith("'")))) {
      $val = $val.Substring(1, $val.Length - 2).Trim()
    }
    [Environment]::SetEnvironmentVariable($k.Trim(), $val, "Process")
  }
}
# UTF-8 mode as a safety net (all studio I/O is explicit UTF-8; protects user scripts on GBK/cp936/cp1252 systems)
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
if ($Workspace) { $env:ARTSTUDIO_WORKSPACE = $Workspace }
if ($AssetsLocal) { $env:ARTSTUDIO_ASSETS_LOCAL = $AssetsLocal }
if ($ComfyUrl) { $env:COMFYUI_URL = $ComfyUrl }

$pyCmd = $null
if (Get-Command py -ErrorAction SilentlyContinue) { $pyCmd = @("py", "-3") }
elseif (Get-Command python -ErrorAction SilentlyContinue) { $pyCmd = @("python") }
if (-not $pyCmd) { Write-Error "Python 3.10+ not found. Install from https://www.python.org/downloads/ (tick 'Add python.exe to PATH')."; exit 1 }
$pyExe = $pyCmd[0]; $pyArgs = @($pyCmd | Select-Object -Skip 1)
$ver = & $pyExe @pyArgs -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ([version]$ver -lt [version]"3.10") { Write-Error "Python $ver found; 3.10 or newer is required."; exit 1 }

if (-not (Test-Path ".venv\Scripts\python.exe")) {
  Write-Host "Creating virtual environment (.venv) with Python $ver ..."
  & $pyExe @pyArgs -m venv .venv
  & .venv\Scripts\python.exe -m pip install --upgrade pip
  & .venv\Scripts\python.exe -m pip install -r requirements.txt
  if ($LASTEXITCODE -ne 0) { Write-Error "Dependency installation failed (see docs/deployment-windows.md for offline wheels)."; exit 1 }
}
if (-not $NoBrowser) { Start-Job -ScriptBlock { param($p) Start-Sleep 2; Start-Process "http://127.0.0.1:$p/" } -ArgumentList $Port | Out-Null }
& .venv\Scripts\python.exe -m artstudio serve --port $Port
