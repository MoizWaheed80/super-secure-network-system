# Brings the customer list from Downloads or the Desktop into our server on this PC. It asks before it saves. The list never leaves this PC.
$ErrorActionPreference = 'Stop'
$Key = "$env:USERPROFILE\.ssh\super-radius"; $Known = "$env:USERPROFILE\.ssh\super-radius-hosts"; $To = 'sr@192.168.78.2'
$Opt = '-q', '-i', $Key, '-o', "UserKnownHostsFile=$Known", '-o', 'ConnectTimeout=10'
$File = Get-ChildItem "$env:USERPROFILE\Downloads\*", "$env:USERPROFILE\Desktop\*" -Include *.xlsx, *.csv -Exclude '~$*' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
if (-not $File) { Write-Host 'STOPPED: there is no Excel or CSV file in Downloads or on the Desktop. In Daddy SAS, open Users List and export it.' -ForegroundColor Yellow; exit 1 }
Write-Host "Reading $($File.Name), saved $($File.LastWriteTime)`n"
& scp.exe @Opt $File.FullName "${To}:users.list"
if ($LASTEXITCODE) { Write-Host 'STOPPED: our server does not answer. Send Claude a screenshot.' -ForegroundColor Yellow; exit 1 }
& ssh.exe -t @Opt $To 'chmod 600 users.list; sudo superradius import users.list --no-passwords --create --ask; rm -f users.list'
Write-Host "`nIf it saved, delete $($File.Name) from this PC, because it holds customer details."
