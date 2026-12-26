# Shared by the scripts here: where our server lives inside this PC. The range is kept in network.txt, written when it changes.
$Name = 'SuperRadius'; $Router = '192.0.2.1'; $Pc = '198.51.100.100'; $PcGate = '198.51.100.1'; $Task = 'Super Radius relay'
$Home1 = "$env:ProgramData\SuperRadius"; $NetFile = "$Home1\network.txt"
$Key = "$env:USERPROFILE\.ssh\super-radius"; $Known = "$env:USERPROFILE\.ssh\super-radius-hosts"
$Net = '192.168.78'   # the first installs used this range
if (Test-Path $NetFile) { $Net = (Get-Content $NetFile -TotalCount 1).Trim() }
$Ip = "$Net.2"
function Halt($Text) { Write-Host "`nSTOPPED: $Text" -ForegroundColor Yellow; exit 1 }
function Invoke-Server([string]$Command, [string]$At = $Ip) { $ErrorActionPreference = 'Continue'; & ssh.exe -i $Key -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new -o "UserKnownHostsFile=$Known" "sr@$At" $Command 2>$null }
# Why the range cannot be used on this PC, or nothing when it is free.
function Get-RangeProblem([string]$Range) {
    if ($Range -notmatch '^(\d{1,3})\.(\d{1,3})\.(\d{1,3})$' -or @($Matches[1], $Matches[2], $Matches[3] | Where-Object { [int]$_ -gt 255 })) { return "$Range is not a range. Example: 10.213.77" }
    if ($Range -notmatch '^(10\.|172\.(1[6-9]|2\d|3[01])\.|192\.168\.)') { return "$Range.x is not a private range." }
    $Number = { param($a) $n = [uint64]0; foreach ($x in $a.Split('.')) { $n = $n * 256 + [int]$x }; $n }
    $From = & $Number "$Range.0"; $To = $From + 255
    foreach ($r in Get-NetRoute -AddressFamily IPv4) {
        $a, $bits = $r.DestinationPrefix.Split('/'); if ([int]$bits -eq 0 -or $r.InterfaceAlias -eq "vEthernet ($Name)") { continue }
        $start = & $Number $a; $end = $start + [math]::Pow(2, 32 - [int]$bits) - 1
        if ($start -le $To -and $end -ge $From) { return "$Range.x is already used on this PC ($($r.DestinationPrefix) on $($r.InterfaceAlias))." }
    }
    if (-not (Get-NetIPAddress -IPAddress "$Range.1" -ErrorAction SilentlyContinue)) {
        foreach ($h in 1, 2) { if (Test-Connection "$Range.$h" -Count 2 -Quiet) { return "a device on your network already answers at $Range.$h." } }
    }
}
