#!/usr/bin/env bash
# Build a static APT repository for SMOL (amd64) from GitHub Release .deb assets
# or local .deb files, without committing large binaries to git.
#
# Output layout:
#   <out_dir>/
#     index.html
#     smol-archive-keyring.gpg   (when GPG signing is enabled)
#     smol-archive-keyring.asc   (when GPG signing is enabled)
#     pool/main/s/smol/smol_<ver>_amd64.deb
#     dists/stable/
#       Release
#       Release.gpg              (when GPG signing is enabled)
#       InRelease                (when GPG signing is enabled)
#       main/binary-amd64/
#         Packages
#         Packages.gz

set -euo pipefail

REPO="ajaycarlos/smol"
OUT_DIR="./build/apt-repo"
BASE_URL="https://ajaycarlos.github.io/smol"
GPG_KEY="${GPG_KEY_ID:-}"
TAGS=()
LOCAL_DEBS=()

usage() {
    cat <<EOF
Usage: $(basename "$0") [OPTIONS]

Options:
  --out <dir>        Output directory for generated APT repo (default: ./build/apt-repo)
  --tag <tag>        GitHub release tag to fetch .deb from (repeatable; e.g. v6.0.0 or latest)
  --deb <path>       Local .deb file to include instead of/in addition to downloading (repeatable)
  --repo <owner/rep> GitHub repository (default: ajaycarlos/smol)
  --gpg-key <id>     GPG key ID/fingerprint to sign Release (or set GPG_KEY_ID env var)
  --base-url <url>   Public base URL shown in generated index.html (default: https://ajaycarlos.github.io/smol)
  -h, --help         Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --out)
            OUT_DIR="$2"
            shift 2
            ;;
        --tag)
            TAGS+=("$2")
            shift 2
            ;;
        --deb)
            LOCAL_DEBS+=("$2")
            shift 2
            ;;
        --repo)
            REPO="$2"
            shift 2
            ;;
        --gpg-key)
            GPG_KEY="$2"
            shift 2
            ;;
        --base-url)
            BASE_URL="${2%/}"
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

for cmd in apt-ftparchive dpkg-deb gzip; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        echo "Error: required tool '$cmd' not found in PATH." >&2
        exit 1
    fi
done

