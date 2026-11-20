# Read-only health check. The RDP connector is owned by Windows Task Scheduler,
# not by the multi-run-apps process supervisor.
param([switch]$OpenAccess)
$ErrorActionPreference = 'Continue'
$failed = $false

function Check([string]$name, [bool]$ok) {
    if (-not $ok) { $script:failed = $true }
    Write-Output ("{0}: {1}" -f $name, $(if ($ok) { "OK" } else { "FAIL" }))
}

$task = Get-ScheduledTask -TaskName 'Cloudflare-G6-Browser-RDP' -ErrorAction SilentlyContinue
$rdp = Get-Service -Name 'TermService' -ErrorAction SilentlyContinue
$reg = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server' -ErrorAction SilentlyContinue
$tcp = Get-NetTCPConnection -LocalPort 3389 -State Listen -ErrorAction SilentlyContinue
$nla = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp' -ErrorAction SilentlyContinue
$tokenFile = Join-Path $env:LOCALAPPDATA 'Cloudflare-G6-RDP\tunnel.token'

Check 'G6 RDP scheduled connector is running' ($null -ne $task -and "$($task.State)" -eq 'Running')
Check 'G6 RDP connector has a logon trigger' ($null -ne $task -and @($task.Triggers | Where-Object { $_.CimClass.CimClassName -eq 'MSFT_TaskLogonTrigger' }).Count -gt 0)
Check 'G6 RDP tunnel token is stored locally' (Test-Path -LiteralPath $tokenFile)
Check 'Windows RDP service' ($null -ne $rdp -and "$($rdp.Status)" -eq 'Running')
Check 'Windows RDP enabled' ($null -ne $reg -and $reg.fDenyTSConnections -eq 0)
Check 'RDP port 3389 listening' ($null -ne $tcp)
Check 'RDP NLA enabled' ($null -ne $nla -and $nla.UserAuthentication -eq 1)
Check 'RDP TLS enabled' ($null -ne $nla -and $nla.SecurityLayer -ge 1)

$browserUrl = 'https://rdp.hcu-lab.me/rdp/6befdb11-9342-4bda-8c0c-bf0dd5f0ac22/127.0.0.1/3389'
try {
    $redirect = (& curl.exe --silent --output NUL --write-out '%{redirect_url}' --max-time 10 --head $browserUrl).Trim()
    $curlOk = $LASTEXITCODE -eq 0
    $match = [regex]::Match($redirect, '(?:[?&])redirect_url=([^&]+)')
    $targetPath = [uri]::UnescapeDataString($match.Groups[1].Value)
    Check 'Cloudflare Access preserves RDP target URL' ($curlOk -and $match.Success -and $targetPath -eq ([uri]$browserUrl).AbsolutePath)
} catch {
    Check 'Cloudflare Access preserves RDP target URL' $false
}

if ($env:CLOUDFLARE_API_TOKEN) {
    try {
        $uri = 'https://api.cloudflare.com/client/v4/accounts/41bc083e9dc3570615f61150095d6d7f/cfd_tunnel/8c424589-c47c-4e64-80ac-481453a84bbe'
        $info = Invoke-RestMethod -Uri $uri -Headers @{ Authorization = 'Bearer ' + $env:CLOUDFLARE_API_TOKEN } -TimeoutSec 10
        Check 'Cloudflare G6 tunnel healthy' ($info.success -and $info.result.status -eq 'healthy')
    } catch {
        Check 'Cloudflare G6 tunnel healthy' $false
    }
} else {
    Write-Output 'Cloudflare tunnel API check: skipped (API token unavailable)'
}

Write-Output "Browser URL (target included): $browserUrl"
Write-Output 'Note: Opening https://rdp.hcu-lab.me alone does not select an RDP target.'
Write-Output 'Note: Authentication to Windows still requires an interactive RDP login test.'
if ($OpenAccess) { Start-Process $browserUrl }
if ($failed) { exit 1 }
