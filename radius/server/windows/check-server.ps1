# Shows if our server is well. It prints no customer names, so a screenshot is safe to send.
$Key = "$env:USERPROFILE\.ssh\super-radius"; $Known = "$env:USERPROFILE\.ssh\super-radius-hosts"
& ssh.exe -q -i $Key -o BatchMode=yes -o ConnectTimeout=8 -o "UserKnownHostsFile=$Known" sr@192.168.78.2 'sudo superradius health'
if ($LASTEXITCODE) { Write-Host 'Our server does not answer.' -ForegroundColor Yellow; if (Get-Command Get-VM -ErrorAction SilentlyContinue) { Get-VM -Name SuperRadius -ErrorAction SilentlyContinue | Select-Object Name, State, Uptime } }