if [[ ${#TAGS[@]} -eq 0 && ${#LOCAL_DEBS[@]} -eq 0 ]]; then
    TAGS=("latest")
fi

rm -rf "$OUT_DIR"
mkdir -p "$OUT_DIR/pool/main/s/smol"
mkdir -p "$OUT_DIR/dists/stable/main/binary-amd64"

# Copy any local .deb files first
for deb in "${LOCAL_DEBS[@]}"; do
    if [[ ! -f "$deb" ]]; then
        echo "Error: local .deb not found: $deb" >&2
        exit 1
    fi
    cp -f "$deb" "$OUT_DIR/pool/main/s/smol/"
    echo "Added local package: $(basename "$deb")"
done

# Download .deb assets from GitHub Releases
download_release_deb() {
    local tag="$1"
    local tmp_dir
    tmp_dir="$(mktemp -d)"

    if command -v gh >/dev/null 2>&1 && [[ -n "${GH_TOKEN:-${GITHUB_TOKEN:-}}" || -f "${HOME}/.config/gh/hosts.yml" ]]; then
        if [[ "$tag" == "latest" ]]; then
            gh release download --repo "$REPO" --pattern "smol_*_amd64.deb" --dir "$tmp_dir"
        else
            gh release download "$tag" --repo "$REPO" --pattern "smol_*_amd64.deb" --dir "$tmp_dir"
        fi
    else
        # Fallback to GitHub REST API + curl (works without gh auth for public repos)
        local api_url
        if [[ "$tag" == "latest" ]]; then
            api_url="https://api.github.com/repos/${REPO}/releases/latest"
        else
            api_url="https://api.github.com/repos/${REPO}/releases/tags/${tag}"
        fi
        local asset_url
        asset_url="$(curl -fsSL "$api_url" | python3 -c "
import json, sys, fnmatch
data = json.load(sys.stdin)
for a in data.get('assets', []):
    if fnmatch.fnmatch(a['name'], 'smol_*_amd64.deb'):
        print(a['browser_download_url'])
        break
")"
        if [[ -z "$asset_url" ]]; then
            echo "Error: no smol_*_amd64.deb asset found in release '$tag' of $REPO" >&2
            rm -rf "$tmp_dir"
            exit 1
        fi
        curl -fL "$asset_url" -o "$tmp_dir/$(basename "$asset_url")"
    fi

    local count=0
    for f in "$tmp_dir"/smol_*_amd64.deb; do
        [[ -e "$f" ]] || continue
        cp -f "$f" "$OUT_DIR/pool/main/s/smol/"
        echo "Downloaded release package ($tag): $(basename "$f")"
        count=$((count + 1))
    done
    rm -rf "$tmp_dir"

    if [[ $count -eq 0 ]]; then
        echo "Error: failed to download smol_*_amd64.deb for tag '$tag'" >&2
        exit 1
    fi
}

for tag in "${TAGS[@]}"; do
    download_release_deb "$tag"
done

# Verify all .deb files in pool
shopt -s nullglob
POOL_DEBS=("$OUT_DIR/pool/main/s/smol/"*.deb)
shopt -u nullglob
if [[ ${#POOL_DEBS[@]} -eq 0 ]]; then
    echo "Error: no .deb files present in $OUT_DIR/pool/main/s/smol/" >&2
    exit 1
fi

for deb in "${POOL_DEBS[@]}"; do
    dpkg-deb --info "$deb" >/dev/null
done

# Generate Packages and Packages.gz from repo root so Filename is pool/main/s/smol/...
(
    cd "$OUT_DIR"
    apt-ftparchive packages pool/main > dists/stable/main/binary-amd64/Packages
    gzip -9 -k -f dists/stable/main/binary-amd64/Packages
)

# Generate Release file
(
    cd "$OUT_DIR/dists/stable"
    apt-ftparchive \
        -o APT::FTPArchive::Release::Origin="smol" \
        -o APT::FTPArchive::Release::Label="smol" \
        -o APT::FTPArchive::Release::Suite="stable" \
        -o APT::FTPArchive::Release::Codename="stable" \
        -o APT::FTPArchive::Release::Architectures="amd64" \
        -o APT::FTPArchive::Release::Components="main" \
        -o APT::FTPArchive::Release::Description="SMOL Official APT Repository" \
        release . > Release.tmp
    mv Release.tmp Release
)

# Sign Release if GPG_KEY is configured
SIGNED=false
if [[ -n "$GPG_KEY" ]]; then
    if ! command -v gpg >/dev/null 2>&1; then
        echo "Error: GPG_KEY specified ($GPG_KEY) but 'gpg' is not installed." >&2
        exit 1
    fi

    if ! gpg --batch --list-secret-keys "$GPG_KEY" >/dev/null 2>&1; then
        echo "Error: GPG secret key '$GPG_KEY' not found in keyring (GNUPGHOME=${GNUPGHOME:-default})." >&2
        exit 1
    fi

    GPG_OPTS=(--batch --yes --pinentry-mode loopback)
    if [[ -n "${GPG_PASSPHRASE:-}" ]]; then
        GPG_OPTS+=(--passphrase-fd 0)
    fi

    if [[ -n "${GPG_PASSPHRASE:-}" ]]; then
        printf '%s' "$GPG_PASSPHRASE" | gpg "${GPG_OPTS[@]}" --local-user "$GPG_KEY" --armor --detach-sign -o "$OUT_DIR/dists/stable/Release.gpg" "$OUT_DIR/dists/stable/Release"
        printf '%s' "$GPG_PASSPHRASE" | gpg "${GPG_OPTS[@]}" --local-user "$GPG_KEY" --clearsign -o "$OUT_DIR/dists/stable/InRelease" "$OUT_DIR/dists/stable/Release"
    else
        gpg "${GPG_OPTS[@]}" --local-user "$GPG_KEY" --armor --detach-sign -o "$OUT_DIR/dists/stable/Release.gpg" "$OUT_DIR/dists/stable/Release"
        gpg "${GPG_OPTS[@]}" --local-user "$GPG_KEY" --clearsign -o "$OUT_DIR/dists/stable/InRelease" "$OUT_DIR/dists/stable/Release"
    fi

    gpg --batch --yes --export "$GPG_KEY" > "$OUT_DIR/smol-archive-keyring.gpg"
    gpg --batch --yes --armor --export "$GPG_KEY" > "$OUT_DIR/smol-archive-keyring.asc"
    SIGNED=true
    echo "Signed APT Release with GPG key: $GPG_KEY"
else
    echo "Warning: No GPG key configured (GPG_KEY_ID / --gpg-key). Repository is unsigned."
fi

# Generate a simple landing page for GitHub Pages
cat > "$OUT_DIR/index.html" <<EOF
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>SMOL APT Repository</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; max-width: 760px; margin: 3rem auto; padding: 0 1.25rem; line-height: 1.6; color: #1f2328; }
    pre { background: #f6f8fa; border: 1px solid #d0d7de; border-radius: 6px; padding: 1rem; overflow-x: auto; }
    code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.9em; }
  </style>
</head>
<body>
  <h1>SMOL Official APT Repository</h1>
  <p>Install <strong>SMOL</strong> on Debian, Ubuntu, and Linux Mint (<code>amd64</code>):</p>
  <pre><code>curl -fsSL ${BASE_URL}/smol-archive-keyring.gpg | sudo tee /usr/share/keyrings/smol-archive-keyring.gpg >/dev/null
echo "deb [arch=amd64 signed-by=/usr/share/keyrings/smol-archive-keyring.gpg] ${BASE_URL} stable main" | sudo tee /etc/apt/sources.list.d/smol.list >/dev/null
sudo apt update
sudo apt install smol</code></pre>
  <p>Source &amp; releases: <a href="https://github.com/${REPO}">github.com/${REPO}</a> &middot; <a href="${BASE_URL}/privacy.html">Privacy Policy</a></p>
</body>
</html>
EOF

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
if [[ -f "${REPO_ROOT}/docs/privacy.html" ]]; then
    cp -f "${REPO_ROOT}/docs/privacy.html" "$OUT_DIR/privacy.html"
    echo "Copied privacy.html to $OUT_DIR/privacy.html"
fi

echo "APT repository built successfully at: $OUT_DIR (signed=$SIGNED)"
