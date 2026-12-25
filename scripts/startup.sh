#!/usr/bin/env bash
set -eEuo pipefail # fail if any errors are encountered

# This script is used to start the MiraMedia service.
# Optional first argument: `api` (default) or `scheduler`.

ROLE="${1:-api}"
if [ "$#" -gt 0 ]; then
    shift
fi

case "$ROLE" in
    api|scheduler) ;;
    *)
        echo "ERROR: Unknown startup mode: $ROLE" >&2
        echo "Supported modes: api (default), scheduler" >&2
        exit 1
        ;;
esac

# Initialize config if it doesn't exist
CONFIG_DIR=${MIRAMEDIA_CONFIG_DIR:-${CONFIG_DIR:-/app/config}}
export MIRAMEDIA_CONFIG_DIR="$CONFIG_DIR"
CONFIG_FILE="$CONFIG_DIR/config.toml"
EXAMPLE_CONFIG="/app/config.example.toml"

echo "Checking configuration setup..."

# Create config directory if it doesn't exist
if [ ! -d "$CONFIG_DIR" ]; then
    echo "Creating config directory: $CONFIG_DIR"
    mkdir -p "$CONFIG_DIR"
fi

generate_secret() {
    openssl rand -hex 32 2>/dev/null || head -c 32 /dev/urandom | od -A n -t x1 | tr -d ' \n'
}

# Copy example config if config.toml doesn't exist
if [ ! -f "$CONFIG_FILE" ]; then
    echo "Config file not found. Copying example config to: $CONFIG_FILE"
    if [ -f "$EXAMPLE_CONFIG" ]; then
        cp "$EXAMPLE_CONFIG" "$CONFIG_FILE"
        sed -i "s/CHANGE_ME_GENERATE_RANDOM_STRING/$(generate_secret)/" "$CONFIG_FILE"
        echo "Generated a random auth token_secret."
        echo "Example config copied successfully!"
        echo "Please edit $CONFIG_FILE to configure MiraMedia for your environment."
    else
        echo "ERROR: Example config file not found at $EXAMPLE_CONFIG"
        exit 1
    fi
else
    echo "Config file found at: $CONFIG_FILE"
    # A config carried over from before token_secret was validated (or one the
    # user copied by hand from the example) still holds the placeholder, which
    # is now a fatal config error. Replace it in place rather than crash-loop.
    if grep -q "CHANGE_ME_GENERATE_RANDOM_STRING" "$CONFIG_FILE"; then
        sed -i "s/CHANGE_ME_GENERATE_RANDOM_STRING/$(generate_secret)/" "$CONFIG_FILE"
        echo "auth.token_secret was still the placeholder — generated a random one."
    fi
fi

# check if running as root, if yes, fix permissions
if [ "$(id -u)" = '0' ]; then
    echo "Running as root. Ensuring file permissions for miramedia user..."
    chown -R miramedia:miramedia "$CONFIG_DIR"

    if [ -d "/data" ]; then
        if [ "$(stat -c '%U' /data)" != "miramedia" ]; then
            echo "Fixing ownership of /data (this may take a while for large media libraries)..."
            chown -R miramedia:miramedia /data
        else
            echo "/data ownership is already correct."
        fi
    fi

    # Legacy: if /var/run/docker.sock is still mounted, align the app user's
    # supplementary groups with the socket GID so a manual docker CLI inside
    # the container can connect. In-app apply is disabled; updates belong on
    # the host (`docker compose pull && docker compose up -d`).
    DOCKER_SOCK=${MIRAMEDIA_UPDATES__DOCKER_SOCKET_PATH:-/var/run/docker.sock}
    if [ -S "$DOCKER_SOCK" ]; then
        SOCK_GID="$(stat -c '%g' "$DOCKER_SOCK")"
        if [ "$SOCK_GID" != "0" ]; then
            SOCK_GROUP="$(getent group "$SOCK_GID" | cut -d: -f1)"
            if [ -z "$SOCK_GROUP" ]; then
                SOCK_GROUP="dockersock"
                groupadd -g "$SOCK_GID" "$SOCK_GROUP"
            fi
            if ! id -nG miramedia | tr ' ' '\n' | grep -qx "$SOCK_GROUP"; then
                echo "Adding miramedia to group '$SOCK_GROUP' (gid $SOCK_GID) for Docker socket access..."
                usermod -aG "$SOCK_GROUP" miramedia
            fi
        fi
    fi
