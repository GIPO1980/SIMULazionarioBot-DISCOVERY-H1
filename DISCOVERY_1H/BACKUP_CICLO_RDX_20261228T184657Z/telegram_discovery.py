"""Telegram-native Yahoo discovery: search -> paginated candidates -> explicit M5 selection.

No market-data download happens during discovery. Only a user's explicit inline-button
selection invokes the existing Yahoo M5 quality-gated scanner.
"""
from __future__ import annotations

import asyncio
import logging
import time
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import CommandHandler, CallbackQueryHandler, ContextTypes

from crypto_shadow.discovery import YahooDiscovery
from crypto_shadow.monitor import YahooFinanceClient, analyze

log = logging.getLogger(__name__)
_PAGE_SIZE = 8
_SEARCH_LOCK = asyncio.Lock()
_LAST_SEARCH: dict[int, float] = {}
_MIN_SEARCH_INTERVAL = 2.0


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
    ]
    if item.get("classification_reason"):
        fields.append(f"Classificazione: {item['classification_reason']}")
    if item.get("query_correction"):
        correction = item["query_correction"]
        fields.append(f"Possibile correzione: {correction.get('original')} -> {correction.get('suggested')} (da confermare)")
    if item.get("requested_categories"):
        fields.append("Categoria richiesta: " + ", ".join(item["requested_categories"]))
        fields.append("Corrispondenza categoria: " + ("sì" if item.get("category_match") else "non verificata"))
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
        "Scegli il listing esatto. La ricerca non scarica barre M5 e non invia notifiche.",
        "",
    ]
    lines.extend(_candidate_text(item, start + i + 1) for i, item in enumerate(subset))
    if context.user_data.get("yahoo_discovery_may_be_truncated"):
        lines += ["", "⚠️ Yahoo potrebbe aver raggiunto il limite risultati: prova una query più specifica."]
    lines += ["", "La selezione avvia una sola acquisizione OHLCV M5 del simbolo Yahoo scelto."]
    markup = _keyboard(items, page)
    if edit:
        await message.edit_text("\n\n".join(lines), reply_markup=markup)
    else:
        await message.reply_text("\n\n".join(lines), reply_markup=markup)


