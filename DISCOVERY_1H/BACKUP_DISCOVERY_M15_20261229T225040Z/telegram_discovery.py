"""Yahoo Discovery con preacquisizione M5 e selezione Telegram senza nuovi download."""
from __future__ import annotations

import asyncio
import logging
import time
import hashlib
import json
import shutil
from pathlib import Path
import pandas as pd
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import CommandHandler, CallbackQueryHandler, ContextTypes

from crypto_shadow.discovery import YahooDiscovery
from crypto_shadow.monitor import YahooFinanceClient

log = logging.getLogger(__name__)
_PAGE_SIZE = 8
_SEARCH_LOCK = asyncio.Lock()
_LAST_SEARCH: dict[int, float] = {}
_MIN_SEARCH_INTERVAL = 2.0

_SELECTION_LOCKS: dict[str, asyncio.Lock] = {}

def analyze(symbol, frame, label=None, download_root=None, archive=True):
    """Adattatore verso il generatore ufficiale RDX."""
    from rdx_strategy_pro import build_rdx_artifacts
    return build_rdx_artifacts(
        symbol, frame, label, download_root, archive
    )





def _private(update: Update) -> bool:
    chat = update.effective_chat
    return bool(chat and chat.type == "private")


def _candidate_label(item: dict) -> str:
    name = str(item.get("display_name") or item.get("symbol") or "Strumento")
    symbol = str(item.get("symbol") or "?")
    venue = str(item.get("exchange_display") or item.get("exchange") or "mercato n/d")
    category = str(item.get("subtype") or item.get("category") or "tipologia n/d")
    label = f"{name} · {symbol} · {venue} · {category}"
    return label[:60]



def _candidate_text(item: dict, number: int) -> str:
    fields = [
        f"{number}. {item.get('display_name') or item.get('symbol')}",
        f"Yahoo: {item.get('symbol') or 'n/d'}",
        f"Categoria: {item.get('category') or 'OTHER'} — {item.get('subtype') or 'non specificata'}",
        f"Mercato/venue: {item.get('exchange_display') or item.get('exchange') or 'non disponibile'}",
        f"Paese: {item.get('country') or 'non disponibile'} · Valuta: {item.get('currency') or 'non disponibile'}",
        f"Metadati: {item.get('metadata_status') or 'non verificati'}",
        "OHLCV M5: acquisizione soltanto dopo la selezione.",
    ]
    if item.get("classification_reason"):
        fields.append(f"Classificazione: {item['classification_reason']}")
    if item.get("query_correction"):
        correction = item["query_correction"]
        fields.append(
            f"Possibile correzione: {correction.get('original')} -> "
            f"{correction.get('suggested')} (da confermare)"
        )
    if item.get("requested_categories"):
        fields.append("Categoria richiesta: " + ", ".join(item["requested_categories"]))
        fields.append(
            "Corrispondenza categoria: "
            + ("sì" if item.get("category_match") else "non verificata")
        )
    return "\n".join(fields)

def _keyboard(items: list[dict], page: int) -> InlineKeyboardMarkup:
    start = page * _PAGE_SIZE
    subset = items[start:start + _PAGE_SIZE]
    rows = []
    for offset, item in enumerate(subset):
        index = start + offset
        rows.append([InlineKeyboardButton(
            f"{index + 1}. {_candidate_label(item)}",
            callback_data=f"yd:s:{index}",
        )])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("‹ Precedenti", callback_data=f"yd:p:{page - 1}"))
    if start + _PAGE_SIZE < len(items):
        nav.append(InlineKeyboardButton("Successivi ›", callback_data=f"yd:p:{page + 1}"))
    if nav:
        rows.append(nav)
    return InlineKeyboardMarkup(rows)



