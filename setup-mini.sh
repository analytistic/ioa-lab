#!/bin/sh
# Optional mini-SWE-agent adapter. The offline demo and Pi do not need it.
set -eu
cd "$(dirname "$0")"
rev=eea7bc9f9c5eed05a176203c4eb8734c95d26e1e
mkdir -p .local
if [ ! -d .local/mini/.git ]; then
  git init -q .local/mini
fi
if ! git -C .local/mini cat-file -e "$rev^{commit}" 2>/dev/null; then
  git -C .local/mini fetch --depth 1 https://github.com/SWE-agent/mini-swe-agent.git "$rev"
fi
git -C .local/mini checkout -q --detach "$rev"
test "$(git -C .local/mini rev-parse HEAD)" = "$rev"
if command -v uv >/dev/null; then
  uv venv --allow-existing --python 3.12 .venv
  uv pip install --python .venv/bin/python -r requirements.txt
else
  python3.12 -m venv .venv
  .venv/bin/python -m pip install -r requirements.txt
fi
