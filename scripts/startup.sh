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
# The app reads MIRAMEDIA_CONFIG_FILE first, so this script must use the same file.
CONFIG_FILE="${MIRAMEDIA_CONFIG_FILE:-$CONFIG_DIR/config.toml}"
EXAMPLE_CONFIG="/app/config.example.toml"

echo "Checking configuration setup..."

# Create the config directories if they don't exist
mkdir -p "$CONFIG_DIR" "${CONFIG_FILE%/*}"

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
    chown miramedia:miramedia "$CONFIG_FILE" || echo "WARNING: could not change the owner of $CONFIG_FILE" >&2

    # Docker creates a missing folder of a bind mount with the owner root.
    for dir in /data /app/images; do
        [ -d "$dir" ] || continue
        if [ "$(stat -c '%U' "$dir")" != "miramedia" ]; then
            echo "Fixing ownership of $dir (this may take a while for large media libraries)..."
            chown -R miramedia:miramedia "$dir"
        else
            echo "$dir ownership is already correct."
        fi
    done

    # Put the app user into the group that owns a mounted device or socket.
    # gosu takes the groups from /etc/group, so `group_add` of Compose has no effect.
    _join_group_of() {
        local path="$1" new_group="$2" gid group
        gid="$(stat -c '%g' "$path")"
        [ "$gid" != "0" ] || return 0
        # getent fails for an unknown group, and that must not stop the start.
        group="$(getent group "$gid" | cut -d: -f1 || true)"
        if [ -z "$group" ]; then
            group="$new_group"
            groupadd -g "$gid" "$group"
        fi
        if [[ " $(id -nG miramedia) " != *" $group "* ]]; then
            echo "Adding miramedia to group '$group' (gid $gid) for access to $path..."
            usermod -aG "$group" miramedia
        fi
    }

    # Legacy: if /var/run/docker.sock is still mounted, a manual docker CLI inside
    # the container can connect. In-app apply is disabled; updates belong on
    # the host (`docker compose pull && docker compose up -d`).
    DOCKER_SOCK=${MIRAMEDIA_UPDATES__DOCKER_SOCKET_PATH:-/var/run/docker.sock}
    if [ -S "$DOCKER_SOCK" ]; then
        _join_group_of "$DOCKER_SOCK" dockersock
    fi

    # Graphics processors for hardware encodes ([encode.hardware]).
    for render_device in /dev/dri/renderD*; do
        if [ -c "$render_device" ]; then
            _join_group_of "$render_device" "render$(stat -c '%g' "$render_device")"
        fi
    done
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

# One worker is the supported mode: only one worker can run the native torrent
# session, and each worker has its own login cache.
echo "Starting with $WORKERS uvicorn worker(s)."
if [ "$WORKERS" -gt 1 ]; then
    echo "WARNING: MIRAMEDIA_WEB_WORKERS=$WORKERS is not supported. Set it to 1."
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