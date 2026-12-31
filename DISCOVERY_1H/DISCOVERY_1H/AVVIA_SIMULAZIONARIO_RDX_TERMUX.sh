#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail
cd "$HOME/SIMULazionarioSMARTbot_TEST_PR84"
exec python telegram_local.py
