<#
  Installs the ALTO portfolio monitor on ALTO-1 (Windows 11).
  Run from the repo root in an elevated PowerShell:
      powershell -ExecutionPolicy Bypass -File deploy\windows\install.ps1
  It creates a Python virtual environment, copies example config files (never
  overwriting yours), registers a Scheduled Task that starts the monitor at
  logon, and opens the dashboard port on the Private network profile only.
#>
param(
  [int]$Port = 8765,
  [string]$TaskName = "ALTO Portfolio Monitor"
)
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path "$PSScriptRoot\..\..").Path
Set-Location $Root

if (-not (Get-Command py -ErrorAction SilentlyContinue) -and -not (Get-Command python -ErrorAction SilentlyContinue)) {
  throw "Python 3.10+ is required. Install it from python.org (tick 'Add to PATH') and re-run."
}
$Py = if (Get-Command py -ErrorAction SilentlyContinue) { "py" } else { "python" }

if (-not (Test-Path ".venv")) { & $Py -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -e .

if (-not (Test-Path "config\settings.json")) { Copy-Item "config\settings.example.json" "config\settings.json" }
if (-not (Test-Path "config\holdings.csv"))  { Copy-Item "config\holdings.example.csv"  "config\holdings.csv"
  Write-Host "Edit config\holdings.csv with your real positions." -ForegroundColor Yellow }

$Action  = New-ScheduledTaskAction -Execute "$Root\.venv\Scripts\pythonw.exe" `
           -Argument "-m alto_portfolio.service --config `"$Root\config\settings.json`"" -WorkingDirectory $Root
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$Set     = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
           -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Set -Force | Out-Null

if (-not (Get-NetFirewallRule -DisplayName "$TaskName ($Port)" -ErrorAction SilentlyContinue)) {
  New-NetFirewallRule -DisplayName "$TaskName ($Port)" -Direction Inbound -Protocol TCP -LocalPort $Port `
    -Action Allow -Profile Private | Out-Null
}

Start-ScheduledTask -TaskName $TaskName
Write-Host "Installed. Dashboard: http://$($env:COMPUTERNAME):$Port  (or http://localhost:$Port)" -ForegroundColor Green
