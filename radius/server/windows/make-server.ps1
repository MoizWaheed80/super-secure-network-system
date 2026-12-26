# Makes our always-on server on this Windows PC. Run it as administrator. Safe to run again.
# Run by Windows PowerShell 5.1 (powershell.exe). That version drops double quotes inside words given to other programs, so none are used there.
# It never talks to the MikroTik and changes nothing on the office network.
$ErrorActionPreference = 'Stop'
$Name = 'SuperRadius'; $Net = '192.168.78'; $Ip = "$Net.2"; $Home1 = "$env:ProgramData\SuperRadius"
$Key = "$env:USERPROFILE\.ssh\super-radius"; $Known = "$env:USERPROFILE\.ssh\super-radius-hosts"; $Distro = 'Ubuntu-24.04'
function Halt($Text) { Write-Host "`nSTOPPED: $Text" -ForegroundColor Yellow; exit 1 }
trap { Halt "$($_.Exception.Message) (line $($_.InvocationInfo.ScriptLineNumber)). Send Claude a screenshot." }
function Invoke-Server([string]$Command) { $ErrorActionPreference = 'Continue'; & ssh.exe -i $Key -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new -o "UserKnownHostsFile=$Known" "sr@$Ip" $Command 2>$null }

Write-Host "Our always-on server. Your real router is not used.`n"
$Me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $Me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { Halt 'open PowerShell as administrator: right-click Start, then Terminal (Admin).' }
if ((Get-CimInstance Win32_OperatingSystem).OperatingSystemSKU -in 100, 101, 98, 99) { Halt 'this is Windows Home, which has no Hyper-V. Send Claude a screenshot.' }

Write-Host '1/5 Checking Windows'
if (-not (Get-Command ssh.exe -ErrorAction SilentlyContinue) -or -not (Get-Command ssh-keygen.exe -ErrorAction SilentlyContinue)) {
    Write-Host '   Adding the OpenSSH program from Windows'
    Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0 | Out-Null
    $env:PATH += ";$env:SystemRoot\System32\OpenSSH"
}
if ((Get-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V-All).State -ne 'Enabled') {
    Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V-All -All -NoRestart -WarningAction SilentlyContinue | Out-Null
    Write-Host "`nHyper-V is now switched on. Restart this PC when it is fine. Then paste the same line again." -ForegroundColor Green; exit 0
}
if (-not (Get-Command Get-VM -ErrorAction SilentlyContinue) -or (Get-Service vmms).Status -ne 'Running') { Halt 'Hyper-V is not running yet. Restart this PC, then paste the same line again.' }

