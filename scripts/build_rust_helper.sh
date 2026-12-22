#!/usr/bin/env bash
# Optional: build the Rust fast-scan helper. Jarvis works without it
# (pure-Python fallback in core/rust_helper.py) — this only speeds up
# large local file/log searches.
set -euo pipefail
cd "$(dirname "$0")/../rust/jarvis_fast"
if ! command -v cargo >/dev/null 2>&1; then
  echo "Rust (cargo) not found. Install it once with:"
  echo "  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh"
  echo "Then re-run this script. Jarvis keeps working without it."
  exit 1
fi
cargo build --release
echo "Built: $(pwd)/target/release/jarvis_fast"
./target/release/jarvis_fast ping
