# Lab 3: Haystack File System

Distributed implementation of Facebook's Haystack photo object store across two networked machines (**Computer A** and **Computer B**).

## Project Structure

```text
haystack-lab/
├── computer_a/                  # Front-End Proxy + Directory Store + Metadata Cache
│   ├── app.py                   # Directory & Request-Handling Web App (Flask)
│   ├── templates/               # Web UI (Upload, Directory listing, Cache HIT/MISS view)
│   ├── nginx/                   # NGINX reverse-proxy configurations
│   ├── Dockerfile
│   ├── docker-compose.yml       # Runs NGINX (:8080), Directory App (:5000), MongoDB, Redis
│   ├── run_computer_a.ps1       # Native Windows launcher (without Docker)
│   └── requirements.txt
├── computer_b/                  # Haystack Photo Store + Photo Cache
│   ├── haystack_store.py        # Append-only binary Haystack volume & in-memory needle index
│   ├── storage_service.py       # Photo Storage HTTP service (Flask) + Redis Photo Cache
│   ├── Dockerfile
│   ├── docker-compose.yml       # Runs Photo Storage (:5001) and Photo Redis
│   ├── run_computer_b.ps1       # Native Windows launcher (without Docker)
│   └── requirements.txt
└── REPORT.md                    # Lab report (Design, Trade-offs, Challenges)
```

## Quick Start (2 Networked Laptops with Docker)

1. Connect **Computer A** and **Computer B** to the same Wi-Fi network or mobile hotspot.
2. On **Computer B**, find its LAN IP address (`ipconfig`) and start the Photo Store & Photo Cache:
   ```powershell
   cd computer_b
   docker compose up --build
   ```
3. On **Computer A**, set `COMPUTER_B_IP` to Computer B's IP address and start NGINX, Directory App, MongoDB, and Redis:
   ```powershell
   cd computer_a
   $env:COMPUTER_B_IP="192.168.1.25"   # <-- replace with Computer B's actual IP
   docker compose up --build
   ```
4. Open `http://localhost:8080` (or `http://<COMPUTER_A_IP>:8080` from another device on the network).