async def discovery_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _private(update):
        await update.effective_message.reply_text("Per usare la Discovery, apri una chat privata con il bot.")
        return
    query = " ".join(context.args or []).strip()
    if not query:
        await update.effective_message.reply_text(
            "Uso: /cerca nome, ticker o categoria\n"
            "Esempi: /cerca Stellantis · /cerca oro · /cerca ETF World · /cerca futures rame\n"
            "Yahoo restituisce i risultati disponibili; scegli il listing esatto dai pulsanti."
        )
        return
    if len(query) > 160:
        await update.effective_message.reply_text("Query troppo lunga: massimo 160 caratteri.")
        return
    user_id = update.effective_user.id
    now = time.monotonic()
    if now - _LAST_SEARCH.get(user_id, 0.0) < _MIN_SEARCH_INTERVAL:
        await update.effective_message.reply_text("Attendi un momento prima di avviare un'altra ricerca Yahoo.")
        return
    _LAST_SEARCH[user_id] = now
    context.user_data["yahoo_discovery_selected"] = set()
    status = await update.effective_message.reply_text("⏳ Ricerca Yahoo on-demand… nessuna barra M5 viene scaricata.")
    try:
        async with _SEARCH_LOCK:
            result = await asyncio.to_thread(YahooDiscovery().search, query)
        if result.get("provider_error"):
            await status.edit_text("Yahoo Discovery non disponibile in questo momento. Nessun ticker è stato inventato.")
            return
        items = result.get("results") or []
        context.user_data["yahoo_discovery_query"] = query
        context.user_data["yahoo_discovery_candidates"] = items
        context.user_data["yahoo_discovery_may_be_truncated"] = bool(result.get("may_be_truncated"))
        context.user_data["yahoo_discovery_retrieved_at"] = result.get("retrieved_at_utc")
        if not items:
            await status.edit_text(
                f"Nessun risultato restituito da Yahoo per «{query}». "
                "Prova il nome completo, il ticker o una categoria più specifica."
            )
            return
        await status.delete()
        await _show_page(update.effective_message, context, 0, edit=False)
    except Exception as exc:
        log.exception("Telegram Yahoo discovery failed")
        await status.edit_text(f"Discovery non completata ({type(exc).__name__}). Nessuna acquisizione M5 avviata.")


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
        await query.edit_message_text("Selezione non valida. Avvia una nuova ricerca con /cerca.")
        return
    items = context.user_data.get("yahoo_discovery_candidates") or []
    if action == "p":
        await _show_page(query.message, context, value, edit=True)
        return
    if action != "s" or value < 0 or value >= len(items):
        await query.edit_message_text("Risultati non più disponibili. Ripeti la ricerca con /cerca.")
        return

    item = items[value]
    symbol = str(item.get("symbol") or "").strip()
    if not symbol:
        await query.edit_message_text("Yahoo non ha fornito un simbolo selezionabile. Nessuna scansione avviata.")
        return
    selection_key = f"{context.user_data.get('yahoo_discovery_retrieved_at') or ''}:{symbol}"
    selected = context.user_data.setdefault("yahoo_discovery_selected", set())
    if selection_key in selected:
        await query.message.reply_text(f"{symbol}: questa selezione è già stata avviata per la ricerca corrente; nessun secondo download M5 eseguito.")
        return
    selected.add(selection_key)
    await query.edit_message_text(
        f"⏳ Listing selezionato esplicitamente: {symbol}\n"
        "Acquisizione unica OHLCV M5 e controlli qualità in corso. La ricerca precedente non aveva scaricato barre."
    )
    try:
        frame = await asyncio.to_thread(YahooFinanceClient().fetch, symbol)
        report = await asyncio.to_thread(analyze, symbol, frame, item.get("display_name") or symbol)
        # RDX usa lo stesso dataframe M5 appena acquisito: nessun secondo fetch.
        rdx_artifacts = None
        rdx_error = None
        try:
            from rdx_strategy_pro import build_rdx_artifacts
            rdx_artifacts = await asyncio.to_thread(
                build_rdx_artifacts, symbol, frame,
                item.get("display_name") or symbol, None, True,
            )
        except Exception as rdx_exc:
            rdx_error = type(rdx_exc).__name__
            log.exception("RDX Strategy Pro failed for selected listing %s", symbol)

        votes = report["votes"]
        pairs = votes["pairs"]
        lines = [
            f"📊 {report['label']} — {symbol}",
            f"Yahoo: {item.get('exchange_display') or item.get('exchange') or 'venue n/d'} · {item.get('category') or 'categoria n/d'} · {item.get('currency') or 'valuta n/d'}",
            "Timeframe: M5 · solo barre chiuse · quality gate superato",
            f"Ultima candela UTC: {report['candle_open_utc']}",
            f"Direzione EMA: {report['status']} ({votes['long']}/3 LONG · {votes['short']}/3 SHORT)",
            "EMA: " + " · ".join(f"{key} {value['vote']} / {value['cross']}" for key, value in pairs.items()),
            f"Prezzo: {report['price']:.6g} · RSI14: {report['rsi14']:.1f} · MACD: {report['macd']:.6g}",
            f"ATR14: {report['atr14']:.6g} · Volume relativo: x{report['volume_ratio']:.2f}",
            f"Supporto: {report['breakout']['support']:.6g} · Resistenza: {report['breakout']['resistance']:.6g}",
        ]
        if report.get("warnings"):
            lines.append("Avvertenze: " + ", ".join(report["warnings"]))
        if rdx_artifacts:
            lines.extend(["", "--- RDX STRATEGY PRO ---", rdx_artifacts["report"]])
        elif rdx_error:
            lines.append(f"RDX non disponibile per questo risultato ({rdx_error}); analisi Discovery originale conservata.")
        lines += [
            "",
            "Analisi tecnica informativa, non ordine automatico né garanzia di risultato.",
            "Nessuna notifica automatica è stata inviata.",
        ]
        await query.message.reply_text("\n".join(lines))
        if rdx_artifacts:
            try:
                with open(rdx_artifacts["png_path"], "rb") as chart_file:
                    await query.message.reply_photo(
                        photo=chart_file,
                        caption=f"RDX Strategy Pro · {symbol} · M5 · barre chiuse",
                    )
            except Exception as photo_exc:
                log.exception("RDX PNG Telegram delivery failed for %s", symbol)
                await query.message.reply_text(
                    f"PNG RDX creato in Download Android ma invio Telegram non riuscito ({type(photo_exc).__name__})."
                )
    except Exception as exc:
        log.info("Selected Yahoo listing %s failed M5 quality/availability: %s", symbol, type(exc).__name__)
        await query.message.reply_text(
            f"{symbol}: M5 non disponibile o controlli qualità non superati ({type(exc).__name__}). "
            "Lo strumento resta visibile come risultato Discovery, ma non è analizzabile adesso. "
            "Nessun dato è stato inventato."
        )


def register_discovery_handlers(application):
    application.add_handler(CommandHandler("cerca", discovery_command))
    application.add_handler(CallbackQueryHandler(discovery_callback, pattern=r"^yd:"))
