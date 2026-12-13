#!/usr/bin/env bash
set -euo pipefail

source .venv/bin/activate
export PYTHONPATH=.

W=8

python -m backend.experiments.run_matrix --scenarios offpeak peak congested --seeds 6 7 8 9 10 11 12 13 14 15 --controllers fixed full --routes 1 --workers "$W"

python -m backend.experiments.run_matrix --scenarios peak --seeds 6 7 8 9 10 11 12 13 14 15 --controllers fixed full --routes 2 3 --workers "$W"

python -m backend.experiments.run_matrix --scenarios peak --seeds 6 7 8 9 10 11 12 13 14 15 --controllers full_no_coordination full_no_advance full_no_recovery full_loss30 full_loss100 --routes 1 --workers "$W"

echo ALL_DONE
