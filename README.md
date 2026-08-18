# StopLiga WebUI

StopLiga WebUI is a small read-only dashboard for an existing StopLiga deployment.

It shows the operational state that StopLiga writes to disk:

- block status
- destination count
- router backend type
- managed route name and site
- last sync time and result
- failure count and dry-run state

The WebUI does not modify StopLiga, does not write to the data directory, and does not need router credentials.

## How It Works

StopLiga writes runtime files into its data directory:

```text
state.json
bootstrap_guard.json
```

The WebUI mounts that same directory as read-only:

```text
/data:ro
```

If `state.json` does not include a destination counter, the WebUI calculates only the count from Hayahora's public JSON feed. It does not display the IP list.

## Docker Compose

Create a `docker-compose.yml` like this:

```yaml
services:
  stopliga-webui:
    image: ghcr.io/ghosthvj/stopliga-webui:latest
    container_name: stopliga-webui
    restart: unless-stopped
    user: "${STOPLIGA_WEBUI_UID:-10001}:${STOPLIGA_WEBUI_GID:-10001}"
    environment:
      STOPLIGA_DATA_DIR: /data
      STOPLIGA_STATUS_HAYAHORA_LOOKBACK_HOURS: "${STOPLIGA_STATUS_HAYAHORA_LOOKBACK_HOURS:-24}"
      # Optional: set this to match StopLiga's STOPLIGA_HAYAHORA_ISP filter.
      # STOPLIGA_STATUS_HAYAHORA_ISP: "${STOPLIGA_STATUS_HAYAHORA_ISP}"
    volumes:
      - ${STOPLIGA_WEBUI_DATA_DIR:-/docker/test-liga/data}:/data:ro
    ports:
      - "${STOPLIGA_WEBUI_PORT:-8081}:8080"
```

The volume must point to the host directory where StopLiga writes `state.json` and `bootstrap_guard.json`.

For example, if StopLiga has this mount:

```yaml
volumes:
  - /opt/stopliga/data:/data
```

then the WebUI must mount that same host directory as read-only:

```yaml
volumes:
  - /opt/stopliga/data:/data:ro
```

Start it:

```bash
docker compose up -d
```

Open the WebUI:

```text
http://localhost:8081
```

## Environment Variables

All supported variables:

```text
STOPLIGA_WEBUI_DATA_DIR=/path/to/stopliga/data
```

Host directory where StopLiga writes `state.json` and `bootstrap_guard.json`. This directory is mounted read-only inside the WebUI as `/data`.

```text
STOPLIGA_WEBUI_PORT=8081
```

Host port used to expose the WebUI.

```text
STOPLIGA_WEBUI_UID=10001
STOPLIGA_WEBUI_GID=10001
```

User and group used by the WebUI container. These should match the owner of StopLiga's `state.json` when that file is written with restrictive permissions.

```text
STOPLIGA_STATUS_HAYAHORA_LOOKBACK_HOURS=24
```

Lookback window used when the WebUI calculates the destination count from Hayahora's public feed.

```text
STOPLIGA_STATUS_HAYAHORA_ISP=DIGI
```

Optional ISP filter for the destination count. Set it to the same provider name used by StopLiga if you filter StopLiga with `STOPLIGA_HAYAHORA_ISP`.

```text
STOPLIGA_STATUS_FEED_URL=https://hayahora.futbol/estado/data.json
```

Public Hayahora JSON feed URL used only for the destination count fallback.

```text
STOPLIGA_STATUS_FEED_TIMEOUT=8
STOPLIGA_STATUS_FEED_RETRIES=3
STOPLIGA_STATUS_FEED_CACHE_TTL_SECONDS=300
```

Network timeout, retry count, and in-memory cache lifetime for the destination count fallback.

## Permissions

StopLiga normally writes `state.json` as UID/GID `10001:10001`.

The WebUI compose file defaults to the same user:

```yaml
user: "${STOPLIGA_WEBUI_UID:-10001}:${STOPLIGA_WEBUI_GID:-10001}"
```

Override it only if your `state.json` is owned by a different UID/GID:

```bash
STOPLIGA_WEBUI_UID=10001 STOPLIGA_WEBUI_GID=10001 docker compose up -d
```
