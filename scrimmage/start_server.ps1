# Starts the practice (scrimmage) game server, reachable ONLY on the Wi-Fi network.
# Usage:  powershell -ExecutionPolicy Bypass -File start_server.ps1 [-BindIp 172.x.x.x] [-Port 8090]
param(
    [string]$BindIp = "",
    [int]$Port = 8090
)
$ErrorActionPreference = "Stop"

if (-not $BindIp) {
    $BindIp = (Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias "Wi-Fi" -ErrorAction SilentlyContinue |
               Select-Object -First 1).IPAddress
}
if (-not $BindIp) { throw "Could not find a Wi-Fi IPv4 address. Pass -BindIp explicitly." }

# Random organizer secret, created once and kept next to this script (never share it).
$secretFile = Join-Path $PSScriptRoot "admin_secret.txt"
if (-not (Test-Path $secretFile)) {
    $bytes = New-Object byte[] 18
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    (($bytes | ForEach-Object { $_.ToString("x2") }) -join "") | Out-File -Encoding ascii $secretFile
}
$env:ADMIN_SECRET = (Get-Content $secretFile -Raw).Trim()

$jar = Join-Path $PSScriptRoot "..\SpiceRush\game-server\target\retail-sim-0.0.1-SNAPSHOT.jar"
$java = "C:\Program Files\Java\jdk-25\bin\java.exe"
$serverFile = Join-Path $PSScriptRoot "server_url.txt"
"http://${BindIp}:${Port}" | Out-File -Encoding ascii $serverFile

Write-Host "Practice server: http://${BindIp}:${Port}   (spectator: http://${BindIp}:${Port}/player/index.html)"
Write-Host "Bound to the Wi-Fi address only; metrics on 127.0.0.1:$($Port + 1)."
& $java -jar $jar --spring.profiles.active=local `
    "--server.address=$BindIp" "--server.port=$Port" `
    "--management.server.address=127.0.0.1" "--management.server.port=$($Port + 1)"
