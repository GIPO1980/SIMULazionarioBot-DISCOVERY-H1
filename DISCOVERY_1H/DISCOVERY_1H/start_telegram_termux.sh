#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail
set +x
set -a
source "$HOME/.config/simulazionario/telegram.env"
set +a
cd "$HOME/SIMULazionarioSMARTbot_TEST_PR84"
exec python telegram_local.py
