#!/bin/bash
cd "$(dirname "$0")" || exit 1
if ! command -v node >/dev/null; then
  echo "Node.js is needed. Install the LTS version from https://nodejs.org and start this again."
  open https://nodejs.org; read -r -p "Press Enter to close."; exit 1
fi
[ -d node_modules/playwright-core ] || npm install --no-audit --no-fund
node src/main.js
read -r -p "Press Enter to close."
