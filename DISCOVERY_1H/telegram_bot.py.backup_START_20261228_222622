"""Telegram webhook application for Render Free Web Service. No portfolio or trading history."""
import os, logging, asyncio, re, difflib
from telegram.error import BadRequest
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters
from technical_analysis import analyze
from news_catalysts import get_catalysts
from projections import make_projections
from price_status import build_price_status, format_price_status
from video_disclaimer import video_cmd

logging.basicConfig(level=logging.INFO)
_TOP_CHAT_RUNNING=set()
_TOP_GLOBAL_RUNNING=False
_TOP_UPDATE_IDS=set()
_TOP_GUARD=asyncio.Lock()
# Avoid leaking Telegram bot token from httpx request URLs into platform logs.
logging.getLogger("httpx").setLevel(logging.WARNING)
COMMON_TICKERS=["NVDA","AAPL","MSFT","AMZN","GOOGL","META","TSLA","AMD","AVGO","PLTR","NFLX","INTC","SPY","QQQ","ENI.MI","ENEL.MI","ISP.MI","UCG.MI","STLAM.MI","RACE.MI","TTE.PA","ASML.AS"]
def ticker_suggestions(raw):
    clean=re.sub(r"[^A-Z0-9.^=_-]","",raw.upper())
    if not clean:return "Esempi: NVDA, AAPL, ENI.MI, ENEL.MI."
    matches=difflib.get_close_matches(clean,COMMON_TICKERS,n=4,cutoff=0.45)
    if clean.isalpha() and len(clean)<=5 and not clean.endswith(".MI"):
        matches += [clean+".MI"] if clean+".MI" in COMMON_TICKERS else []
    matches=list(dict.fromkeys(matches))
    return ("Ticker forse intendevi: "+", ".join(matches)+"? " if matches else "Ticker non abbinato con certezza. ")+"Invia /analisi TICKER (es. NVDA o ENI.MI); per titoli italiani usa spesso il suffisso .MI. Controlla il simbolo prima di procedere."
TOKEN=os.getenv("TELEGRAM_BOT_TOKEN","").strip()
if not TOKEN: raise RuntimeError("Set the TELEGRAM_BOT_TOKEN secret in Render environment.")

async def send_text_in_chunks(message, text, limit=3000, parse_mode="Markdown", disable_web_page_preview=True):
    """Telegram rejects text over 4096 chars; keep margin for Markdown entity parsing."""
    chunks=[]; current=""
    for line in text.splitlines():
        if len(line)>limit:
            if current: chunks.append(current); current=""
            for i in range(0,len(line),limit): chunks.append(line[i:i+limit])
            continue
        candidate=(current+"\n" if current else "")+line
        if len(candidate)>limit:
            chunks.append(current); current=line
        else: current=candidate
    if current: chunks.append(current)
    if not chunks: chunks=["Nessun contenuto disponibile."]
    # External headlines may contain unescaped Markdown. Retry in plain text on parse errors.
    try:
        await message.edit_text(chunks[0],parse_mode=parse_mode,disable_web_page_preview=disable_web_page_preview)
    except BadRequest:
        await message.edit_text(chunks[0],parse_mode=None,disable_web_page_preview=disable_web_page_preview)
        parse_mode=None
    for chunk in chunks[1:]:
        try:
            await message.reply_text(chunk,parse_mode=parse_mode,disable_web_page_preview=disable_web_page_preview)
        except BadRequest:
            await message.reply_text(chunk,parse_mode=None,disable_web_page_preview=disable_web_page_preview)


async def _track_usage(command, ticker=None):
    """Best-effort aggregate telemetry; never write production usage from test bot."""
    if os.getenv("SIMULAZIONARIO_TEST_MODE") == "1":
        return
    try:
        from top_registry import record_usage
        await asyncio.to_thread(record_usage, command, ticker)
    except Exception as exc:
        logging.warning("Aggregate usage counter unavailable: %s",type(exc).__name__)

async def mioid_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    if not update.effective_chat or update.effective_chat.type!="private":
        await update.effective_message.reply_text("Usa /mioid in chat privata con il bot.")
        return
    user=update.effective_user
    await update.effective_message.reply_text(
        f"Il tuo ID Telegram numerico è: {user.id if user else 'non disponibile'}. "
        "Non condividerlo pubblicamente; serve solo per configurare TELEGRAM_ADMIN_IDS su Render."
    )

async def radar_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    user=update.effective_user
    allowed={x.strip() for x in os.getenv("TELEGRAM_ADMIN_IDS","").split(",") if x.strip()}
    if not user or str(user.id) not in allowed:
        await update.effective_message.reply_text("Comando non disponibile.")
        return
    if not update.effective_chat or update.effective_chat.type!="private":
        await update.effective_message.reply_text("Per sicurezza usa questo comando in chat privata con il bot.")
        return
    msg=await update.effective_message.reply_text("⏳ Lettura delle statistiche aggregate…")
    try:
        from top_registry import usage_report,format_usage_report
        report=await asyncio.to_thread(usage_report,30,5,12)
        await msg.edit_text(format_usage_report(report))
    except Exception as exc:
        logging.warning("Private aggregate usage report unavailable: %s",type(exc).__name__)
        await msg.edit_text("Statistiche non disponibili: verifica TOP_REGISTRY_TOKEN e i permessi GitHub.")

async def topstats_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    user=update.effective_user
    allowed={x.strip() for x in os.getenv("TELEGRAM_ADMIN_IDS","").split(",") if x.strip()}
    if not user or str(user.id) not in allowed:
        await update.effective_message.reply_text("Comando non disponibile.")
        return
    if not update.effective_chat or update.effective_chat.type!="private":
        await update.effective_message.reply_text("Per sicurezza usa questo comando in chat privata con il bot.")
        return
    msg=await update.effective_message.reply_text("⏳ Calcolo dei risultati storici TOP…")
    try:
        from top_registry import top_performance_report,format_top_performance_report
        report=await asyncio.to_thread(top_performance_report,90)
        await send_text_in_chunks(msg,format_top_performance_report(report),limit=3000,parse_mode=None)
    except Exception as exc:
        logging.warning("TOP performance report unavailable: %s",type(exc).__name__)
        await msg.edit_text("Registro TOP non leggibile: verifica TOP_REGISTRY_TOKEN e i permessi GitHub.")

