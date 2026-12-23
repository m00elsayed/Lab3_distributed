param(
    [Parameter(Mandatory=$true)]
    [string]$ComputerBIp,
    [int]$RedisPort = 6379,
    [string]$MongoUri = "mongodb://127.0.0.1:27017/",
    [string]$NginxExePath = "nginx"
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    python -m venv .venv
}
.\.venv\Scripts\pip.exe install -q -r requirements.txt

# Generate nginx.conf pointing to Computer B's IP address
$template = Get-Content ".\nginx\nginx.conf.template" -Raw
$rendered = $template.Replace("__COMPUTER_B_HOST__", $ComputerBIp).Replace("__DIRECTORY_APP_HOST__", "127.0.0.1")
$runtimeNginxDir = Join-Path $PSScriptRoot "nginx_runtime"
New-Item -ItemType Directory -Force -Path "$runtimeNginxDir\logs", "$runtimeNginxDir\temp\client_body_temp", "$runtimeNginxDir\temp\proxy_temp", "$runtimeNginxDir\temp\fastcgi_temp", "$runtimeNginxDir\temp\uwsgi_temp", "$runtimeNginxDir\temp\scgi_temp" | Out-Null
Set-Content -Path "$runtimeNginxDir\nginx.conf" -Value $rendered -Encoding ASCII

Write-Host "Starting NGINX Front-End Reverse Proxy on port 8080 -> Computer B ($ComputerBIp:5001)..." -ForegroundColor Cyan
Start-Process -FilePath $NginxExePath -ArgumentList "-p `"$runtimeNginxDir`" -c nginx.conf" -WindowStyle Hidden

$env:MONGO_URI = $MongoUri
$env:DIR_REDIS_HOST = "127.0.0.1"
$env:DIR_REDIS_PORT = "$RedisPort"
$env:STORAGE_SERVICE_URL = "http://${ComputerBIp}:5001"
$env:DIRECTORY_PORT = "5000"

Write-Host "=== Starting Computer A (Directory App on port 5000, fronted by NGINX on port 8080) ===" -ForegroundColor Green
.\.venv\Scripts\python.exe app.py
