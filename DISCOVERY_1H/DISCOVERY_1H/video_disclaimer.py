"""Telegram /video sends the canonical audiovisual disclaimer master.

The MP4 is served byte-for-byte from the repository. Never transcode or edit it.
"""
from pathlib import Path

DISCLAIMER_MASTER = (
    Path(__file__).resolve().parent
    / "media"
    / "videos"
    / "intro"
    / "disclaimer"
    / "disclaimer_laboratorio_definitivo_360p.mp4"
)


async def video_cmd(update, context):
    """Send the complete official disclaimer MP4 as the first video content."""
    message = update.effective_message
    if not DISCLAIMER_MASTER.is_file():
        await message.reply_text(
            "Master audiovisivo ufficiale non disponibile sul servizio. "
            "Nessuna versione alternativa o ricodificata verrà inviata."
        )
        return

    # Open the committed master directly: no conversion, trimming or re-encoding.
    with DISCLAIMER_MASTER.open("rb") as master:
        await message.reply_video(
            video=master,
            supports_streaming=True,
        )
