#!/usr/bin/env bash
# Starts both services, runs the full demo, saves output to evidence/, then stops the services.
set -euo pipefail
cd "$(dirname "$0")"
rm -rf logs evidence && mkdir -p logs evidence

python3 payment_service.py > /dev/null 2>&1 &
PAY=$!
python3 checkout_service.py > /dev/null 2>&1 &
CHK=$!
trap 'kill $PAY $CHK 2>/dev/null || true' EXIT
sleep 1

python3 demo.py | tee evidence/demo_output.txt
cp logs/*.log evidence/
