# SMOL APT Repository (`sudo apt install smol`)

This directory contains the tooling to generate and publish a standard Debian/Ubuntu/Linux Mint APT repository for `smol` (`amd64`), hosted on **GitHub Pages** (`https://ajaycarlos.github.io/smol`) without storing large `.deb` binaries in Git history.

## How It Works

1. `.github/workflows/apt-repo.yml` runs whenever a GitHub Release is published (or manually via `workflow_dispatch`).
2. `packaging/apt/build_apt_repo.sh` downloads `smol_*_amd64.deb` from GitHub Releases into a temporary staging directory (`pool/main/s/smol/`).
3. `apt-ftparchive` generates:
   - `dists/stable/main/binary-amd64/Packages` & `Packages.gz`
   - `dists/stable/Release`
4. If a GPG signing key is configured in GitHub Secrets, `Release` is signed into `Release.gpg` and `InRelease`, and the public key is exported to `smol-archive-keyring.gpg` and `smol-archive-keyring.asc`.
5. `actions/deploy-pages` publishes the generated static site directly to GitHub Pages (zero `gh-pages` git commits or binary bloat).

## One-Time Setup (Maintainer)

### 1. Enable GitHub Pages (GitHub Actions source)
In **GitHub → Repository Settings → Pages → Build and deployment**:
- Set **Source** to **GitHub Actions**.

### 2. Generate & Add a GPG Signing Key (Recommended)
APT on modern Debian/Ubuntu/Mint requires signed repositories by default. Create a dedicated signing key locally (or reuse your release key):

```bash
# Generate an RSA-4096 or Ed25519 key without expiration (or with a long expiry)
gpg --full-generate-key

# List the key ID / fingerprint
gpg --list-secret-keys --keyid-format=long

# Export the private key (base64-encoded for GitHub Secrets)
gpg --armor --export-secret-keys <KEY_ID> | base64 -w0
```

Add the following **Repository Secrets** in **GitHub → Settings → Secrets and variables → Actions**:
- `APT_GPG_PRIVATE_KEY`: the base64-encoded (or raw ASCII-armored) private key
- `APT_GPG_PASSPHRASE`: the key passphrase (leave unset if the key has no passphrase)

### 3. Publish `v6.0.0` to the APT Repository
Run the **Publish APT Repository** workflow manually from the **Actions** tab (or via `gh workflow run apt-repo.yml -f tag_name=v6.0.0`). Future releases will update the APT repo automatically.

## Local Dry-Run / Testing

You can test generating the APT repository metadata locally without pushing anything:

```bash
chmod +x packaging/apt/build_apt_repo.sh
./packaging/apt/build_apt_repo.sh --tag v6.0.0 --out ./build/apt-repo
```

Or with a local `.deb` file:

```bash
./packaging/apt/build_apt_repo.sh --deb dist/smol_6.0.0_amd64.deb --out ./build/apt-repo
```

## User Installation Commands

Once published with GPG signing:

```bash
curl -fsSL https://ajaycarlos.github.io/smol/smol-archive-keyring.gpg | sudo tee /usr/share/keyrings/smol-archive-keyring.gpg >/dev/null
echo "deb [arch=amd64 signed-by=/usr/share/keyrings/smol-archive-keyring.gpg] https://ajaycarlos.github.io/smol stable main" | sudo tee /etc/apt/sources.list.d/smol.list >/dev/null
sudo apt update
sudo apt install smol
```
