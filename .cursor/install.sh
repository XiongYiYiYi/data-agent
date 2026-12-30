#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# 全程非交互，遇到已有的配置文件时保留原文件。
apt_install() {
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
    -o Dpkg::Options::=--force-confold "$@" </dev/null
}

# 安装 Docker、uv 和仓库依赖。已安装则跳过。
if ! command -v docker >/dev/null 2>&1; then
  sudo apt-get update -qq
  apt_install ca-certificates curl gnupg iptables fuse-overlayfs
  sudo install -m 0755 -d /etc/apt/keyrings
  curl --retry 3 --retry-delay 5 -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
  sudo chmod a+r /etc/apt/keyrings/docker.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
  sudo apt-get update -qq
  apt_install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  sudo mkdir -p /etc/docker
  printf '%s\n' '{' '  "storage-driver": "fuse-overlayfs"' '}' | sudo tee /etc/docker/daemon.json >/dev/null
  sudo update-alternatives --set iptables /usr/sbin/iptables-legacy
  sudo update-alternatives --set ip6tables /usr/sbin/ip6tables-legacy
  sudo groupadd -f docker
  sudo usermod -aG docker ubuntu
fi

if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/0.14.0/install.sh | env UV_INSTALL_DIR="$HOME/.local/bin" UV_NO_MODIFY_PATH=1 sh
  sudo ln -sf "$HOME/.local/bin/uv" /usr/local/bin/uv
  sudo ln -sf "$HOME/.local/bin/uvx" /usr/local/bin/uvx
fi

# 云端镜像自带的 nvm 默认是 Node 22，这里单独安装 Node 24。
NODE_VERSION=24.24.0
NODE_SHA256=dde10a3a9dc4b3a942ecd0aef322dd9ed3ad869eebe7988cfba8101efd6ea937
NODE_HOME=/opt/node24
if [ "$("$NODE_HOME/bin/node" --version 2>/dev/null)" != "v$NODE_VERSION" ]; then
  tmp="$(mktemp -d)"
  curl -fsSL -o "$tmp/node.tar.gz" "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-linux-x64.tar.gz"
  echo "$NODE_SHA256  $tmp/node.tar.gz" | sha256sum -c -
  sudo rm -rf "$NODE_HOME"
  sudo mkdir -p "$NODE_HOME"
  sudo tar -xzf "$tmp/node.tar.gz" -C "$NODE_HOME" --strip-components=1 --no-same-owner
  rm -rf "$tmp"
fi
export PATH="$NODE_HOME/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
if [ ! -x "$NODE_HOME/bin/pnpm" ]; then
  sudo env PATH="$PATH" npm install -g --prefix "$NODE_HOME" pnpm@10.33.4
fi
# 追加在 nvm 初始化之后，保证新开的 shell 优先使用 Node 24。
path_line='export PATH="/opt/node24/bin:$PATH"'
for rc in "$HOME/.bashrc" "$HOME/.profile"; do
  grep -qxF "$path_line" "$rc" 2>/dev/null || printf '\n%s\n' "$path_line" >> "$rc"
done
uv python install 3.13
uv sync --frozen
cd "$ROOT/frontend"
pnpm install --frozen-lockfile
pnpm exec playwright install chromium
