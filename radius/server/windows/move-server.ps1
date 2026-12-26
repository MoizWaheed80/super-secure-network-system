# Moves our server to another address range inside this PC. Users, plans and the sign-in stay. Safe to run again.
# It changes nothing on the router and nothing on the office network.
param([string]$To = '10.213.77')
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"
trap { Halt "$($_.Exception.Message) (line $($_.InvocationInfo.ScriptLineNumber)). Send Claude a screenshot. Pasting the same line again is safe." }
$Me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $Me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { Halt 'open Terminal (Admin): right-click Start, then Terminal (Admin).' }
$Card = "vEthernet ($Name)"; $Old = $Net
if (-not (Get-Command Get-VM -ErrorAction SilentlyContinue) -or -not (Get-VM -Name $Name -ErrorAction SilentlyContinue)) { Halt 'our server is not on this PC. Use Terminal (Admin).' }
if ((Get-VM -Name $Name).State -ne 'Running') { Start-VM -Name $Name }
function Test-Server([string]$At, [int]$Tries = 1) { for ($i = 0; $i -lt $Tries; $i++) { if ((Invoke-Server 'echo hello' $At) -eq 'hello') { return $true }; Start-Sleep 3 }; $false }
function Set-Nat([string]$Range) {
    if ((Get-NetNat -Name $Name -ErrorAction SilentlyContinue).InternalIPInterfaceAddressPrefix -eq "$Range.0/24") { return }
    Get-NetNat -Name $Name -ErrorAction SilentlyContinue | Remove-NetNat -Confirm:$false
    New-NetNat -Name $Name -InternalIPInterfaceAddressPrefix "$Range.0/24" | Out-Null
}

if ($Old -ne $To) {
    Write-Host "Moving our server from $Old.x to $To.x. Your real router is not used.`n"
    Write-Host '1/5 Checking that the new range is free'
    $Problem = Get-RangeProblem $To
    if ($Problem) { Halt "$Problem Nothing was changed. Send Claude a screenshot." }

    # Another network on this PC may use the old range too, so point at our server exactly.
    New-NetRoute -DestinationPrefix "$Old.2/32" -InterfaceAlias $Card -NextHop '0.0.0.0' -PolicyStore ActiveStore -ErrorAction SilentlyContinue | Out-Null
    Write-Host '2/5 Saving a backup inside our server'
    $At = if (Test-Server "$Old.2" 20) { "$Old.2" } elseif (Test-Server "$To.2") { "$To.2" } else { Halt 'our server does not answer. Nothing was changed. Send Claude a screenshot.' }
    $Before = @(Invoke-Server 'sudo superradius backup > /dev/null && sudo superradius status' $At | Select-String '^(Customers|Active)' | ForEach-Object { "$_" -replace '\s+', ' ' })
    if ($Before.Count -ne 2) { Halt 'the backup did not work. Nothing was changed. Send Claude a screenshot.' }

    Write-Host '3/5 Giving our server the new address next to the old one'
    if (-not (Get-NetIPAddress -IPAddress "$To.1" -ErrorAction SilentlyContinue)) { New-NetIPAddress -IPAddress "$To.1" -PrefixLength 24 -InterfaceAlias $Card | Out-Null }
    & scp.exe -q -i $Key -o "UserKnownHostsFile=$Known" "$PSScriptRoot\readdress.sh" "sr@${At}:readdress.sh"
    if ($LASTEXITCODE) { Halt 'could not reach our server. Send Claude a screenshot.' }
    if ($At -eq "$Old.2") { Invoke-Server "sudo bash readdress.sh add $Old $To" $At | Out-Null }
    if (-not (Test-Server "$To.2" 10)) { Halt 'our server does not answer at the new address. It still works at the old one. Send Claude a screenshot.' }

    Write-Host '4/5 Changing over'
    try {
        Set-Nat $To
        Invoke-Server "sudo bash readdress.sh finish $Old $To" "$To.2" | Out-Null
        if (-not (Test-Server "$To.2" 10)) { throw 'no answer after the change' }
        Invoke-Server "sudo bash readdress.sh keep $Old $To" "$To.2" | Out-Null
        if ($LASTEXITCODE) { throw 'the new address was not kept' }
    } catch { $Why = $_; Set-Nat $Old; throw "The change did not work, so our server goes back to the old address in 2 minutes. $($Why.Exception.Message)" }
    $Out = Invoke-Server "sudo superradius router ensure $Router --name mikrotik > /dev/null && sudo superradius router through $Router --via $To.1 && sudo superradius router remove $Old.1" "$To.2"
    if ($Out -notcontains 'Removed.') { Halt 'our server did not save the new way to the router. Send Claude a screenshot. Pasting the same line again is safe.' }
    Set-Content -Path $NetFile -Value $To -Encoding ASCII
    $Net = $To; $Ip = "$To.2"
    $After = @(Invoke-Server 'sudo superradius status' | Select-String '^(Customers|Active)' | ForEach-Object { "$_" -replace '\s+', ' ' })
    if ("$Before" -ne "$After") { Halt "the number of users is not the same as before. Before: $Before. After: $After. Send Claude a screenshot." }
    Write-Host "   Users kept: $($After -join ', ')"
} else { Write-Host "Our server is already at $To.x. Checking the rest." }

if ($Old -ne $To) { Remove-NetRoute -DestinationPrefix "$Old.2/32" -Confirm:$false -ErrorAction SilentlyContinue }
Get-NetIPAddress -InterfaceAlias $Card -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike "$To.*" } | Remove-NetIPAddress -Confirm:$false
Write-Host "`n5/5 Opening the way for the router again"
Write-Host "Open our app here from now on: https://$Ip   (your users, plans and password are the same)`n" -ForegroundColor Green
& "$PSScriptRoot\connect-router.ps1"