async def megacheck_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    user=update.effective_user
    allowed={x.strip() for x in os.getenv("TELEGRAM_ADMIN_IDS","").split(",") if x.strip()}
    if not user or str(user.id) not in allowed:
        await update.effective_message.reply_text("Comando non disponibile.")
        return
    if not update.effective_chat or update.effective_chat.type!="private":
        await update.effective_message.reply_text("Per sicurezza usa /megacheck in chat privata.")
        return
    msg=await update.effective_message.reply_text("⏳ Audit MEGA in sola lettura: verifica configurazione, percorsi e SHA-256…")
    try:
        from mega_archive_audit import audit_mega_readonly,format_mega_audit
        report=await asyncio.to_thread(audit_mega_readonly)
        summary=report.get("hash_summary",{})
        path_summary=[
            {"path":item.get("path"),"readable":item.get("readable"),"files":item.get("files",0)}
            for item in report.get("paths",[])
        ]
        logging.info(
            "MEGA_READONLY_AUDIT status=%s paths=%s hash_summary=%s",
            report.get("status"),path_summary,summary,
        )
        await send_text_in_chunks(msg,format_mega_audit(report),limit=3000,parse_mode=None)
    except Exception as exc:
        logging.warning("MEGA read-only audit failed: %s",type(exc).__name__)
        await msg.edit_text(
            "Audit MEGA non completato: "+type(exc).__name__+
            ". Nessun oggetto remoto è stato modificato."
        )


async def direction_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    direction = (update.effective_message.text or "").split()[0].split("@")[0].lstrip("/").upper()
    if direction not in ("LONG", "SHORT"):
        await update.effective_message.reply_text("Usa /LONG oppure /Short.")
        return
    await _track_usage(direction.lower())
    msg = await update.effective_message.reply_text(f"⏳ Screening {direction} Italia + USA in corso. Analisi dei dati disponibili…")
    try:
        from directional_screener import screen, format_report
        candidates = await asyncio.to_thread(screen, direction, 5)
        await send_text_in_chunks(msg, format_report(direction, candidates)+(await _context_note()), limit=3000, parse_mode=None)
    except Exception:
        logging.exception("directional screener failed")
        await msg.edit_text("Screening non completato: feed non disponibili o errore tecnico. Nessun candidato inventato.")


async def gap_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    await _track_usage("gap")
    msg=await update.effective_message.reply_text("⏳ Ricerca gap up/down e livelli ancora aperti su Italia, Mid Cap e USA…")
    charts=[]
    try:
        from gap_scanner import scan,format_report,plot_gap_chart,cleanup_chart,_gap_operational_note
        items=await asyncio.to_thread(scan,20)
        await send_text_in_chunks(msg,format_report(items),limit=3000,parse_mode=None)
        # One Telegram photo per ticker: never merge different instruments in one PNG.
        for item in items:
            chart=None
            try:
                chart=await asyncio.to_thread(plot_gap_chart,[item])
                if not chart:
                    continue
                caption=(f"{item['symbol']} · GAP {item['gap_side']} {item['gap_pct']:+.2f}%\n"
                         f"{_gap_operational_note(item)}")
                with open(chart,"rb") as photo:
                    await update.effective_chat.send_photo(photo=photo,caption=caption[:1024])
            except Exception as chart_exc:
                logging.warning("GAP PNG unavailable for %s: %s",item.get("symbol","?"),type(chart_exc).__name__)
            finally:
                if chart:
                    cleanup_chart(chart)
    except Exception:
        logging.exception("gap scan failed")
        await msg.edit_text("Scansione GAP non completata: feed insufficienti o errore tecnico. Nessun gap o prezzo viene inventato.")
async def _send_trend_charts(chat, items):
    """Send one branded PNG for every formation, partial break, or confirmed break."""
    from trend_chart import plot_trend_chart, cleanup_chart

    for item in items or []:
        chart = None
        try:
            chart = await asyncio.to_thread(plot_trend_chart, item)
            if not chart:
                logging.warning("Trend chart skipped for %s: closed OHLCV candles unavailable", item.get("symbol", "?"))
                continue
            phase = (
                "BREAKOUT CONFERMATO" if item.get("confirmed")
                else "PRE-BREAKOUT — DA CONFERMARE" if item.get("prebreak")
                else "ROTTURA PARZIALE — DA CONFERMARE"
            )
            with open(chart, "rb") as photo:
                await chat.send_photo(
                    photo=photo,
                    caption=f"{item.get('symbol', '?')} · {item.get('side', '?')} · {phase}"[:1024],
                )
        except Exception as chart_exc:
            logging.warning(
                "Trend PNG unavailable for %s: %s",
                item.get("symbol", "?"), type(chart_exc).__name__,
            )
        finally:
            if chart:
                cleanup_chart(chart)


