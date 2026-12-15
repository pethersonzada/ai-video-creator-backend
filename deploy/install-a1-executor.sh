#!/usr/bin/env bash
# Run ONLY on a new, explicitly authorized Ubuntu 24.04 ARM64 cloud executor, never the API VM.
set -Eeuo pipefail
umask 027
[[ "${1:-}" == "--new-a1-executor" && $EUID == 0 && "$(uname -m)" == aarch64 ]] || { echo 'Requires a new authorized ARM64 executor'; exit 2; }
. /etc/os-release
[[ "$ID" == ubuntu && "$VERSION_ID" == 24.04 ]]
[[ ! -e /etc/ai-video-creator.env && ! -e /opt/ai-video-creator/current ]] || { echo 'Refusing to modify API host'; exit 2; }
[[ "$(awk '/MemTotal/{print $2}' /proc/meminfo)" -ge 10000000 ]] || { echo 'Requires at least approximately 12 GiB RAM'; exit 2; }
root=/opt/avc-remote
test ! -e "$root" || { echo 'Existing executor: use a reviewed upgrade, not reinstall'; exit 2; }
apt-get update -qq
apt-get install -y --no-install-recommends git curl ca-certificates python3-venv ffmpeg xz-utils libgl1-mesa-dri libatomic1
id avc-executor >/dev/null 2>&1 || useradd --system --create-home --home-dir /var/lib/avc-executor --shell /usr/sbin/nologin avc-executor
install -d -m 0755 "$root"
install -d -m 0700 /etc/avc-remote
# Download exact Node distribution and check upstream published digest.
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
node_version=v22.16.0
archive="node-$node_version-linux-arm64.tar.xz"
curl -fLsS --retry 2 "https://nodejs.org/dist/$node_version/$archive" -o "$tmp/$archive"
curl -fLsS --retry 2 "https://nodejs.org/dist/$node_version/SHASUMS256.txt" -o "$tmp/SHASUMS256.txt"
(cd "$tmp"; grep -F "  $archive" SHASUMS256.txt | sha256sum -c -)
tar -xJf "$tmp/$archive" -C "$root"
ln -s "$root/node-$node_version-linux-arm64" "$root/node"
export PATH="$root/node/bin:$PATH"
checkout() {
  git init -q "$2"
  git -C "$2" remote add origin "$1"
  git -C "$2" fetch --quiet --depth=1 origin "$3"
  git -C "$2" checkout --quiet --detach FETCH_HEAD
  test "$(git -C "$2" rev-parse HEAD)" = "$3"
}
# The backend is this reviewed checkout, not an unpinned main branch.
backend="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
test -f "$backend/paired_agent.py"
git -C "$backend" diff --quiet && git -C "$backend" diff --cached --quiet
checkout https://github.com/pethersonzada/ai-video-creator-backend.git "$root/backend" "$(git -C "$backend" rev-parse HEAD)"
checkout https://github.com/pethersonzada/ai-video-creator-frontend.git "$root/atelier" 65bb2fa2c3accd7a96c0f4854213847f11c849b5
python3 -m venv "$root/api"
"$root/api/bin/pip" install --only-binary=:all: -r "$root/backend/requirements.txt"
python3 -m venv "$root/voice"
"$root/voice/bin/pip" install --only-binary=:all: onnxruntime==1.23.2 onnx==1.19.1 numpy==2.2.6 scipy==1.15.3
(cd "$root/atelier/web"; npm ci --no-audit --no-fund; npm install --no-save --package-lock=false --no-audit --no-fund playwright@1.56.1; npx playwright install-deps chromium)
export PLAYWRIGHT_BROWSERS_PATH="$root/browsers"
(cd "$root/atelier/web"; npx playwright install chromium)
mkdir -p "$root/assets/kokoro/onnx" "$root/assets/kokoro/voices"
base=https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/resolve/1939ad2a8e416c0acfeecc08a694d14ef25f2231
for f in onnx/model.onnx tokenizer.json voices/pf_dora.bin voices/pm_alex.bin voices/pm_santa.bin; do
 curl -fLsS --retry 2 --max-time 240 "$base/$f" -o "$root/assets/kokoro/$f"
done
# Exact model integrity. Other voice hashes are checked by the production render entry.
printf '%s  %s\n' 8fbea51ea711f2af382e88c833d9e288c6dc82ce5e98421ea61c058ce21a34cb "$root/assets/kokoro/onnx/model.onnx" | sha256sum -c -
# The unprivileged user must read installed files, but cannot modify code/model or credentials.
chmod -R a+rX "$root"
install -m 0644 "$root/backend/deploy/avc-remote-executor.service" /etc/systemd/system/avc-remote-executor.service
systemctl daemon-reload
# No service start, token generation, external connection or changes to API VM.
echo 'AVC executor installed. Start only after approved control-plane activation and private pairing.'