async def _show_page(message, context: ContextTypes.DEFAULT_TYPE, page: int, edit: bool = False):
    items = context.user_data.get("yahoo_discovery_candidates") or []
    query = context.user_data.get("yahoo_discovery_query") or ""

    if not items:
        text = "Nessuna ricerca Discovery attiva. Usa /cerca seguito da nome, ticker o categoria."
        if edit:
            await message.edit_text(text)
        else:
            await message.reply_text(text)
        return

    page_count = max(1, (len(items) + _PAGE_SIZE - 1) // _PAGE_SIZE)
    page = max(0, min(page, page_count - 1))
    start = page * _PAGE_SIZE
    subset = items[start:start + _PAGE_SIZE]

    lines = [
        f"🔎 Yahoo Finance — risultati per: {query}",
        f"Risultati provider: {len(items)} · pagina {page + 1}/{page_count}",
        "OHLCV M5: non acquisiti.",
        "Scegli il listing esatto. L'acquisizione inizierà dopo la selezione.",
        "",
    ]
    lines.extend(
        _candidate_text(item, start + i + 1)
        for i, item in enumerate(subset)
    )

    if context.user_data.get("yahoo_discovery_may_be_truncated"):
        lines.extend([
            "",
            "⚠️ Yahoo potrebbe aver raggiunto il limite risultati: prova una query più specifica.",
        ])

    lines.extend([
        "",
        "La ricerca non scarica dati OHLCV.",
        "Dopo la selezione verrà acquisito soltanto il dataset M5 richiesto.",
    ])

    markup = _keyboard(items, page)
    if edit:
        await message.edit_text("\n\n".join(lines), reply_markup=markup)
    else:
        await message.reply_text("\n\n".join(lines), reply_markup=markup)

async def discovery_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _private(update):
        await update.effective_message.reply_text(
            "Per usare la Discovery, apri una chat privata con il bot."
        )
        return

    search_text = " ".join(context.args or []).strip()
    if not search_text:
        await update.effective_message.reply_text(
            "Uso: /cerca nome, ticker o categoria\n"
            "Esempi: /cerca Stellantis · /cerca oro · /cerca ETF World\n"
            "Scegli il listing esatto dai risultati Yahoo."
        )
        return

    if len(search_text) > 160:
        await update.effective_message.reply_text("Query troppo lunga: massimo 160 caratteri.")
        return

    user_id = update.effective_user.id
    now = time.monotonic()
    if now - _LAST_SEARCH.get(user_id, 0.0) < _MIN_SEARCH_INTERVAL:
        await update.effective_message.reply_text(
            "Attendi un momento prima di avviare un'altra ricerca Yahoo."
        )
        return

    _LAST_SEARCH[user_id] = now
    status = await update.effective_message.reply_text("⏳ Yahoo Discovery in corso…")

    try:
        async with _SEARCH_LOCK:
            result = await asyncio.to_thread(YahooDiscovery().search, search_text)

        if result.get("provider_error"):
            await status.edit_text(
                "Yahoo Discovery non disponibile in questo momento. Nessun ticker è stato inventato."
            )
            return

        items = result.get("results") or []
        if not items:
            await status.edit_text(
                f"Nessun risultato restituito da Yahoo per «{search_text}». "
                "Prova il nome completo, il ticker o una categoria più specifica."
            )
            return

        context.user_data["yahoo_discovery_query"] = search_text
        context.user_data["yahoo_discovery_candidates"] = items
        context.user_data["yahoo_discovery_may_be_truncated"] = bool(
            result.get("may_be_truncated")
        )
        context.user_data["yahoo_discovery_retrieved_at"] = (
            result.get("retrieved_at_utc") or str(time.time())
        )
        context.user_data["yahoo_discovery_selected"] = set()
        context.user_data["yahoo_discovery_completed"] = set()
        context.user_data["yahoo_discovery_frames"] = {}

        await status.edit_text(
            f"Discovery completata: {len(items)} listing. "
            "Nessun OHLCV è stato scaricato. Seleziona uno strumento."
        )
        await _show_page(update.effective_message, context, 0, edit=False)

    except Exception as exc:
        log.exception("Yahoo Discovery fallita")
        await status.edit_text(
            f"Discovery non completata ({type(exc).__name__}: {str(exc)[:220]})."
        )

async def discovery_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return

    await query.answer()

    if not _private(update):
        await query.edit_message_text("La Discovery è disponibile in chat privata.")
        return

    data = (query.data or "").split(":")
    if len(data) != 3 or data[0] != "yd":
        return

    action = data[1]
    try:
        value = int(data[2])
    except ValueError:
        await query.edit_message_text(
            "Selezione non valida. Avvia una nuova ricerca con /cerca."
        )
        return

    items = context.user_data.get("yahoo_discovery_candidates") or []

    if action == "p":
        await _show_page(query.message, context, value, edit=True)
        return

    if action != "s" or value < 0 or value >= len(items):
        await query.edit_message_text(
            "Risultati non più disponibili. Ripeti la ricerca con /cerca."
        )
        return

    item = items[value]
    symbol = str(item.get("symbol") or "").strip()
    if not symbol:
        await query.message.reply_text("Yahoo non ha fornito un simbolo selezionabile.")
        return

    retrieved_at = context.user_data.get("yahoo_discovery_retrieved_at") or ""
    selection_key = f"{retrieved_at}:{symbol}"

    completed = context.user_data.setdefault("yahoo_discovery_completed", set())
    selected = context.user_data.setdefault("yahoo_discovery_selected", set())
    frames = context.user_data.setdefault("yahoo_discovery_frames", {})

    if selection_key in completed:
        await query.message.reply_text(
            f"{symbol}: nessun secondo download M5; selezione già completata."
        )
        return

    lock = _SELECTION_LOCKS.setdefault(selection_key, asyncio.Lock())

    async with lock:
        if selection_key in completed:
            await query.message.reply_text(
                f"{symbol}: nessun secondo download M5; selezione già completata."
            )
            return

        if selection_key in selected:
            await query.message.reply_text(f"{symbol}: elaborazione già in corso.")
            return

        selected.add(selection_key)
        await query.edit_message_text(
            f"⏳ Listing selezionato: {symbol}\n"
            "Acquisizione del solo dataset M5 selezionato…"
        )

        try:
            if selection_key not in frames:
                client = YahooFinanceClient()
                frame = await asyncio.to_thread(client.fetch, symbol)
                # Conservazione immediata: nessun secondo fetch in caso di errore RDX.
                frames[selection_key] = frame

            frame = frames[selection_key]

            rdx_artifacts = await asyncio.to_thread(
                analyze,
                symbol,
                frame,
                item.get("display_name") or symbol, None, True,
            )

            if not isinstance(rdx_artifacts, dict):
                raise TypeError("rdx_result_not_dictionary")

            report = rdx_artifacts.get("report")
            if not report:
                report = "\n".join([
                    f"Direzione: {rdx_artifacts.get('direction', 'N/D')}",
                    f"Stato: {rdx_artifacts.get('status', 'N/D')}",
                    f"Prezzo: {rdx_artifacts.get('price', 'N/D')}",
                    f"RSI 14: {rdx_artifacts.get('rsi14', 'N/D')}",
                    f"MACD: {rdx_artifacts.get('macd', 'N/D')}",
                    f"ATR 14: {rdx_artifacts.get('atr14', 'N/D')}",
                    f"Volume ratio: {rdx_artifacts.get('volume_ratio', 'N/D')}",
                    f"Breakout: {rdx_artifacts.get('breakout', 'N/D')}",
                ])

            await _rdx_reply_text_in_chunks(query.message, "\n".join([
                f"📊 RDX STRATEGY PRO — {item.get('display_name') or symbol} ({symbol})",
                f"Yahoo: {item.get('exchange_display') or item.get('exchange') or 'venue n/d'}",
                "Timeframe: M5 · barre chiuse",
                "",
                str(report),
                "",
                "Analisi tecnica informativa; non costituisce un ordine automatico.",
            ]))

            pdf_path = rdx_artifacts.get("pdf_path")
            if not pdf_path:
                raise RuntimeError("PDF RDX non prodotto.")
            with open(pdf_path, "rb") as report_file:
                await query.message.reply_document(
                    document=report_file,
                    filename=Path(pdf_path).name,
                    caption=f"RDX Strategy Pro · {symbol} · M5 · Report completo",
                )

            completed.add(selection_key)

        except Exception as exc:
            log.exception("Ciclo RDX Telegram fallito per %s", symbol)
            selected.discard(selection_key)
            await query.message.reply_text(
                f"{symbol}: elaborazione/invio non completato "
                f"({type(exc).__name__}: {str(exc)[:260]}). "
                "Il dataset acquisito resta in memoria per un eventuale nuovo tentativo."
            )

def register_discovery_handlers(application):
    application.add_handler(CommandHandler("cerca", discovery_command))
    application.add_handler(CallbackQueryHandler(discovery_callback, pattern=r"^yd:"))


async def _rdx_reply_text_in_chunks(message, *args, **kwargs):
    """Invia il rapporto RDX in blocchi Telegram sequenziali."""

    if not args or not isinstance(args[0], str):
        raise TypeError("Testo del rapporto non valido.")

    text = args[0]
    limit = 3500
    chunks = []

    while text:
        used = 0
        index = 0

        # Telegram conta anche le unità UTF-16.
        for char in text:
            units = len(char.encode("utf-16-le")) // 2
            if used + units > limit:
                break
            used += units
            index += 1

        if index == 0:
            raise ValueError("Impossibile dividere il messaggio.")

        if index < len(text):
            window = text[:index]
            cut = window.rfind("\n")

            if cut >= index // 2:
                cut += 1
            else:
                cut = window.rfind(" ")
                if cut >= index // 2:
                    cut += 1
                else:
                    cut = index
        else:
            cut = index

        chunks.append(text[:cut])
        text = text[cut:]

    for chunk in chunks:
        await message.reply_text(chunk, *args[1:], **kwargs)

