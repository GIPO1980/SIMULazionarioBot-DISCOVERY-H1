"""Persistent, privacy-minimal TOP decision registry and aggregate Telegram usage counters.

Decision snapshots are immutable GitHub files. Usage statistics contain only day,
command and normalized ticker counts; no Telegram identifiers or message text.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import threading
import uuid
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import quote

import requests

LOG = logging.getLogger(__name__)
_API = "https://api.github.com"
_LOCK = threading.RLock()
_TICKER_RE = re.compile(r"^[A-Z0-9.^=_-]{1,24}$")


def _now():
    return datetime.now(timezone.utc)


def _repo_config():
    # Keep the canonical name first; accept the already configured Render token as a fallback.
    token = (os.getenv("TOP_REGISTRY_TOKEN", "") or os.getenv("Free_TOKEN", "") or os.getenv("FREE_TOKEN", "")).strip()
    repo = os.getenv("TOP_REGISTRY_REPO", "GIPO1980/simulazionario-bot").strip()
    branch = os.getenv("TOP_REGISTRY_BRANCH", "main").strip()
    if not token:
        raise RuntimeError("TOP_REGISTRY_TOKEN/Free_TOKEN non configurato")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError("TOP_REGISTRY_REPO non valido")
    return token, repo, branch


def _request(method, path, **kwargs):
    token, repo, branch = _repo_config()
    url = f"{_API}/repos/{repo}/contents/{quote(path, safe='/')}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    response = requests.request(method, url, headers=headers, timeout=18, params={"ref": branch} if method == "GET" else None, **kwargs)
    if response.status_code >= 400:
        raise RuntimeError(f"GitHub registry HTTP {response.status_code}")
    return response.json()


def _create_json(path, payload, message):
    token, repo, branch = _repo_config()
    url = f"{_API}/repos/{repo}/contents/{quote(path, safe='/')}"
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    body = {"message": message, "content": base64.b64encode(raw.encode()).decode(), "branch": branch}
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    response = requests.put(url, headers=headers, json=body, timeout=22)
    if response.status_code >= 400:
        raise RuntimeError(f"GitHub registry write HTTP {response.status_code}")
    return response.json()


def _daily_usage_path(day):
    return f"data/usage/daily/{day}.json"


def _update_daily_usage(day, command, ticker):
    path = _daily_usage_path(day)
    for attempt in range(3):
        try:
            try:
                current = _request("GET", path)
                payload = json.loads(base64.b64decode(current["content"]).decode("utf-8"))
                sha = current["sha"]
            except RuntimeError as exc:
                if "HTTP 404" not in str(exc):
                    raise
                payload = {"schema_version": 1, "date": day, "counts": {}}
                sha = None
            key = command + (":" + ticker if ticker else "")
            payload.setdefault("counts", {})[key] = int(payload.get("counts", {}).get(key, 0)) + 1
            raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            token, repo, branch = _repo_config()
            url = f"{_API}/repos/{repo}/contents/{quote(path, safe='/')}"
            body = {"message": f"usage: aggregate {day}", "content": base64.b64encode(raw.encode()).decode(), "branch": branch}
            if sha:
                body["sha"] = sha
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            }
            response = requests.put(url, headers=headers, json=body, timeout=22)
            if response.status_code in (409, 422) and attempt < 2:
                continue
            if response.status_code >= 400:
                raise RuntimeError(f"GitHub usage write HTTP {response.status_code}")
            return True
        except Exception:
            if attempt == 2:
                raise
    return False


def record_usage(command, ticker=None):
    """Persist aggregate counters only; never accepts/stores user or chat identifiers."""
    command = re.sub(r"[^a-z0-9_]", "", str(command or "").lower())[:24]
    ticker = str(ticker or "").strip().upper()
    if ticker and not _TICKER_RE.fullmatch(ticker):
        ticker = ""
    if not command:
        return False
    day = _now().date().isoformat()
    with _LOCK:
        return _update_daily_usage(day, command, ticker)


def usage_report(days=30, minimum_count=5, limit=12):
    """Return popular ticker/command aggregates; no user-level data exists."""
    _, repo, branch = _repo_config()
    headers = {
        "Authorization": f"Bearer {_repo_config()[0]}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    url = f"{_API}/repos/{repo}/contents/data/usage/daily"
    response = requests.get(url, headers=headers, params={"ref": branch}, timeout=18)
    if response.status_code == 404:
        return {"days": days, "tickers": [], "commands": [], "queries": 0}
    if response.status_code >= 400:
        raise RuntimeError(f"GitHub usage read HTTP {response.status_code}")
    cutoff = (_now().date() - timedelta(days=max(1, min(int(days), 90)) - 1)).isoformat()
    totals = Counter()
    for item in response.json():
        name = item.get("name", "")
        if not name.endswith(".json") or name[:-5] < cutoff:
            continue
        file_response = requests.get(item["download_url"], timeout=15)
        if file_response.status_code >= 400:
            continue
        try:
            payload = file_response.json()
            for key, count in payload.get("counts", {}).items():
                totals[key] += int(count)
        except (ValueError, TypeError):
            continue
    tickers = Counter()
    commands = Counter()
    for key, count in totals.items():
        command, _, ticker = key.partition(":")
        commands[command] += count
        if ticker:
            tickers[ticker] += count
    return {
        "days": days,
        "tickers": [(k, v) for k, v in tickers.most_common(limit) if v >= minimum_count],
        "commands": commands.most_common(limit),
        "queries": sum(tickers.values()),
        "minimum_count": minimum_count,
    }


def record_top_cycle(records, merged, validated, selected, context=None):
    """Save every observed symbol/side, including single-scanner and level-rejected rows."""
    now = _now()
    selected_keys = {(a.get("symbol"), a.get("side")) for a, _ in selected}
    validated_keys = {(a.get("symbol"), a.get("side")) for a, _ in validated}
    merged_by_key = {(a.get("symbol"), a.get("side")): a for a in merged}
    grouped = {}
    for source, raw in records:
        symbol = str(raw.get("symbol") or raw.get("ticker") or "").strip().upper()
        side = str(raw.get("side") or raw.get("direction") or raw.get("trend") or "").upper()
        if source == "fractal" and side not in ("LONG", "SHORT"):
            try:
                pct = float(raw.get("target_pct", 0) or 0)
                side = "LONG" if pct > 0 else "SHORT" if pct < 0 else ""
            except (TypeError, ValueError):
                side = ""
        if source == "breakout" and side not in ("LONG", "SHORT"):
            side = str(raw.get("direction") or raw.get("trend") or "").upper()
        if not symbol or side not in ("LONG", "SHORT"):
            continue
        key = (symbol, side)
        grouped.setdefault(key, {"symbol": symbol, "side": side, "scanner_evidence": {}})
        score = raw.get("score", raw.get("ranking"))
        try:
            score = float(score) if score is not None else None
        except (TypeError, ValueError):
            score = None
        evidence_fields = (
            "timestamp", "asof", "age_min", "data_source", "source", "level",
            "target", "target2", "stop", "roc5", "volume_ratio", "similarity",
            "target_pct", "forward", "patterns", "agree", "opp", "conflicts",
            "intraday_alignment", "intraday_detail",
        )
        evidence = {
            "score": score,
            "price": _safe_number(raw.get("price")),
            "tier": str(raw.get("tier", ""))[:80],
        }
        for field in evidence_fields:
            if field in raw:
                evidence[field] = _json_safe(raw[field])
        grouped[key]["scanner_evidence"][source] = evidence
    candidates = []
    for key, item in grouped.items():
        a = merged_by_key.get(key)
        is_selected = key in selected_keys
        is_validated = key in validated_keys
        if is_selected:
            status, reason = "included", "selezionato nella TOP 10"
        elif is_validated:
            status, reason = "excluded", "qualificato ma fuori dai primi 10"
        elif a:
            status, reason = "excluded", "livelli/invalidazione non verificabili"
        else:
            status, reason = "excluded", "consenso insufficiente: meno di due famiglie indipendenti o direzioni discordanti"
        if a:
            item.update({
                "1h_confirmation": _json_safe(a.get("1h_confirmation")),
                "score": _safe_number(a.get("score")),
                "families": sorted(str(x) for x in a.get("families", [])),
                "independent_confirmations": int(a.get("independent_confirmations", 0) or 0),
                "score_components": a.get("score_details", {}),
                "reference_price": _safe_number(a.get("price")),
            })
        else:
            prices = [v["price"] for v in item["scanner_evidence"].values() if v["price"]]
            item["reference_price"] = prices[0] if prices else None
            item["score"] = None
            item["families"] = sorted(item["scanner_evidence"])
            item["independent_confirmations"] = len(item["families"])
        if is_selected:
            level = next((lv for ca, lv in selected if (ca.get("symbol"), ca.get("side")) == key), {})
        elif is_validated:
            level = next((lv for ca, lv in validated if (ca.get("symbol"), ca.get("side")) == key), {})
        else:
            level = {}
        item.update({
            "status": status,
            "exclusion_reason": None if is_selected else reason,
            "entry_reference": _safe_number(level.get("price")) if level else item.get("reference_price"),
            "stop": _safe_number(level.get("stop")) if level else None,
            "target": _safe_number(level.get("target")) if level else None,
            "risk_reward": _safe_number(level.get("rr")) if level else None,
            "target_eta_sessions": int(level.get("eta", 0) or 0) if level else None,
            "target_method": str(level.get("kind", ""))[:100] if level else None,
            "scanner_version": "top_scanner_v1",
        })
        candidates.append(item)
    cycle_id = now.strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8]
    payload = {
        "schema_version": 1,
        "cycle_id": cycle_id,
        "captured_at": now.isoformat(),
        "scanner_version": "top_scanner_v1",
        "candidate_count": len(candidates),
        "included_count": sum(x["status"] == "included" for x in candidates),
        "excluded_count": sum(x["status"] == "excluded" for x in candidates),
        "context_available": bool(context),
        "candidates": sorted(candidates, key=lambda x: (x["symbol"], x["side"])),
    }
    path = f"data/top_registry/decisions/{now:%Y/%m/%d}/{cycle_id}.json"
    with _LOCK:
        _create_json(path, payload, f"top-registry: snapshot {cycle_id}")
    LOG.info("TOP registry saved: %s candidates (%s included, %s excluded)", len(candidates), payload["included_count"], payload["excluded_count"])
    return payload


def _json_safe(value, depth=0):
    if depth > 5:
        return str(value)[:200]
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, dict):
        return {str(k)[:80]: _json_safe(v, depth + 1) for k, v in list(value.items())[:80]}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v, depth + 1) for v in list(value)[:80]]
    return str(value)[:200]


def _safe_number(value):
    try:
        number = float(value)
        if number == number and abs(number) != float("inf"):
            return number
    except (TypeError, ValueError):
        pass
    return None


def format_usage_report(report):
    lines = ["📡 OSSERVATORIO QUERY — statistiche aggregate", f"Periodo: ultimi {report.get('days', 30)} giorni"]
    lines.append(f"Query ticker registrate: {report.get('queries', 0)}")
    if report.get("tickers"):
        lines.append("Ticker più richiesti (minimo 5 interrogazioni):")
        lines.extend(f"{i}. {ticker} — {count} query" for i, (ticker, count) in enumerate(report["tickers"], 1))
    else:
        lines.append("Nessun ticker supera ancora la soglia minima di 5 interrogazioni.")
    if report.get("commands"):
        lines.append("")
        lines.append("Comandi più utilizzati:")
        lines.extend(f"• /{name} — {count}" for name, count in report["commands"])
    lines += ["", "Privacy: vengono conservati solo conteggi per giorno, comando e ticker. Nessun ID Telegram, username, chat o testo libero."]
    return "\n".join(lines)


def top_performance_report(days=90):
    """Summarize measured forward outcomes by selection status and scanner family."""
    _, repo, branch = _repo_config()
    headers = {
        "Authorization": f"Bearer {_repo_config()[0]}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    url = f"{_API}/repos/{repo}/contents/data/top_registry/outcomes"
    response = requests.get(url, headers=headers, params={"ref": branch}, timeout=18)
    if response.status_code == 404:
        return {"days": days, "groups": {}, "scanners": {}, "rows": 0}
    if response.status_code >= 400:
        raise RuntimeError(f"GitHub TOP outcomes read HTTP {response.status_code}")
    cutoff = (_now().date() - timedelta(days=max(1, min(int(days), 365)) - 1)).isoformat()
    rows = []
    for item in response.json():
        name = item.get("name", "")
        if not name.endswith(".jsonl") or name[:-6] < cutoff:
            continue
        raw = requests.get(item["download_url"], timeout=18)
        if raw.status_code >= 400:
            continue
        for line in raw.text.splitlines():
            try:
                row = json.loads(line)
                if row.get("outcome_status", "measured") == "measured":
                    rows.append(row)
            except (ValueError, TypeError):
                continue

    def summarize(items):
        returns = [float(x["directional_return_pct"]) for x in items if x.get("directional_return_pct") is not None]
        mfe = [float(x["mfe_pct"]) for x in items if x.get("mfe_pct") is not None]
        mae = [float(x["mae_pct"]) for x in items if x.get("mae_pct") is not None]
        n = len(returns)
        barriers = Counter(x.get("barrier_result", "not_evaluable") for x in items)
        return {
            "n": n,
            "wins": sum(x > 0 for x in returns),
            "win_rate_pct": (sum(x > 0 for x in returns) / n * 100) if n else None,
            "avg_return_pct": (sum(returns) / n) if n else None,
            "avg_mfe_pct": (sum(mfe) / len(mfe)) if mfe else None,
            "avg_mae_pct": (sum(mae) / len(mae)) if mae else None,
            "target_first": barriers.get("target_first", 0),
            "stop_first": barriers.get("stop_first", 0),
            "ambiguous": barriers.get("ambiguous_same_bar", 0),
        }

    grouped = {}
    for status in ("included", "excluded"):
        for horizon in ("1h", "4h", "24h", "3d", "5d", "10d"):
            sample = [x for x in rows if x.get("selection_status") == status and x.get("horizon") == horizon]
            if sample:
                grouped[f"{status}:{horizon}"] = summarize(sample)
    scanner_rows = {}
    for family in ("direction", "trend", "breakout", "candle", "fractal"):
        sample = [x for x in rows if x.get("horizon") == "5d" and family in (x.get("scanner_families") or [])]
        if sample:
            scanner_rows[family] = summarize(sample)
    return {"days": days, "groups": grouped, "scanners": scanner_rows, "rows": len(rows)}


def format_top_performance_report(report):
    lines = [
        "🧪 REGISTRO TOP — risultati misurati",
        f"Finestra archivio: ultimi {report.get('days', 90)} giorni | osservazioni maturate: {report.get('rows', 0)}",
        "Rendimento direzionale: positivo = movimento nella direzione del segnale. I dati mancanti non sono perdite.",
    ]
    if not report.get("groups"):
        lines += ["", "Nessun orizzonte è ancora maturato o non sono ancora disponibili risultati. Il registro sta raccogliendo i primi campioni."]
        return "\n".join(lines)
    lines += ["", "INCLUSI contro ESCLUSI"]
    for horizon in ("1h", "4h", "24h", "3d", "5d", "10d"):
        inc = report["groups"].get(f"included:{horizon}")
        exc = report["groups"].get(f"excluded:{horizon}")
        if not inc and not exc:
            continue
        lines.append(f"\n{horizon}:")
        for label, item in (("Inclusi", inc), ("Esclusi", exc)):
            if not item:
                lines.append(f"• {label}: campione non ancora disponibile")
                continue
            wr = "n/d" if item["win_rate_pct"] is None else f"{item['win_rate_pct']:.1f}%"
            avg = "n/d" if item["avg_return_pct"] is None else f"{item['avg_return_pct']:+.2f}%"
            lines.append(f"• {label}: n={item['n']} | esiti direzionali positivi {wr} | rendimento medio {avg} | target/stop primi {item['target_first']}/{item['stop_first']} | ambigui {item['ambiguous']}")
    if report.get("scanners"):
        lines += ["", "CONTRIBUTO DEGLI SCANNER — orizzonte 5 sedute"]
        for family, item in sorted(report["scanners"].items(), key=lambda kv: (-(kv[1]["avg_return_pct"] if kv[1]["avg_return_pct"] is not None else -999), kv[0])):
            wr = "n/d" if item["win_rate_pct"] is None else f"{item['win_rate_pct']:.1f}%"
            avg = "n/d" if item["avg_return_pct"] is None else f"{item['avg_return_pct']:+.2f}%"
            lines.append(f"• {family}: n={item['n']} | positivi {wr} | medio {avg}")
    lines += ["", "Campioni piccoli sono solo descrittivi: non sono probabilità di successo né garanzia di performance. Prima di modificare i pesi servono campioni sufficienti e verifica walk-forward."]
    return "\n".join(lines)