else
    echo "Running as non-root user ($(id -u)). Skipping permission fixes."
    echo "Note: Ensure your host volumes are manually set to the correct permissions."
fi

_start_browser_prerequisites() {
    xvfb_cmd=(Xvfb :99 -screen 0 1920x1080x24 -nolisten tcp -ac)
    dbus_cmd=(dbus-launch --sh-syntax)
    if [ "$(id -u)" = '0' ]; then
        xvfb_cmd=(gosu miramedia "${xvfb_cmd[@]}")
        dbus_cmd=(gosu miramedia "${dbus_cmd[@]}")
    fi

    # Start a virtual display for the Cloudflare bypass (headful browser in container)
    if [ -z "${DISPLAY:-}" ] && command -v Xvfb > /dev/null 2>&1; then
        # A crashed Xvfb leaves a stale lock (/tmp/.X99-lock + the X11 socket) behind.
        # /tmp survives a `docker restart` (restart != recreate), so without this the
        # new Xvfb sees :99 "in use", exits instantly, and the headful browser can
        # never open its DevTools port — the bypass then just loops "version probe
        # failed; Connection refused" until every solve times out. Clear it first so
        # the display always comes back cleanly on restart.
        # XVFB_SOCKET_DIR and XVFB_READY_TIMEOUT_S exist for tests (temp socket
        # dir, short wait); production uses the defaults.
        xvfb_socket="${XVFB_SOCKET_DIR:-/tmp/.X11-unix}/X99"
        rm -f /tmp/.X99-lock "$xvfb_socket" 2>/dev/null || true
        echo "Starting Xvfb virtual display..."
        "${xvfb_cmd[@]}" &
        xvfb_pid=$!
        xvfb_ready=0
        xvfb_deadline=$((SECONDS + ${XVFB_READY_TIMEOUT_S:-10}))
        while [ "$SECONDS" -lt "$xvfb_deadline" ]; do
            if [ -e "$xvfb_socket" ]; then
                xvfb_ready=1
                break
            fi
            if ! kill -0 "$xvfb_pid" 2>/dev/null; then
                break
            fi
            sleep 0.1
        done
        if [ "$xvfb_ready" -eq 1 ]; then
            export DISPLAY=:99
        elif kill -0 "$xvfb_pid" 2>/dev/null; then
            # Still starting (slow host): use it once it is up rather than never.
            echo "WARNING: Xvfb is not ready yet; continuing with DISPLAY=:99" >&2
            export DISPLAY=:99
        else
            echo "WARNING: Xvfb did not become ready; browser-based Cloudflare bypass is unavailable" >&2
        fi
    fi

    # Start a per-container dbus session bus. Chromium probes dbus on launch and
    # loops on retries for ~25s before giving up when no bus is reachable, which
    # causes the cloudflare bypass to time out waiting for the DevTools port.
    if [ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ] && command -v dbus-launch > /dev/null 2>&1; then
        echo "Starting dbus session bus..."
        eval "$("${dbus_cmd[@]}")"
        export DBUS_SESSION_BUS_ADDRESS DBUS_SESSION_BUS_PID
    fi
}

if [ "$ROLE" = "scheduler" ]; then
    echo "Scheduler mode: skipping DB migrations."
    echo "The API service runs migrations. Start this container only after the"
    echo "API healthcheck passes (startup order — not proof every subsystem is healthy)."
    echo ""
    echo "Supported upgrade order:"
    echo "  1. Stop and drain the old scheduler."
    echo "  2. Upgrade/recreate the API and wait for migrations + healthcheck."
    echo "  3. Start the scheduler at the same application version."
    echo ""
    _start_browser_prerequisites
    SCHEDULER_CMD=(/app/.venv/bin/python -m miramedia.scheduler_entrypoint)
    if [ "$(id -u)" = '0' ]; then
        exec gosu miramedia "${SCHEDULER_CMD[@]}"
    else
        exec "${SCHEDULER_CMD[@]}"
    fi
