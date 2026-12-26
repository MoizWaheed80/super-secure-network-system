# Opens the way from the router to our server on this PC. It does not touch the router. Safe to run again.
#   connect-router.ps1             prepares this PC and our server
#   connect-router.ps1 -CopyLine   copies the one line for the router, with its secret, ready to paste in Winbox
#   connect-router.ps1 -Close      closes the way again
param([switch]$CopyLine, [switch]$Close)
$ErrorActionPreference = 'Stop'
$Name = 'SuperRadius'; $Router = '192.0.2.1'; $Ip = '192.168.78.2'; $Rule = 'Super Radius from the router'; $Task = 'Super Radius relay'
$Key = "$env:USERPROFILE\.ssh\super-radius"; $Known = "$env:USERPROFILE\.ssh\super-radius-hosts"
function Halt($Text) { Write-Host "`nSTOPPED: $Text" -ForegroundColor Yellow; exit 1 }
trap { Halt "$($_.Exception.Message) (line $($_.InvocationInfo.ScriptLineNumber)). Send Claude a screenshot." }
function Invoke-Server([string]$Command) { $ErrorActionPreference = 'Continue'; & ssh.exe -i $Key -o BatchMode=yes -o ConnectTimeout=8 -o "UserKnownHostsFile=$Known" "sr@$Ip" $Command 2>$null }

# Asks our server "are you there?" the way the router would: at this PC's own address, with the router's secret.
function Test-Way([string]$At, [int]$Port, [string]$Secret) {
    $Id = [Guid]::NewGuid().ToByteArray(); [byte[]]$Ask = @(12, 1, 0, 38) + $Id + @(80, 18) + (New-Object byte[] 16)
    $Mac = New-Object Security.Cryptography.HMACMD5 (, [Text.Encoding]::ASCII.GetBytes($Secret)); $Mac.ComputeHash($Ask).CopyTo($Ask, 22)
    $Udp = New-Object Net.Sockets.UdpClient; $Udp.Client.ReceiveTimeout = 3000; $From = New-Object Net.IPEndPoint ([Net.IPAddress]::Any), 0
    try { [void]$Udp.Send($Ask, $Ask.Length, $At, $Port); return $Udp.Receive([ref]$From)[0] -in 2, 5 } catch { return $false } finally { $Udp.Close() }
}

if (-not (Get-Command Get-VM -ErrorAction SilentlyContinue)) { Halt 'our server is not on this PC yet. Do step A1 first.' }
if ((Invoke-Server 'echo hello') -ne 'hello') { Halt 'our server does not answer. Send Claude a screenshot.' }
$Pc = (Find-NetRoute -RemoteIPAddress $Router | Where-Object { $_.IPAddress } | Select-Object -First 1).IPAddress

if ($CopyLine) {
    if (-not (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue)) { Halt 'the way to our server is not open yet. Do step A5 first.' }
    $Secret = Invoke-Server "sudo superradius router secret $Router"
    if ($Secret -notmatch '^[0-9a-f]{32}$') { Halt 'our server did not give the line. Send Claude a screenshot.' }
    Set-Clipboard "/radius add service=ppp domain=sr address=$Pc secret=$Secret src-address=$Router authentication-port=1812 accounting-port=1813 timeout=3s comment=super-radius-test place-before=0"
    Write-Host 'The line for your router is copied. Paste it in the Winbox terminal. Do not send it to anyone, because it holds a secret.' -ForegroundColor Green; exit 0
}

if (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue) { Stop-ScheduledTask -TaskName $Task; Unregister-ScheduledTask -TaskName $Task -Confirm:$false; Start-Sleep 2 }
Get-NetFirewallRule -DisplayName $Rule* -ErrorAction SilentlyContinue | Remove-NetFirewallRule
if ($Close) { Write-Host 'Closed. The router can no longer reach our server.'; exit 0 }

$Busy = Get-NetUDPEndpoint -LocalPort 1812, 1813 -ErrorAction SilentlyContinue | Select-Object -First 1
if ($Busy) { Halt "another program on this PC already uses this way: $((Get-Process -Id $Busy.OwningProcess -ErrorAction SilentlyContinue).Name)." }
$Act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSScriptRoot\relay.ps1`" -Router $Router -Server $Ip -Pc $Pc"
$Set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $Task -Action $Act -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $Set -User 'SYSTEM' -RunLevel Highest | Out-Null
Start-ScheduledTask -TaskName $Task
# Only the router may use it from outside.
New-NetFirewallRule -DisplayName $Rule -Direction Inbound -Action Allow -Protocol UDP -LocalPort 1812, 1813 -RemoteAddress $Router -Profile Any | Out-Null
New-NetFirewallRule -DisplayName "$Rule (ping)" -Direction Inbound -Action Allow -Protocol ICMPv4 -IcmpType 8 -RemoteAddress $Router -Profile Any | Out-Null
$Out = Invoke-Server "sudo superradius router ensure $Router --name mikrotik && sudo superradius router through $Router --via 192.168.78.1 && systemctl is-active freeradius"
if ($Out -notcontains 'active') { $Out; Halt 'our server did not save the router. Send Claude a screenshot.' }
$Way = 'NO'; $Secret = Invoke-Server "sudo superradius router secret $Router"
for ($i = 0; $i -lt 8 -and $Way -ne 'OK'; $i++) { Start-Sleep 3; if ((Test-Way $Pc 1812 $Secret) -and (Test-Way $Pc 1813 $Secret)) { $Way = 'OK' } }
$Ping = [bool](Invoke-Server "ping -c 2 -W 2 $Router > /dev/null && echo yes")
Write-Host "This PC's address for the router: $Pc"
Write-Host "Messages pass through this PC to our server: $Way"
Write-Host "Our server can reach the router: $(if ($Ping) { 'OK' } else { 'NO' })"
if ($Pc -ne '198.51.100.100') { Write-Host 'CHECK: that address is not the one we expected (198.51.100.100). Send Claude a screenshot.' -ForegroundColor Yellow }
if ($Way -ne 'OK') { Halt 'messages do not pass through this PC yet. Send Claude a screenshot. Do not change the router.' }
if (-not $Ping) { Halt 'our server cannot reach the router. Send Claude a screenshot. Do not change the router.' }
Write-Host "`nREADY. This PC now passes messages from your router to our server. The router itself was not changed." -ForegroundColor Green
