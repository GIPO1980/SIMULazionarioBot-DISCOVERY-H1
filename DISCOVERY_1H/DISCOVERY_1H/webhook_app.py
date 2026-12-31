from contextlib import asynccontextmanager
import os, asyncio, logging, time
from fastapi import FastAPI, Request, HTTPException
from telegram import Update
from telegram_bot import app, lifespan_start, lifespan_stop

logging.basicConfig(level=logging.INFO)
_update_tasks=set()
_update_semaphore=asyncio.Semaphore(12)

@asynccontextmanager
async def lifespan(api:FastAPI):
    await lifespan_start()
    yield
    if _update_tasks:
        await asyncio.gather(*list(_update_tasks),return_exceptions=True)
    await lifespan_stop()

# Privacy-first: FastAPI's optional native OpenTelemetry exporters are not needed
# by this webhook. Disable them explicitly (including env-based auto-config)
# while retaining Python/Uvicorn application logs and Telegram error handling.
api=FastAPI(
    title="SimulazionarioBOT analysis webhook",
    lifespan=lifespan,
    telemetry={
        "tracing": False,
        "metrics": False,
        "logs": False,
        "operation_spans": False,
        "auto_configure": False,
    },
)
@api.get("/")
async def health(): return {"service":"SimulazionarioBOT","status":"ready","mode":"command-driven-analysis"}

@api.post("/telegram")
async def telegram_webhook(request:Request):
    secret=os.getenv("TELEGRAM_WEBHOOK_SECRET","").strip()
    if secret and request.headers.get("x-telegram-bot-api-secret-token")!=secret:
        raise HTTPException(403,"Forbidden")
    data=await request.json()
    update=Update.de_json(data,app.bot)
    message=update.effective_message
    command=(message.text or "").split(maxsplit=1)[0].split("@")[0] if message and message.text else "non-command"
    async def process():
        started=time.monotonic()
        async with _update_semaphore:
            logging.info("Telegram update accepted: %s",command[:40])
            try:
                await app.process_update(update)
                logging.info("Telegram update completed: %s in %.2fs",command[:40],time.monotonic()-started)
            except Exception:
                logging.exception("Telegram update failed: %s",command[:40])
    task=asyncio.create_task(process())
    _update_tasks.add(task)
    task.add_done_callback(_update_tasks.discard)
    return {"ok":True}
