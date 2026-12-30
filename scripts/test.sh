#!/usr/bin/env sh
# Linux/macOS: tüm testleri çalıştırır.
set -e
cd "$(dirname "$0")/.."
python3 -m pytest -q -p no:warnings
echo "Testler geçti."
