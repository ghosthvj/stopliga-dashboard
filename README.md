# StopLiga WebUI

StopLiga WebUI is a small read-only dashboard for an existing [StopLiga](https://github.com/ghosthvj/stopliga) deployment.

It shows the operational state that StopLiga writes to disk:

- block status
- destination count
- router backend type
- managed route name and site
- last sync time and result
- failure count and dry-run state

The WebUI does not modify StopLiga, does not write to the data directory, and does not need router credentials. See the [StopLiga repository](https://github.com/ghosthvj/stopliga) for what StopLiga itself does and how to deploy it — this repo only reads the state it produces.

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

`bootstrap_guard.json` is optional — some StopLiga deployments never write it. Its absence is not treated as an error; only a genuinely corrupt or unreadable guard file is.

If `state.json` does not include a destination counter, the WebUI calculates only the count from Hayahora's public JSON feed. It does not display the IP list.

## Endpoints

| Endpoint | Purpose | Notes |
|---|---|---|
| `GET /api/status` | JSON status consumed by the dashboard UI | Only whitelisted, derived fields — never the raw contents of `state.json`/`bootstrap_guard.json` |
| `GET /healthz` | Container health probe | Returns `503` when `state.json` is missing or invalid; used by the Docker `HEALTHCHECK` |
| `GET /` | Static dashboard UI | Served from `app/static/` |

The dashboard reports the block status separately from the last sync result. `/api/status` preserves StopLiga's `derived.status` and `derived.last_error`; `derived.sync_reason` is `feed_stale` when StopLiga reports that it preserved the remote state because the feed exceeded its freshness limit, and `null` otherwise. The dashboard shows **WAITING FOR FEED** as a warning, with the original message and consecutive unsuccessful attempts in the technical details. Other errors remain visible.

No endpoint requires authentication and none accepts write requests — the WebUI is read-only by design, so it is meant to run on a trusted network alongside StopLiga, not exposed directly to the internet.

## Publish a Docker image

On GitHub, open **Actions → Publish Docker image → Run workflow** and enter a Docker tag, such as `v1.2.3`. The workflow builds the selected ref and publishes `ghcr.io/ghosthvj/stopliga-webui:v1.2.3`. Check **Also publish this image as latest** to update `latest` to the same image; leave it unchecked to keep the existing `latest`. Use the checkbox rather than entering `latest` as the tag.

Publish runs share one queue across branches and tags, from build through push. GitHub runs them one at a time in queue-entry order (not necessarily click order), so a slower build cannot overtake another publish run.

If the GHCR package already exists, grant this repository write access under the package's **Manage Actions access** settings. The workflow authenticates with GitHub's built-in `GITHUB_TOKEN`.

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

## Security

The container runs hardened by default in both compose profiles (`docker-compose.yml` and `compose.yaml`):

| Control | Effect |
|---|---|
| `read_only: true` | Root filesystem is immutable at runtime |
| `cap_drop: ALL` | No Linux capabilities beyond what an unprivileged process needs |
| `no-new-privileges` | Blocks privilege escalation via setuid binaries |
| Non-root user (`10001:10001`) | Matches StopLiga's default file owner, never runs as root |
| `/data` mounted `:ro` | The WebUI cannot modify StopLiga's state |

Data exposed by `/api/status` is minimized on purpose: only the fields the dashboard actually renders are returned, never a raw dump of `state.json`/`bootstrap_guard.json`. Do not add fields to that response without checking whether they belong on a network-facing, unauthenticated endpoint.

## Building From Source

Consumers should use the published image via `docker-compose.yml` as shown above. To build the image locally instead (for development or to audit the code before running it), use `compose.yaml`:

```bash
docker compose -f compose.yaml up -d --build
```

It builds from this repository's `Dockerfile` and uses the `STOPLIGA_STATUS_*` environment variable prefix instead of `STOPLIGA_WEBUI_*`.
