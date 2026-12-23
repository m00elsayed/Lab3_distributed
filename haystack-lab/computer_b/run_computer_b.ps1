param(
    [int]$RedisPort = 6379,
    [int]$StoragePort = 5001
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    python -m venv .venv
}
.\.venv\Scripts\pip.exe install -q -r requirements.txt

$env:PHOTO_REDIS_HOST = "127.0.0.1"
$env:PHOTO_REDIS_PORT = "$RedisPort"
$env:STORAGE_PORT = "$StoragePort"

Write-Host "=== Starting Computer B (Photo Storage Service + Photo Cache) ===" -ForegroundColor Cyan
Write-Host "Make sure Redis is running on 127.0.0.1:$RedisPort and Firewall allows TCP port $StoragePort"
.\.venv\Scripts\python.exe storage_service.py
