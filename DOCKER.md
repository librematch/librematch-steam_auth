# Docker Setup Guide

This project has been dockerized for easy deployment and portability.

## Quick Start

1. **Build and run the container:**
   ```bash
   docker compose up -d
   ```

2. **View logs:**
   ```bash
   docker compose logs -f
   ```

3. **Stop the container:**
   ```bash
   docker compose down
   ```

## Configuration

- Environment variables are configured in `.env` file
- API keys should be placed in `poc_steam_proxy/api_keys.json`
- The service runs on port 5000 (mapped to host port 5000)

## Files

- `Dockerfile` - Container build instructions
- `docker-compose.yml` - Service configuration
- `.env` - Environment variables (contains Steam credentials)

## Transfer to Another Server

To save the Docker image for transfer:
```bash
docker save librematch-steam_auth-steam-auth:latest -o librematch-steam-auth.tar
```

On the new server:
```bash
docker load -i librematch-steam-auth.tar
docker compose up -d
```