async def trend_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    args=[str(x).upper() for x in (context.args or [])]
    usa_only=any(x in {"US","USA"} for x in args)
    premium_only="PREMIUM" in args
    sides=[x for x in args if x in {"LONG","SHORT"}]
    unknown=[x for x in args if x not in {"US","USA","PREMIUM","LONG","SHORT"}]
    if unknown or len(sides)>1 or (usa_only and premium_only):
        await update.effective_message.reply_text("Uso: /trend [PREMIUM|USA] [LONG|SHORT]. Esempi: /trend, /trend PREMIUM, /trend USA, /trend SHORT.")
        return
    side_arg=sides[0] if sides else "ALL"
    await _track_usage("trend")
    if usa_only or premium_only:
        market="USA" if usa_only else "PREMIUM"
        label="azioni USA" if usa_only else "universo PREMIUM"
        msg=await update.effective_message.reply_text(f"⏳ Scansione trendline su {label} in corso…")
        try:
            from trend_scanner import scan,format_report,premium_universe
            symbols=premium_universe() if premium_only else None
            if premium_only and not symbols:
                await msg.edit_text("⚠️ Catalogo PREMIUM non leggibile: scansione interrotta senza restringere o inventare l'universo.")
                return
            items=await asyncio.to_thread(scan,60,market,side_arg,symbols)
            chart_items=items
            if premium_only:
                from trend_scanner import scan_premium_recent_breakouts,_select_scan_results
                recent=await asyncio.to_thread(scan_premium_recent_breakouts,30,side_arg)
                # The Daily-cross pass supplements, rather than replaces, the
                # main scan: partial breaks must remain visible even when
                # another PREMIUM ticker already produced a formation/result.
                chart_items=_select_scan_results(items+recent,max_results=60,side=side_arg)
                report=format_report(chart_items,market=market)
                if not chart_items:
                    report += "\n\nNessuna rottura recente verificata nell'universo PREMIUM."
            else:
                report=format_report(items,market=market)
            await send_text_in_chunks(msg,report,limit=3000,parse_mode=None)
            await _send_trend_charts(update.effective_chat,chart_items)
        except Exception:
            logging.exception("focused trend scan failed")
            await msg.edit_text("⚠️ Scansione trendline non completata. Nessun segnale o prezzo inventato.")
        return

    # Default: deliver PREMIUM results progressively, then scan everything else.
    from trend_scanner import (
        scan,format_report,premium_universe,configured_universe,
        scan_recent_breakouts,format_recent_breakouts,
    )
    msg=await update.effective_message.reply_text("⏳ /TREND: avvio il passaggio prioritario PREMIUM; invierò risultati progressivi prima dell'integrazione…")
    try:
        premium_symbols=premium_universe()
        if not premium_symbols:
            await msg.edit_text("⚠️ Catalogo PREMIUM non leggibile: scansione interrotta per non saltare strumenti.")
            return
        all_symbols=configured_universe()
        premium_set=set(premium_symbols)
        supplementary=[symbol for symbol in all_symbols if symbol not in premium_set]
        batch_size=3
        premium_results=[]
        total_premium = (len(premium_symbols) + batch_size - 1) // batch_size
        for offset in range(0, len(premium_symbols), batch_size):
            batch = premium_symbols[offset:offset + batch_size]
            items = await asyncio.to_thread(scan, 60, "ALL", side_arg, batch)
            premium_results.extend(items)
            tranche = offset // batch_size + 1
            progress = await update.effective_message.reply_text(
                f"🏆 PREMIUM: tranche {tranche}/{total_premium} completata."
            )
            # Empty scan batches are intentionally silent: no per-ticker NO TRADE
            # rows or duplicate empty reports. Explicit /analisi TICKER stays detailed.
            if items:
                await send_text_in_chunks(
                    progress, format_report(items, market="ALL"), limit=3000, parse_mode=None
                )
                await _send_trend_charts(update.effective_chat, items)

        # If the ordinary PREMIUM scan is empty, do not return an empty universe:
        # check the complete PREMIUM catalog for recent, intraday-confirmed breaks.
        if not premium_results:
            recent_premium = await asyncio.to_thread(
                scan_recent_breakouts, 30, "ALL", side_arg, premium_symbols
            )
            if recent_premium:
                fallback_msg = await update.effective_message.reply_text(
                    "📈 /TREND PREMIUM — nessuna formazione attuale; ecco le rotture recenti verificate."
                )
                await send_text_in_chunks(
                    fallback_msg, format_recent_breakouts(recent_premium), limit=3000, parse_mode=None
                )
                await _send_trend_charts(update.effective_chat, recent_premium)
            else:
                await update.effective_message.reply_text(
                    "PREMIUM: nessuna formazione né rottura recente verificabile sui dati disponibili."
                )

        # The rest of the configured market is scanned only after the PREMIUM pass.
        other_results = []
        if supplementary:
            await update.effective_message.reply_text(
                "⏳ PASSAGGIO 2/2 — scansione integrativa degli strumenti non PREMIUM e delle materie prime…"
            )
            total_supplementary = (len(supplementary) + batch_size - 1) // batch_size
            for offset in range(0, len(supplementary), batch_size):
                batch = supplementary[offset:offset + batch_size]
                items = await asyncio.to_thread(scan, 60, "ALL", side_arg, batch)
                other_results.extend(items)
                tranche = offset // batch_size + 1
                progress = await update.effective_message.reply_text(
                    f"🔎 INTEGRAZIONE: tranche {tranche}/{total_supplementary} completata."
                )
                if items:
                    await send_text_in_chunks(
                        progress, format_report(items, market="ALL"), limit=3000, parse_mode=None
                    )
                    await _send_trend_charts(update.effective_chat, items)

        # Run the intraday recross check only on names that actually broke a line.
        candidate_symbols = list(dict.fromkeys(
            x["symbol"] for x in premium_results + other_results if x.get("fresh_break")
        ))
        if candidate_symbols:
            recent = await asyncio.to_thread(
                scan_recent_breakouts, 30, "ALL", side_arg, candidate_symbols
            )
            if recent:
                recent_text = format_recent_breakouts(recent)
                recent_msg = await update.effective_message.reply_text(
                    "🚨 Verifica intraday delle rotture recenti."
                )
                await send_text_in_chunks(recent_msg, recent_text, limit=3000, parse_mode=None)
                await _send_trend_charts(update.effective_chat, recent)

        await update.effective_message.reply_text(
            "✅ /TREND completato: passaggio PREMIUM e integrazione terminati."
        )
    except Exception as exc:
        logging.exception("two-pass trend scan failed")
        await update.effective_message.reply_text(
            f"⚠️ Scansione interrotta ({type(exc).__name__}). I risultati già inviati restano validi; "
            "la tranche non completata non viene presentata come verificata."
        )


async def fractal_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    ticker=context.args[0].upper() if context.args else None
    await _track_usage("frattale",ticker)
    msg=await update.effective_message.reply_text("⏳ Ricerca analogie frattali su storico e timeframe…")
    try:
        from fractal_scanner import scan_fractals
        results=await asyncio.to_thread(scan_fractals,5,ticker)
        if not results:
            await msg.edit_text("Nessun pattern storico con similarità sufficiente (soglia 72%) sui dati disponibili. Non forzo analogie né target.")
            return
        rows=["🧩 *FRATTALE — analogie storiche, non previsione*"]
        for r in results:
            ctx=" · ".join(f"{tf} {v:+.2f}%" for tf,v in r["context"].items()) or "timeframe intraday n/d"
            aligned="coerente" if r["context_aligned"] else "discordante/non confermato"
            rows += ["",f"*{r['symbol']}* | pattern {r['similarity']:.0%}",
              f"Prezzo {r['price']:.3f} → obiettivo analogico {r['target']:.3f} ({r['target_pct']:+.1f}%) in ~{r['forward']} sedute, se il pattern si replica",
              f"Movimento storico confrontato: terminato {r['source_date']} | direzione analogica {r['direction']}",
              f"Controllo breve: {ctx} — {aligned}",
              "Target condizionale; invalidazione se la struttura corrente diverge dal pattern. Fonte del pattern: storico Yahoo Finance del ticker, non un titolo esterno."]
        rows.append(await _context_note())
        await send_text_in_chunks(msg,"\n".join(rows),limit=3000,parse_mode="Markdown")
        for r in results:
            with open(r["chart"],"rb") as pf:
                await update.effective_chat.send_photo(photo=pf,caption=f"{r['symbol']} | analogia storica {r['similarity']:.0%} | target condizionale {r['target']:.3f}")
    except Exception:
        logging.exception("fractal scan failed")
        await msg.edit_text("Ricerca frattale non completata: storico insufficiente, feed limitato o errore tecnico. Nessun target inventato.")