fi

echo "Running DB migrations..."
if [ "$(id -u)" = '0' ]; then
   migrate_cmd=(gosu miramedia uv run alembic upgrade head)
else
   migrate_cmd=(uv run alembic upgrade head)
fi
# `if ! cmd` so set -e doesn't abort before the banner. A bare alembic failure
# (e.g. a stored alembic_version that no on-disk revision matches) otherwise
# exits with just a Python traceback, and with restart:always the container
# silently crash-loops. Surface a clear reason in `docker logs`.
if ! "${migrate_cmd[@]}"; then
    echo "============================================================" >&2
    echo "FATAL: 'alembic upgrade head' failed — backend NOT started." >&2
    echo "Check the traceback above (stored alembic_version may not match" >&2
    echo "any on-disk revision). The container will restart and retry." >&2
    echo "============================================================" >&2
    exit 1
fi

echo "Starting MiraMedia backend service..."
echo ""
echo "   LOGIN INFORMATION:"
echo "   If this is a fresh installation, open MiraMedia in a browser now and"
echo "   create the administrator account. There is no default login."
echo "   An administrator can promote other accounts in System -> Users."
echo ""

_start_browser_prerequisites

DEVELOPMENT_MODE=${MIRAMEDIA_MISC__DEVELOPMENT:-FALSE}
PORT=${PORT:-8000}
WORKERS="${MIRAMEDIA_WEB_WORKERS:-1}"

# Workers > 1: run the scheduler (task runtime) in a separate container
# with MIRAMEDIA_SCHEDULER_DISABLED=false, and launch these API workers
# with MIRAMEDIA_SCHEDULER_DISABLED=true, so the API workers only queue
# tasks. See .env.example + the commented miramedia-scheduler block in
# docker-compose.yaml.
echo "Starting with $WORKERS uvicorn worker(s)."
if [ "$WORKERS" -gt 1 ] && [ "${MIRAMEDIA_SCHEDULER_DISABLED:-false}" != "true" ]; then
    echo "WARNING: MIRAMEDIA_WEB_WORKERS=$WORKERS but MIRAMEDIA_SCHEDULER_DISABLED is not 'true'."
    echo "         Scheduled tasks will fire $WORKERS times. Set MIRAMEDIA_SCHEDULER_DISABLED=true"
    echo "         on the API workers and run a dedicated scheduler container."
fi

if [ "$DEVELOPMENT_MODE" == "TRUE" ]; then
    echo "Development mode is enabled, enabling auto-reload..."
    # --reload is incompatible with --workers; reload always implies 1 worker.
    DEV_OPTIONS="--reload"
    WORKER_OPTIONS=""
else
    DEV_OPTIONS=""
    WORKER_OPTIONS="--workers $WORKERS"
fi

# exec the server so it replaces this shell and becomes the direct child of
# tini (init: true). Backgrounding it + `trap kill` did NOT reliably deliver
# SIGTERM to the actual uvicorn process on `docker stop`, so on the NAS's
# frequent restarts the server was SIGKILLed after the stop-grace — severing
# asyncpg connections mid-write and truncating the libtorrent resume-data
# flush. With exec, tini → uvicorn directly and SIGTERM triggers a graceful
# lifespan shutdown. The Xvfb/dbus background jobs are orphaned and reaped by
# tini (they're throwaway and die with the container).
# --no-proxy-headers: uvicorn trusts loopback by default. The app applies
# misc.trusted_proxy_hosts, which must be the only rule for X-Forwarded-*.
if [ "$(id -u)" = '0' ]; then
    exec gosu miramedia uv run uvicorn miramedia.main:app --app-dir /app --host 0.0.0.0 --port "$PORT" --no-proxy-headers $WORKER_OPTIONS $DEV_OPTIONS
else
    exec uv run uvicorn miramedia.main:app --app-dir /app --host 0.0.0.0 --port "$PORT" --no-proxy-headers $WORKER_OPTIONS $DEV_OPTIONS
fi