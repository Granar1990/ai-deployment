param([string]$TaskName = "ALTO Portfolio Monitor", [int]$Port = 8765)
Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
Remove-NetFirewallRule -DisplayName "$TaskName ($Port)" -ErrorAction SilentlyContinue
Write-Host "Removed the scheduled task and firewall rule. Your config\ and data\ folders were left in place."