async def fake_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    ticker=context.args[0].upper() if context.args else None
    await _track_usage("fake",ticker)
    msg=await update.effective_message.reply_text("⏳ /FAKE: controllo false rotture e rientri su candele 5m…")
    try:
        from fake_scanner import scan,read_archive,format_report
        live=await asyncio.to_thread(scan,15,ticker)
        archived=await asyncio.to_thread(read_archive,limit=15)
        if ticker:
            archived=[x for x in archived if str(x.get("symbol","")).upper()==ticker]
        await send_text_in_chunks(msg,format_report(live,archived),limit=3000,parse_mode=None)
    except Exception:
        logging.exception("fake scanner failed")
        await msg.edit_text("⚠️ /fake non completato: feed intraday non disponibile. Nessun fake inventato; riprova al prossimo ciclo.")

async def candles_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    await _track_usage("candele")
    started=__import__("time").monotonic()
    msg=await update.effective_message.reply_text("⏳ CANDELE: controllo prima 4h/60m, poi conferme 1h/5m/1m; filtro movimento minimo e preparo i PNG selezionati…")
    try:
        from candlestick_scanner import scan_candles,format_candles
        items=await asyncio.to_thread(scan_candles,5)
        elapsed=__import__("time").monotonic()-started
        report=format_candles(items)+f"\n\n⏱️ Elaborazione: {elapsed:.1f} secondi."
        await send_text_in_chunks(msg,report,limit=3000,parse_mode=None)
        for item in items:
            chart=item.get("chart")
            if not chart:continue
            try:
                with open(chart,"rb") as photo:
                    await update.effective_chat.send_photo(photo=photo,caption=f"◆ {item['evidence_score']}/100 · {item['evidence_label']} · {item['symbol']} {item['side']} · {item['patterns'][item['lead_tf']]['name']} ({item['lead_tf']})")
            except Exception as exc:
                logging.warning("Candlestick image send failed %s: %s",item.get("symbol"),type(exc).__name__)
    except Exception:
        logging.exception("candlestick scan failed")
        await msg.edit_text("CANDELE non completata: feed insufficienti o errore tecnico. Nessun livello o pattern inventato.")

async def indicator_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    command=(update.effective_message.text or "").split()[0].split("@")[0].lstrip("/").lower()
    if command == "cloud" and not context.args:
        await update.effective_message.reply_text("☁️ Per avviare CLOUD indica il ticker. Esempio: /cloud PRY.MI oppure /cloud SPY.")
        return
    ticker=context.args[0].strip().upper() if context.args else "SPY"
    if not ticker or len(context.args)>1:
        await update.effective_message.reply_text("Indica un solo ticker. Esempio: /cloud PRY.MI")
        return
    await _track_usage(command,ticker)
    msg=await update.effective_message.reply_text(f"⏳ Calcolo {command.upper()} per {ticker} e generazione PNG…")
    try:
        from indicator_scanners import cloud,bands
        report,path=await asyncio.to_thread(cloud if command=="cloud" else bands,ticker)
        await msg.edit_text(report)
        with open(path,"rb") as photo:
            await update.effective_chat.send_photo(photo=photo,caption=f"{command.upper()} · {ticker} · grafico indicatore (dati Yahoo, verificare timestamp/sessione)")
    except Exception as exc:
        logging.exception("%s indicator failed",command)
        await msg.edit_text(f"{command.upper()} non completato per {ticker}: feed insufficiente o errore {type(exc).__name__}. Nessun valore inventato.")

async def context_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("⏸️ /contesto è temporaneamente sospeso: stiamo riducendo le attività di raccolta e archiviazione dati.")
    return
    await _track_usage("contesto")
    msg=await update.effective_message.reply_text("⏳ Raccolta dati cross-asset e lettura dei feed pubblici ISPI/Scenari Economici/Reuters…")
    try:
        from context_scanner import collect_context,format_context
        data=await asyncio.to_thread(collect_context)
        report=format_context(data)
        # Network sources run concurrently and fail independently: one unavailable
        # Telegram preview must not hide the cross-asset report or other feeds.
        ispi_task=asyncio.to_thread(
            __import__("geopolitical_context").collect_geopolitical_context,12,5
        )
        news_task=asyncio.to_thread(
            __import__("market_news_context").collect_news_sources_context,10
        )
        ispi_result,news_result=await asyncio.gather(
            ispi_task,news_task,return_exceptions=True
        )
        if isinstance(ispi_result,Exception):
            logging.warning("ISPI public Telegram feed unavailable: %s",type(ispi_result).__name__)
            report+="\n\n🌐 GEOPOLITICA · ISPI\nFeed pubblico non raggiungibile o non interpretabile in questo ciclo. Nessuna sintesi geopolitica inventata."
        else:
            from geopolitical_context import format_geopolitical_context
            report+=format_geopolitical_context(ispi_result)
        if isinstance(news_result,Exception):
            logging.warning("Macro/news public feeds unavailable: %s",type(news_result).__name__)
            report+="\n\n📰 FONTI ECONOMICO-GEOPOLITICHE\nFeed aggiuntivi temporaneamente non disponibili; nessun contenuto inventato."
        else:
            from market_news_context import format_news_sources_context
            report+=format_news_sources_context(news_result)
        await send_text_in_chunks(msg,report,limit=3000,parse_mode=None)
    except Exception:
        logging.exception("cross-asset context unavailable")
        await msg.edit_text("Contesto cross-asset non disponibile in questo ciclo. Nessun valore di mercato viene stimato o inventato.")

async def _context_note():
    try:
        from context_scanner import collect_context
        data=await asyncio.to_thread(collect_context)
        groups=data["groups"]
        def get(g,n):
            x=groups.get(g,{}).get(n)
            return f"{n} {x['short']:+.2f}%" if x else f"{n} n/d"
        return f"\n\n🌍 Overlay cross-asset: {data['bias']} ({data['score']}/100) | "+", ".join([get("Asia","Nikkei 225"),get("Asia","Hang Seng"),get("Europa","DAX"),get("USA e futures","Nasdaq future"),get("Materie prime","Rame"),get("Materie prime","WTI")])+". Contesto indicativo, non segnale autonomo."
    except Exception:
        return "\n\n🌍 Overlay cross-asset non disponibile in questo ciclo."

