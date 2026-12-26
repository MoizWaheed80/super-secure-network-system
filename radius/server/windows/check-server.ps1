# Shows if our server is well. It prints no customer names, so a screenshot is safe to send.
try { . "$PSScriptRoot\common.ps1" } catch { 'Open Terminal (Admin) and paste the line there.'; exit 1 }
& ssh.exe -q -i $Key -o BatchMode=yes -o ConnectTimeout=8 -o "UserKnownHostsFile=$Known" "sr@$Ip" 'sudo superradius health'
if ($LASTEXITCODE) { Write-Host 'Our server does not answer.' -ForegroundColor Yellow; if (Get-Command Get-VM -ErrorAction SilentlyContinue) { Get-VM -Name SuperRadius -ErrorAction SilentlyContinue | Select-Object Name, State, Uptime } }
