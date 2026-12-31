"""Avvio Telegram locale Termux: polling, senza webhook/Render."""
import asyncio
import getpass
import os

from telegram import Bot, Update
from telegram.ext import Application
from telegram_discovery import register_discovery_handlers

import os
from pathlib import Path
import getpass

def load_telegram_token():
    config_dir = Path.home() / ".config" / "simulazionario"
    config_file = config_dir / "telegram.env"
    if config_file.exists():
        for line in config_file.read_text(encoding="utf-8").splitlines():
            if line.startswith("TELEGRAM_BOT_TOKEN="):
                value = line.split("=", 1)[1].strip()
                if value:
                    return value

    value = getpass.getpass("Token Telegram (input nascosto, salvato localmente): ").strip()
    if not value:
        raise SystemExit("Token Telegram mancante.")
    config_dir.mkdir(parents=True, exist_ok=True)
    config_file.write_text("TELEGRAM_BOT_TOKEN=" + value + "\\n", encoding="utf-8")
    os.chmod(config_file, 0o600)
    return value



async def _current_webhook(token):
    bot = Bot(token=token)
    await bot.initialize()
    try:
        info = await bot.get_webhook_info()
        return info.url or ""
    finally:
        await bot.shutdown()


def main():
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        token = load_telegram_token().strip()
    if not token:
        raise SystemExit("Token Telegram mancante; avvio annullato.")
    webhook_url = asyncio.run(_current_webhook(token))
    if webhook_url:
        print("Telegram ha già un webhook registrato. Il polling locale richiede di disattivarlo.")
        print("Nessuna modifica viene fatta senza la tua conferma esplicita.")
        if input("Scrivi DISATTIVA_WEBHOOK per passare al polling locale: ").strip() != "DISATTIVA_WEBHOOK":
            raise SystemExit("Avvio annullato; webhook lasciato invariato.")
    app = Application.builder().token(token).build()
    register_discovery_handlers(app)
    print("SIMULazionario locale avviato. Usa /cerca su Telegram. CTRL+C per fermare.", flush=True)
    # PTB elimina il webhook solo dopo la conferma esplicita qui sopra.
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=False)


if __name__ == "__main__":
    main()