async def top_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    global _TOP_GLOBAL_RUNNING
    chat_id=update.effective_chat.id if update.effective_chat else None
    update_id=update.update_id
    async with _TOP_GUARD:
        if update_id in _TOP_UPDATE_IDS:
            logging.warning("Duplicate Telegram update ignored: %s",update_id)
            return
        _TOP_UPDATE_IDS.add(update_id)
        if len(_TOP_UPDATE_IDS)>4096:
            _TOP_UPDATE_IDS.clear(); _TOP_UPDATE_IDS.add(update_id)
        if chat_id in _TOP_CHAT_RUNNING:
            await update.effective_message.reply_text("⏳ TOP TEN già in elaborazione in questa chat; non avvio un altro ciclo.")
            return
        # Render Free: serialize TOP globally, not only per chat, to bound peak RAM.
        if _TOP_GLOBAL_RUNNING:
            await update.effective_message.reply_text("⏳ TOP TEN già in elaborazione. Accoda la richiesta dopo il completamento per proteggere le risorse del servizio.")
            return
        _TOP_GLOBAL_RUNNING=True
        _TOP_CHAT_RUNNING.add(chat_id)
    logging.info("TOP accepted update_id=%s chat_id=%s",update_id,chat_id)
    msg=None
    try:
        # Acknowledge immediately: aggregate GitHub telemetry must never delay Telegram feedback.
        msg=await update.effective_message.reply_text("⏳ TOP TEN ricevuta. Avvio gli scanner; ti aggiorno appena disponibili i risultati…")
        asyncio.create_task(_track_usage("top"))
        started=__import__("time").monotonic()
        from top_scanner import run_top
        report,path=await asyncio.to_thread(run_top)
        header_count=report.count("🏆 TOP TEN")
        logging.info("TOP completed update_id=%s in %.1fs; chars=%d; report_headers=%d",
                     update_id,__import__("time").monotonic()-started,len(report),header_count)
        if header_count!=1:
            logging.error("TOP report integrity failure update_id=%s headers=%d",update_id,header_count)
            await msg.edit_text("TOP TEN interrotta: il report restituito non è univoco. Nessun risultato duplicato viene presentato come valido.")
            return
        await send_text_in_chunks(msg,report,limit=3000,parse_mode=None)
        if path:
            with open(path,"rb") as image:
                await update.effective_chat.send_photo(photo=image,caption="TOP TEN — dati osservati e proiezioni condizionali. La linea futura è uno scenario, non una previsione certa.")
    except Exception:
        logging.exception("TOP TEN failed")
        if msg: await msg.edit_text("TOP TEN non completata: feed insufficienti o errore tecnico. Nessun candidato/livello inventato.")
    finally:
        async with _TOP_GUARD:
            _TOP_CHAT_RUNNING.discard(chat_id)
            _TOP_GLOBAL_RUNNING=False

