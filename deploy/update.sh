#!/usr/bin/env bash
# Install the latest published release of the BBQ gateway. Run as root by
# bbq-update.service when the web page asks for an update (it creates
# /var/lib/bbq/update-request). Whatever that file says, this installs only
# the latest release of REPO from GitHub.
#
# Installed to /usr/local/lib/bbq/update.sh by deploy/install.sh. Can also be
# run by hand: sudo /usr/local/lib/bbq/update.sh
set -euo pipefail

REPO="toinou-apps/bbq-thermometer-gateway"
STATE_DIR="${BBQ_STATE_DIR:-/var/lib/bbq}"  # override only for tests
REQUEST="$STATE_DIR/update-request"
STATUS="$STATE_DIR/update-status.json"

# Everything is inside main(), which bash reads in full before running it, so
# the installer may replace this file while it runs.
main() {
    # Remove the request first: bbq-update.path starts this job again as long as the file exists.
    rm -f "$REQUEST"
    mkdir -p "$STATE_DIR"

    status running "" "Checking the latest version"
    local tag
    if ! tag="$(latest_tag)"; then
        status failed "" "Couldn't reach GitHub to download the update. Check the Pi's internet connection."
        exit 1
    fi
    if [[ ! "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        status failed "" "GitHub returned an unexpected version name: $tag"
        exit 1
    fi

    status running "$tag" "Downloading $tag"
    local work
    work="$(mktemp -d /tmp/bbq-update.XXXXXX)"
    # Expanded now: $work is local and gone by the time the EXIT trap runs.
    # shellcheck disable=SC2064
    trap "rm -rf '$work'" EXIT
    if ! curl -fsSL --retry 3 --max-time 300 -o "$work/release.tar.gz" \
        "https://github.com/$REPO/archive/refs/tags/$tag.tar.gz"; then
        status failed "$tag" "Couldn't download $tag from GitHub."
        exit 1
    fi
    mkdir "$work/src"
    if ! tar -xzf "$work/release.tar.gz" -C "$work/src" --strip-components=1 \
        || [[ ! -f "$work/src/deploy/install.sh" ]]; then
        status failed "$tag" "The download of $tag is damaged or incomplete."
        exit 1
    fi

    status running "$tag" "Installing $tag. The page reconnects by itself in a few minutes."
    if bash "$work/src/deploy/install.sh" >"$work/install.log" 2>&1; then
        cat "$work/install.log"
        status "done" "$tag" "Updated to $tag."
    else
        cat "$work/install.log"
        status failed "$tag" "Installing $tag failed. Details: journalctl -u bbq-update"
        # The old code may have been half replaced: make sure a service is running.
        systemctl restart bbq || true
        exit 1
    fi
}

latest_tag() {
    curl -fsSL --retry 3 --max-time 30 -H "Accept: application/vnd.github+json" \
        "https://api.github.com/repos/$REPO/releases/latest" \
        | python3 -c 'import json, sys; print(json.load(sys.stdin)["tag_name"])'
}

# status STATE VERSION MESSAGE: what the page shows (read by the gateway).
status() {
    STATE="$1" VERSION="$2" MESSAGE="$3" python3 - "$STATUS" <<'PY'
import json, os, sys, time
path = sys.argv[1]
data = {"state": os.environ["STATE"], "version": os.environ["VERSION"],
        "message": os.environ["MESSAGE"], "at": time.time()}
with open(path + ".tmp", "w") as f:
    json.dump(data, f)
os.chmod(path + ".tmp", 0o644)
os.replace(path + ".tmp", path)
PY
    echo "[$1] $3"
}

main "$@"
