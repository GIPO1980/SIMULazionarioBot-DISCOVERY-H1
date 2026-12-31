"""Avvio locale Termux: usa l'unica applicazione completa di telegram_bot."""
import os
import asyncio
import getpass
from pathlib import Path

from telegram import Bot, Update


def load_telegram_token():
    config_dir = Path.home() / ".config" / "simulazionario"
    config_file = config_dir / "telegram.env"
    value = ""

    if config_file.exists():
        for line in config_file.read_text(encoding="utf-8").splitlines():
            if line.startswith("TELEGRAM_BOT_TOKEN="):
                value = line.split("=", 1)[1].strip()
                break

    if not value:
        value = getpass.getpass(
            "Token Telegram (input nascosto): "
        ).strip()

    if not value or ":" not in value or "\n" in value:
        raise SystemExit("Token mancante o non valido.")

    config_dir.mkdir(parents=True, exist_ok=True)
    config_file.write_text(
        "TELEGRAM_BOT_TOKEN=" + value + "\n",
        encoding="utf-8"
    )
    os.chmod(config_file, 0o600)
    return value


async def current_webhook(token):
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
        token = load_telegram_token()

    os.environ["TELEGRAM_BOT_TOKEN"] = token

    webhook_url = asyncio.run(current_webhook(token))
    if webhook_url:
        print("È già registrato un webhook Telegram.")
        print("Per passare al polling locale occorre disattivarlo.")
        confirm = input(
            "Scrivi DISATTIVA_WEBHOOK per confermare: "
        ).strip()
        if confirm != "DISATTIVA_WEBHOOK":
            raise SystemExit("Avvio annullato. Webhook invariato.")

    # Import dopo aver impostato il token:
    # telegram_bot costruisce e registra tutti gli handler.
    import telegram_bot

    app = telegram_bot.app

    if not app.handlers:
        raise SystemExit("ERRORE: nessun handler registrato.")

    print(
        "Applicazione principale caricata:",
        sum(len(group) for group in app.handlers.values()),
        "gestori registrati.",
        flush=True
    )
    print(
        "SIMULAzionario locale operativo. "
        "Comandi disponibili tramite Telegram. CTRL+C per fermare.",
        flush=True
    )

    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=False
    )


if __name__ == "__main__":
    main()