$Vm = Get-VM -Name $Name -ErrorAction SilentlyContinue
if (-not $Vm) {
    if ((Get-PSDrive $env:SystemDrive[0]).Free -lt 50GB) { Halt 'the disk needs at least 50 GB free.' }
    $env:WSL_UTF8 = '1'
    if (-not ((& wsl.exe -l -q) -match [regex]::Escape($Distro))) { Halt "Ubuntu was not found for this Windows user ($env:USERNAME). Use the same user as for the practice." }
    $Used = Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -like "$Net.*" -and $_.InterfaceAlias -ne "vEthernet ($Name)" }
    if (Get-NetNat -ErrorAction SilentlyContinue | Where-Object Name -ne $Name) { Halt 'another program already shares the network on this PC (NAT). Send Claude a screenshot.' }
    if ($Used) { Halt "the network $Net.x is already used on this PC." }

    Write-Host '2/5 Making the server disk. This is the slow part, about 5 to 20 minutes.'
    New-Item -ItemType Directory -Force "$env:USERPROFILE\.ssh", "$Home1\new" | Out-Null
    if (-not (Test-Path $Key)) { & cmd.exe /c "ssh-keygen -q -t ed25519 -N `"`" -C super-radius -f `"$Key`"" }
    if (-not (Test-Path "$Key.pub")) { Halt 'could not make the key for reaching the server.' }
    Remove-Item $Known -ErrorAction SilentlyContinue
    $Dns = @(Get-DnsClientServerAddress -AddressFamily IPv4 | ForEach-Object { $_.ServerAddresses } | Where-Object { $_ -notlike '127.*' } | Select-Object -Unique -First 2) + '8.8.8.8'
    & tar.exe -a -c -f "$Home1\server.zip" -C (Split-Path (Split-Path $PSScriptRoot)) super-radius-server
    if ($LASTEXITCODE) { Halt 'could not pack the server files.' }
    function Linux($Path) { '/mnt/' + $Path.Substring(0, 1).ToLower() + $Path.Substring(2).Replace('\', '/') }
    & wsl.exe -d $Distro -u root -- bash (Linux "$PSScriptRoot\make-disk.sh") (Linux "$Home1\new") (Linux "$Home1\server.zip") (Linux "$Key.pub") ($Dns -join ',')
    if ($LASTEXITCODE) { Halt 'the server disk could not be made. Send Claude a screenshot of the lines above.' }

    Write-Host '3/5 Making the server'
    if (-not (Get-VMSwitch -Name $Name -ErrorAction SilentlyContinue)) { New-VMSwitch -Name $Name -SwitchType Internal | Out-Null }
    for ($i = 0; $i -lt 20 -and -not (Get-NetAdapter -Name "vEthernet ($Name)" -ErrorAction SilentlyContinue); $i++) { Start-Sleep 1 }
    if (-not (Get-NetIPAddress -IPAddress "$Net.1" -ErrorAction SilentlyContinue)) { New-NetIPAddress -IPAddress "$Net.1" -PrefixLength 24 -InterfaceAlias "vEthernet ($Name)" | Out-Null }
    if (-not (Get-NetNat -Name $Name -ErrorAction SilentlyContinue)) { New-NetNat -Name $Name -InternalIPInterfaceAddressPrefix "$Net.0/24" | Out-Null }
    Move-Item -Force "$Home1\new\seed.iso" $Home1
    & fsutil.exe sparse setflag "$Home1\new\server.vhd" 0 | Out-Null; & compact.exe /u "$Home1\new\server.vhd" | Out-Null
    Remove-Item "$Home1\server.vhdx" -ErrorAction SilentlyContinue
    Convert-VHD -Path "$Home1\new\server.vhd" -DestinationPath "$Home1\server.vhdx" -VHDType Dynamic
    Resize-VHD -Path "$Home1\server.vhdx" -SizeBytes 40GB
    Remove-Item -Recurse "$Home1\new"
    # Only Windows itself, administrators and Hyper-V may open the folder, because the disk will hold customer details.
    & icacls.exe $Home1 /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-83-0:(OI)(CI)M' /Q | Out-Null
    & icacls.exe "$Home1\server.vhdx" /reset /Q | Out-Null; & icacls.exe "$Home1\seed.iso" /reset /Q | Out-Null
    try {
    New-VM -Name $Name -Generation 2 -MemoryStartupBytes 4GB -VHDPath "$Home1\server.vhdx" -Path $Home1 -SwitchName $Name | Out-Null
    Set-VMFirmware -VMName $Name -EnableSecureBoot Off   # Windows and Ubuntu may not share the same signing keys
    Add-VMDvdDrive -VMName $Name -Path "$Home1\seed.iso"
    Set-VMFirmware -VMName $Name -FirstBootDevice (Get-VMHardDiskDrive -VMName $Name)
    } catch { $Why = $_; Remove-VM -Name $Name -Force -ErrorAction SilentlyContinue; throw $Why }   # never leave a half-made server behind
}
# Starts by itself with Windows, before anyone signs in, and shuts down cleanly when Windows restarts.
if ((Get-VM -Name $Name).State -eq 'Off') { Set-VM -Name $Name -StaticMemory -ProcessorCount ([Math]::Min(4, [Environment]::ProcessorCount)) -AutomaticCheckpointsEnabled $false }
Set-VM -Name $Name -AutomaticStartAction Start -AutomaticStartDelay 0 -AutomaticStopAction ShutDown
& powercfg.exe /change standby-timeout-ac 0; & powercfg.exe /change hibernate-timeout-ac 0
if ((Get-VM -Name $Name).State -ne 'Running') { Start-VM -Name $Name }

Write-Host '4/5 Waiting while the server installs itself, up to 15 minutes'
$End = (Get-Date).AddMinutes(20); $Ready = $false
while (-not $Ready -and (Get-Date) -lt $End) { $Ready = (Invoke-Server 'sudo test -f /etc/superradius/ready && echo ready') -eq 'ready'; if (-not $Ready) { Write-Host -NoNewline '.'; Start-Sleep 10 } }
if (-not $Ready) { Write-Host ''; Invoke-Server 'sudo tail -n 15 /var/log/first-start.log'; Write-Host "State: $((Get-VM -Name $Name).State), ping: $(Test-Connection $Ip -Count 1 -Quiet)"; Halt 'the server is not ready. Send Claude a screenshot, then paste the same line again.' }

if ($Vm) {   # it was made earlier: bring it up to this version, customers stay
    Write-Host "`n   Updating our server"
    & tar.exe -a -c -f "$Home1\server.zip" -C (Split-Path (Split-Path $PSScriptRoot)) super-radius-server
    & scp.exe -q -i $Key -o "UserKnownHostsFile=$Known" "$Home1\server.zip" "sr@${Ip}:server.zip"
    $Out = Invoke-Server 'sudo superradius backup && sudo rm -rf /opt/super-radius-server && sudo python3 -m zipfile -e server.zip /opt && sudo bash /opt/super-radius-server/install.sh 192.168.78.1 && echo UPDATED'
    if ($Out -notcontains 'UPDATED') { $Out | Select-Object -Last 8; Halt 'the update did not finish. Send Claude a screenshot.' }
}

Write-Host "`n5/5 Your sign-in for the app"
if ((Invoke-Server 'sudo superradius panel-user list') -match '\badmin\b') { Write-Host 'You already have the sign-in "admin".' } else {
    Write-Host 'Make a password for the username admin. It does not show while you type.'
    do { & ssh.exe -t -q -i $Key -o "UserKnownHostsFile=$Known" "sr@$Ip" 'sudo superradius panel-user add admin' } while ($LASTEXITCODE)
}
Write-Host "`nThe way from this PC to your router (this only looks):"
& tracert.exe -d -h 6 -w 800 192.0.2.1 | Where-Object { $_ -match '^\s+\d+\s' }
Write-Host "`nREADY. Our server runs by itself now, also after a restart.`nOpen this on this PC: https://$Ip   Username: admin" -ForegroundColor Green