async def start(update:Update,context:ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Bot analisi multi-timeframe pronto. Usa /analisi TICKER (es. /analisi NVDA). Feed Yahoo Finance indicativo; niente ordini o portafoglio.\n\nPrivacy: per statistiche aggregate vengono registrati soltanto il comando, il ticker richiesto e il giorno. Non vengono salvati ID Telegram, username, chat o testo libero.")

async def help_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    text=("📚 *Comandi disponibili*\n"
          "/start — avvia il bot\n"
          "/help — elenco dei comandi\n"
          "/cerca QUERY — Discovery Yahoo libera; scegli il listing esatto e avvia una sola analisi M5\n"
          "/video — invia il master audiovisivo ufficiale integrale in 360p\n"

          "/contesto — indici Asia/Europa/USA, futures, materie prime, tassi, FX e settori\n"
          "/analisi TICKER — analisi tecnica multi-timeframe, trendline, livelli, news e scenario condizionale\n"
          "/analysis TICKER — alias inglese di /analisi\n"
          "/online TICKER [timeframe,...] — interrogazione temporanea per ticker fuori catalogo MSCYF/MEGA\n"
          "/news TICKER — notizie e catalizzatori\n"
          "/TOP — TOP TEN multi-scanner con overlay macro, tesi, target, invalidazione e PNG\n"
          "/LONG — screener dei setup rialzisti Italia/USA\n"
          "/SHORT — screener dei setup ribassisti Italia/USA\n"
          "/gap — gap up/down recenti ancora aperti e titoli vicini al riempimento, con PNG\n"
          "/trend — scansione delle trendline\n"
          "/CANDELE — pattern multi-timeframe e anatomia della candela\n"
          "/Cloud TICKER — Ichimoku: nuvola, livelli e distanze Tenkan/Kijun, scenario integrato e PNG\n"
          "/Bands TICKER — Bollinger + Keltner: larghezza, squeeze spiegato e PNG\n"
          "/frattale TICKER — analogie storiche e target condizionale\n"
          "/statoprezzi — copertura, ISIN, ultima sessione e freschezza delle quotazioni\n"
          "/megacheck — audit MEGA in sola lettura, riservato all’amministratore\n"
          "/fake [TICKER] — falsi breakout/rientri verificati su 5m, archivio e conferme condivise\n"\
          "/storico_eventi [CATEGORIA] [filtri] — riepilogo storico append-only di GAP, Ichimoku, breakout e pattern")
    await update.message.reply_text(text,parse_mode="Markdown")

async def storico_eventi_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    """Read-only aggregate view over the append-only scanner event registry."""
    try:
        from scanner_event_registry import build_report, format_report
        values = {}
        positional = []
        aliases = {
            "categoria": "category", "category": "category",
            "listino": "listing_category", "listing": "listing",
            "listing_category": "listing_category", "ticker": "ticker",
            "mercato": "market", "market": "market",
            "timeframe": "timeframe", "tf": "timeframe",
            "dal": "start", "da": "start", "start": "start",
            "al": "end", "end": "end",
        }
        for token in context.args or []:
            if "=" in token:
                key, value = token.split("=", 1)
                normalized = aliases.get(key.strip().lower())
                if not normalized or not value.strip():
                    await update.effective_message.reply_text(
                        "Filtro non valido. Usa categoria=GAP, listino=FTSE_MIB, "
                        "ticker=ENI.MI, mercato=MIL, timeframe=1D, dal=2026-01-01, al=2026-12-31."
                    )
                    return
                values[normalized] = value.strip()
            else:
                positional.append(token.strip())
        if positional:
            if len(positional) > 1 or "category" in values:
                await update.effective_message.reply_text(
                    "Uso: /storico_eventi [GAP|ICHIMOKU|BREAKOUT|PATTERN] "
                    "[listino=...] [ticker=...] [mercato=...] [timeframe=...] [dal=AAAA-MM-GG] [al=AAAA-MM-GG]"
                )
                return
            values["category"] = positional[0]
        for key in ("start", "end"):
            if key in values and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", values[key]):
                await update.effective_message.reply_text("Le date devono essere nel formato AAAA-MM-GG.")
                return
        report = await asyncio.to_thread(build_report, **values)
        await update.effective_message.reply_text(format_report(report), disable_web_page_preview=True)
    except Exception as exc:
        logging.exception("scanner event history report failed")
        await update.effective_message.reply_text(
            "Storico eventi non disponibile: archivio assente, incompleto o non integro. "
            "Nessuna riparazione automatica è stata eseguita."
        )


async def statoprezzi_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    try:
        report=await asyncio.to_thread(build_price_status)
        await update.effective_message.reply_text(format_price_status(report))
    except Exception as exc:
        logging.exception("statoprezzi failed")
        await update.effective_message.reply_text("Stato prezzi non leggibile: "+type(exc).__name__)

async def news_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("⏸️ /news è temporaneamente sospeso: il comando verrà riattivato dopo la verifica delle scritture e degli archivi dati.")
    return
    if not context.args:
        await update.message.reply_text("Uso: /news NVDA"); return
    ticker=context.args[0]
    await _track_usage("news",ticker)
    try:
        news=await get_catalysts(ticker,limit=5)
        note=await _context_note()  # fresh BNP snapshot on every /news request
        await send_text_in_chunks(update.message,news+note,parse_mode=None)
    except Exception:
        logging.exception("news failed")
        await update.message.reply_text(f"News/catalizzatori non recuperabili per {ticker.upper()}. Nessun evento viene inventato.")

async def analysis_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Uso: /analisi NVDA"); return
    ticker=context.args[0]
    await _track_usage("analisi",ticker)
    msg=await update.message.reply_text(f"⏳ Analisi multi-timeframe di {ticker.upper()} in corso. I dati possono richiedere alcuni secondi…")
    try:
        report,chart=await asyncio.to_thread(analyze,ticker)
        gap_item=None
        gap_check_ok=False
        try:
            from gap_scanner import analyze_symbol
            gap_item=await asyncio.to_thread(analyze_symbol,ticker)
            gap_check_ok=True
        except Exception as gap_exc:
            logging.warning("analysis gap overlay unavailable for %s: %s",ticker,type(gap_exc).__name__)
        side=report["side"]; marker="🟡" if side=="LONG" else "🔴" if side=="SHORT" else "⚪"
        lines=[f"{marker} *{side} — {report['symbol']}*",f"Prezzo riferimento: `{report['price']:.3f}`", "", "*Trend multi-timeframe*"]
        for tf in ["Weekly","Daily","4H","1H","1h","5m","1m"]:
            s=report["stats"][tf]; lines.append(f"• {tf}: {s.get('direction','n/d')}"+(f" | RSI {s['rsi']:.1f} | EMA20/50 {s['ema20']:.3f}/{s['ema50']:.3f} | orario {s['timestamp'][:16]} UTC" if s.get("ok") else f" — {s.get('why','dati assenti')}"))
        d=report["stats"].get("Daily",{})
        def fmt_volume(value):
            value=float(value or 0)
            if abs(value)>=1_000_000:
                return (f"{value/1_000_000:,.2f} Mln".replace(",", "X").replace(".", ",").replace("X", "."))
            if abs(value)>=1_000:
                return f"{value:,.0f}".replace(",", ".")
            return f"{value:.0f}"
        if d.get("ok"):
            ma=min([("EMA20",d["ema20"]),("EMA50",d["ema50"]),("SMA20",d["sma20"])],key=lambda x:abs(x[1]-d["price"]))
            lines += ["", "*Oscillatori Daily*", f"• RSI(14): {d['rsi']:.1f} — "+("zona alta" if d["rsi"]>=70 else "zona bassa" if d["rsi"]<=30 else "fascia intermedia"),
              f"• MACD {d['macd']:.4f} | Signal {d['macd_signal']:.4f} | Histogram {d['macd_hist']:.4f} — "+("momentum positivo" if d["macd_hist"]>0 else "momentum negativo"),
              f"• Stocastico(14): {d['stoch']:.1f} — "+("area alta" if d["stoch"]>=80 else "area bassa" if d["stoch"]<=20 else "area intermedia"),f"• ATR(14): {d['atr']:.3f}",
              "", "*Medie mobili*",f"• EMA20 {d['ema20']:.3f} | EMA50 {d['ema50']:.3f} | SMA20 {d['sma20']:.3f}",
              f"• *Media mobile più vicina: {ma[0]} {ma[1]:.3f}* — evidenziata in blu nel grafico (distanza {abs(ma[1]-d['price']):.3f})",
              f"• Volume {d['volume_ratio']:.2f}x media20 (media {fmt_volume(d['volume_avg'])}); "+("volume anomalo/alto: verificare conferma" if d["volume_ratio"]>=1.5 else "nessun picco evidente rispetto alla media"),
              f"• OBV: {d['divergence']}"]
        lines += [
          "", "*Indicatori spiegati in modo semplice*",
          f"• RSI {d.get('rsi',0):.1f}/100: confronta la forza delle salite e delle discese recenti; non è una previsione. Sopra 70 la spinta è stata forte, sotto 30 è stata debole.",
          f"• MACD: confronta due medie. Istogramma {d.get('macd_hist',0):.4f}, cioè {d.get('macd_hist',0)/max(abs(d.get('price',1)),1e-9)*100:+.2f}% del prezzo; positivo = spinta recente più forte, negativo = più debole.",
          f"• Stocastico {d.get('stoch',0):.1f}/100: indica dove si trova il prezzo nel suo intervallo recente; alto non significa discesa automatica.",
          f"• ATR {d.get('atr',0):.3f}, pari a {d.get('atr',0)/max(abs(d.get('price',1)),1e-9)*100:.2f}% del prezzo: misura quanto si muove di solito, non la direzione.",
          f"• Volume {d.get('volume_ratio',0):.2f}x la media ({fmt_volume(d.get('volume_avg',0))}): più scambi possono confermare una mossa, ma non la garantiscono.",
          "", "*Scenari con livelli numerici*",
          f"• Tenuta dei minimi: una chiusura sopra supporto {d.get('support',0):.3f} può favorire un tentativo verso resistenza {d.get('resistance',0):.3f}.",
          f"• Rientro: recuperare {d.get('support',0):.3f} riporta in gioco il livello {d.get('resistance',0):.3f}; sotto {d.get('support',0):.3f} la tenuta si indebolisce.",
          f"• Falso breakout: se supera resistenza {d.get('resistance',0):.3f} ma chiude di nuovo sotto {d.get('resistance',0):.3f}, la rottura può essere falsa.",
          "", "*Setup tecnico*", f"Trendline: {d.get('trendline','n/d')}", f"Supporto: `{d.get('support',0):.3f}` | Resistenza: `{d.get('resistance',0):.3f}`", f"Volume relativo: `{d.get('volume_ratio',0):.2f}x` | {d.get('divergence','n/d')}", "Fibonacci Daily (range recente):"]
        lines += [f"• {k}: `{v:.3f}`" for k,v in d.get("fib",{}).items()] or ["• Fibonacci non disponibile"]
        if gap_item:
            gap_label="GAP UP" if gap_item["gap_side"]=="UP" else "GAP DOWN"
            lines += ["", "*Gap aperto / possibile riempimento*",
                f"• {gap_label} {gap_item['gap_pct']:+.2f}% del {gap_item['gap_date'][:10]}",
                f"• Apertura: {gap_item['gap_open']:.3f} | livello di riempimento: {gap_item['fill_price']:.3f}",
                f"• Prezzo ultimo 1h chiuso: {gap_item['price']:.3f} | distanza dal riempimento: {gap_item['distance_pct']:.2f}%",
                f"• {gap_item['status']} — variazione recente 1h {gap_item['recent_change_pct']:+.2f}%",
                "• Il gap può restare aperto: non è un segnale automatico LONG/SHORT."]
        elif gap_check_ok:
            lines += ["", "*Gap aperto*", "Nessun gap recente ancora aperto o in avvicinamento al livello di riempimento."]
        else:
            lines += ["", "*Gap aperto*", "Verifica gap non disponibile per dati insufficienti; l'assenza di un risultato non significa che non esistano gap."]

        lines += ["", "*Piano condizionale*",f"Entry indicativa: `{report['entry']:.3f}`" if side!="NO TRADE" else "Entry: non definita (NO TRADE)",f"Invalidazione/Stop: `{report['stop']:.3f}`" if side!="NO TRADE" else "Stop: non operativo",f"Target: `{report['target']:.3f}`" if side!="NO TRADE" else "Target: non operativo",f"Rischio/Rendimento: `{report['rr']:.2f}`",f"Tempo target: {report['eta']}","",f"Qualità dati: {report['quality']} ({report['valid']}/6 timeframe confermati)",f"Fonte prezzi Daily: {report.get('source','n/d')}"]
        si=report.get("short_interest",{})
        lines += ["", await _context_note(), "", "*Short interest / rischio squeeze*"]
        if si.get("available"):
            lines += [
                f"• Fonte: {si.get('source')} | settlement: {si.get('settlement_date')}",
                f"• Posizioni short aggregate: {si.get('shares_short',0):,} azioni",
                f"• Variazione dall'ultimo report: {si.get('change_pct',0):+.2f}% ({si.get('change_shares',0):+,} azioni)",
                f"• Volume medio FINRA: {si.get('average_daily_volume',0):,} | Days-to-cover: {si.get('days_to_cover',0):.2f}",
                f"• *Valutazione prudenziale:* {si.get('squeeze_risk','n/d')}",
                "_Short interest FINRA è periodico e ritardato; non equivale a esposizione short netta totale, né il days-to-cover predice uno squeeze._"
            ]
        else:
            lines.append("FINRA short interest: dato non disponibile per questo ticker al momento. Nessuna stima inventata; rischio squeeze non valutabile dal feed.")
        pnc=report.get("consob_pnc",{})
        lines += ["", "*Posizioni Nette Corte CONSOB (Italia)*"]
        if pnc.get("available"):
            lines += [
                f"• PNC aggregate pubblicate: *{pnc.get('aggregate_pct',0):.2f}%* del capitale",
                f"• Detentori con posizione divulgata: {pnc.get('holders_count',0)} | ultimo dato: {pnc.get('latest_position_date','n/d')}",
                f"• Valutazione: {pnc.get('squeeze_risk','n/d')}",
                f"• Fonte: {pnc.get('source')} | generazione feed: {pnc.get('data_generation','n/d')}",
                "_Le PNC CONSOB sono posizioni nette per singolo detentore sopra soglia di disclosure; la somma pubblicata non rappresenta tutte le posizioni short del mercato e non predice uno squeeze._"
            ]
        else:
            lines.append("PNC CONSOB: non disponibili/non abbinate al ticker. Non interpretare l'assenza come zero posizioni corte.")
        if report["missing"]: lines.append("Timeframe di conferma mancanti: "+", ".join(report["missing"]))
        one=report["stats"].get("1m",{})
        lines.append("Timeframe 1m: "+(f"disponibile, trend {one.get('direction')} (solo timing, non conferma macro)" if one.get("ok") else "non disponibile/insufficiente; escluso dal calcolo del segnale"))
        if report["reason"]: lines.append("Motivo NO TRADE/avvertenza: "+"; ".join(report["reason"]))
        if report.get("wyckoff"): lines += ["", *report["wyckoff"]]
        if side=="NO TRADE": lines.append("ETA non stimabile: non c'è scenario confermato; attendere allineamento timeframe e breakout/retest con volume.")
        lines += ["", "_Yahoo Finance: feed non ufficiale, possibile ritardo/limitazioni intraday. Scenario tecnico, non probabilità garantita né consulenza finanziaria._"]
        news=await get_catalysts(ticker,limit=2)
        lines += ["", news]
        lines.append(await _context_note())
        await send_text_in_chunks(msg,"\n".join(lines),limit=3000,parse_mode="Markdown",disable_web_page_preview=True)
        # Optional projection charts: keep core analysis available if data history is incomplete.
        try:
            projections=await asyncio.to_thread(make_projections,ticker)
            for path,title,explanation in projections:
                await update.effective_chat.send_message(f"*{title}*\n{explanation}",parse_mode="Markdown")
                with open(path,"rb") as pf:
                    await update.effective_chat.send_photo(photo=pf,caption=f"{report['symbol']} — scenario OHLCV, non previsione garantita")
        except Exception as projection_exc:
            logging.warning("projection unavailable for %s: %s",ticker,type(projection_exc).__name__)
            await update.effective_chat.send_message("Grafici proiettivi non generati: storico insufficiente/feed non disponibile. Report principale completato; nessun prezzo viene inventato.")
        if chart:
            with open(chart,"rb") as f: await update.effective_chat.send_photo(photo=f,caption=f"{report['symbol']} — prezzi e livelli a 3 decimali; trendline verde, MA più vicina blu, Fibonacci grigio, volumi e POC Volume Profile approssimato. ETA: {report['eta']}")
        if gap_item:
            try:
                from gap_scanner import plot_gap_chart,cleanup_chart
                gap_chart=await asyncio.to_thread(plot_gap_chart,[gap_item],None,f"{report['symbol']} — gap aperto")
                if gap_chart:
                    try:
                        with open(gap_chart,"rb") as gf:
                            await update.effective_chat.send_photo(photo=gf,caption="GAP — livello di riempimento evidenziato; prezzi e distanza aggiornati all’ultima candela 1h chiusa.")
                    finally:
                        cleanup_chart(gap_chart)
            except Exception as gap_chart_exc:
                logging.warning("analysis gap chart unavailable for %s: %s",ticker,type(gap_chart_exc).__name__)
    except Exception:
        logging.exception("analysis failed")
        await msg.edit_text(f"Ticker/dati non riconosciuti con certezza per {ticker.upper()}.\n{ticker_suggestions(ticker)}\nAnalisi interrotta: nessun segnale o prezzo inventato.")

async def online_cmd(update:Update,context:ContextTypes.DEFAULT_TYPE):
    """One-shot provider interrogation for a ticker not found in MSCYF/MEGA."""
    if not context.args:
        await update.effective_message.reply_text(
            "Uso: /online TICKER [1d,1h,1m]. "
            "Da usare per strumenti non presenti nelle tabelle MSCYF/MEGA."
        )
        return
    ticker=context.args[0]
    intervals=("1d","1h","1m")
    if len(context.args)>1:
        intervals=tuple(dict.fromkeys(x.strip().lower() for x in context.args[1].split(",") if x.strip()))
    msg=await update.effective_message.reply_text(f"⏳ Interrogazione online temporanea di {ticker.upper()}…")
    try:
        from online_symbol_interrogator import interrogate_online, normalize_symbol
        ticker=normalize_symbol(ticker)
        result=await asyncio.to_thread(interrogate_online,ticker,intervals)
        lines=[
            f"INTERROGAZIONE ONLINE — {ticker}",
            "Provider: Yahoo Finance tramite market_data_hub già presente nel progetto.",
            "Identità listing: NON VERIFICATA (ticker ≠ ISIN/MIC/listing).",
            "Persistenza: SOLO MEMORIA — nessuna scrittura su MEGA/SQLite.",
        ]
        for tf,item in result.items():
            lines += ["",f"{tf}: {item.status}"]
            if item.bars_closed:
                last=item.frame.iloc[-1]
                lines += [
                    f"Barre chiuse: {item.bars_closed} (ricevute: {item.bars_received}; duplicati rimossi: {item.duplicates_removed})",
                    f"Prima barra UTC: {item.first_bar_utc}",
                    f"Ultima barra UTC: {item.last_bar_open_utc} (chiusura intervallo: {item.last_bar_close_utc})",
                    f"Ultimo OHLCV: O {last['Open']:.4f} | H {last['High']:.4f} | L {last['Low']:.4f} | C {last['Close']:.4f} | V {last['Volume']:.0f}",
                ]
            lines.append(item.note)
        lines += [
            "",
            "Limiti provider: M1 massimo 7 giorni; 5m/1h 60 giorni. "
            "Risultati indicativi, non certificati e non sostitutivi dello storico MEGA."
        ]
        await msg.edit_text("\n".join(lines))
    except Exception as exc:
        logging.exception("online interrogation failed for %s",ticker)
        await msg.edit_text(
            f"Interrogazione online non disponibile per {ticker.upper()}: {type(exc).__name__}. "
            "Nessun dato è stato inventato o archiviato."
        )

app=Application.builder().token(TOKEN).build()
from telegram_discovery import register_discovery_handlers
register_discovery_handlers(app)
app.add_handler(CommandHandler("megacheck",megacheck_cmd))
app.add_handler(CommandHandler("storico_eventi",storico_eventi_cmd)); app.add_handler(CommandHandler("storicoeventi",storico_eventi_cmd))
app.add_handler(CommandHandler("start",start)); app.add_handler(CommandHandler("video",video_cmd)); app.add_handler(CommandHandler("fake",fake_cmd)); app.add_handler(CommandHandler("help",help_cmd)); app.add_handler(CommandHandler("statoprezzi",statoprezzi_cmd)); app.add_handler(CommandHandler("radar",radar_cmd)); app.add_handler(CommandHandler("topstats",topstats_cmd)); app.add_handler(CommandHandler("mioid",mioid_cmd)); app.add_handler(CommandHandler("analisi",analysis_cmd)); app.add_handler(CommandHandler("analysis",analysis_cmd)); app.add_handler(CommandHandler("online",online_cmd)); app.add_handler(CommandHandler("news",news_cmd)); app.add_handler(CommandHandler("trend",trend_cmd)); app.add_handler(CommandHandler("gap",gap_cmd)); app.add_handler(CommandHandler("frattale",fractal_cmd)); app.add_handler(CommandHandler("candele",candles_cmd)); app.add_handler(CommandHandler("candles",candles_cmd)); app.add_handler(CommandHandler("cloud",indicator_cmd)); app.add_handler(CommandHandler("bands",indicator_cmd)); app.add_handler(CommandHandler("top",top_cmd)); app.add_handler(CommandHandler("contesto",context_cmd)); app.add_handler(CommandHandler("long",direction_cmd)); app.add_handler(CommandHandler("short",direction_cmd)); app.add_handler(MessageHandler(filters.Regex(re.compile(r"^/(?:LONG|Short)(?:@\w+)?(?:\s|$)", re.IGNORECASE)), direction_cmd))

async def lifespan_start():
    await app.initialize(); await app.start()
    url=os.getenv("RENDER_EXTERNAL_URL","").rstrip("/")
    if not url: raise RuntimeError("RENDER_EXTERNAL_URL non definita: configurare il servizio Render Web.")
    secret=os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    await app.bot.set_webhook(url+"/telegram",allowed_updates=Update.ALL_TYPES,secret_token=secret or None)
    logging.info("Webhook Telegram registrato.")

async def lifespan_stop():
    # Do not delete the shared Telegram webhook during Render rolling deploys:
    # the old instance can shut down after the replacement has registered it.
    await app.stop(); await app.shutdown()
