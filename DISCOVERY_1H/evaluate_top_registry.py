"""Evaluate frozen TOP decisions on subsequent market bars; append-only outcomes."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pandas as pd
import yfinance as yf

ROOT = Path("data/top_registry")
DECISIONS = ROOT / "decisions"
OUTCOMES_DIR = ROOT / "outcomes"
LEGACY_OUTCOMES = ROOT / "outcomes.jsonl"
LOG = logging.getLogger("top_outcomes")


def _utc_index(frame):
    if frame is None or frame.empty:
        return frame
    out = frame.copy()
    idx = pd.DatetimeIndex(out.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    else:
        idx = idx.tz_convert("UTC")
    out.index = idx
    return out.sort_index()


def _barrier_result(frame, side, stop, target):
    if not stop or not target:
        return "not_defined"
    for _, bar in frame.iterrows():
        if side == "LONG":
            hit_target = float(bar["High"]) >= target
            hit_stop = float(bar["Low"]) <= stop
        else:
            hit_target = float(bar["Low"]) <= target
            hit_stop = float(bar["High"]) >= stop
        if hit_target and hit_stop:
            return "ambiguous_same_bar"
        if hit_target:
            return "target_first"
        if hit_stop:
            return "stop_first"
    return "neither_hit"


def _metrics(frame, side, entry, stop, target, horizon):
    if frame is None or frame.empty or "Close" not in frame:
        return None
    close = float(frame["Close"].iloc[-1])
    if close <= 0 or entry <= 0:
        return None
    segment = frame.dropna(subset=["High", "Low", "Close"])
    if segment.empty:
        return None
    highs = segment["High"].astype(float)
    lows = segment["Low"].astype(float)
    if side == "LONG":
        mfe = (float(highs.max()) / entry - 1) * 100
        mae = (float(lows.min()) / entry - 1) * 100
        directional = (close / entry - 1) * 100
    else:
        mfe = (entry / float(lows.min()) - 1) * 100
        mae = (entry / float(highs.max()) - 1) * 100
        directional = (entry / close - 1) * 100
    return {
        "close": close,
        "directional_return_pct": directional,
        "mfe_pct": mfe,
        "mae_pct": mae,
        "barrier_result": _barrier_result(segment, side, stop, target),
        "horizon": horizon,
    }


def evaluate_decision(decision, daily, hourly, now=None):
    now = now or datetime.now(timezone.utc)
    captured = datetime.fromisoformat(decision["captured_at"].replace("Z", "+00:00"))
    if captured.tzinfo is None:
        captured = captured.replace(tzinfo=timezone.utc)
    captured = captured.astimezone(timezone.utc)
    results = []
    for candidate in decision.get("candidates", []):
        entry = candidate.get("entry_reference") or candidate.get("reference_price")
        if not entry or candidate.get("side") not in ("LONG", "SHORT"):
            continue
        entry = float(entry)
        symbol = candidate["symbol"]
        side = candidate["side"]
        stop = candidate.get("stop")
        target = candidate.get("target")
        horizons = []
        for label, hours in (("1h", 1), ("4h", 4)):
            due = captured + timedelta(hours=hours)
            if now < due:
                continue
            eligible = hourly.loc[(hourly.index >= due) & ((hourly.index + pd.Timedelta(hours=1)) <= pd.Timestamp(now))] if hourly is not None and not hourly.empty else pd.DataFrame()
            if not eligible.empty:
                horizons.append((label, eligible.index[0], hourly.loc[(hourly.index > captured) & (hourly.index <= eligible.index[0])]))
            elif now >= due + timedelta(days=8):
                # Short-term bars expire from the 7-day vendor history window.
                results.append({
                    "schema_version": 1, "decision_id": decision["cycle_id"],
                    "decision_at": captured.isoformat(), "symbol": symbol, "side": side,
                    "selection_status": candidate.get("status"),
                    "scanner_version": candidate.get("scanner_version"),
                    "scanner_families": sorted((candidate.get("scanner_evidence") or {}).keys()), "horizon": label,
                    "evaluated_at": now.isoformat(), "price_source": "Yahoo Finance",
                    "outcome_status": "unavailable", "unavailable_reason": "dati orari non più disponibili nella finestra storica del provider",
                    "close": None, "directional_return_pct": None, "mfe_pct": None,
                    "mae_pct": None, "barrier_result": "not_evaluable",
                })
        # Daily horizons use the next completed trading session after the decision.
        if daily is not None and not daily.empty:
            sessions = daily.loc[daily.index.normalize() > pd.Timestamp(captured.date(), tz="UTC")]
            for label, offset in (("24h", 0), ("3d", 2), ("5d", 4), ("10d", 9)):
                if len(sessions) > offset:
                    end = sessions.index[offset]
                    if now.date() > end.date():
                        horizons.append((label, end, sessions.iloc[:offset + 1]))
        for label, end, segment in horizons:
            if segment is None or segment.empty:
                continue
            metrics = _metrics(segment, side, entry, stop, target, label)
            if not metrics:
                continue
            results.append({
                "schema_version": 1,
                "decision_id": decision["cycle_id"],
                "decision_at": captured.isoformat(),
                "symbol": symbol,
                "side": side,
                "selection_status": candidate.get("status"),
                "scanner_version": candidate.get("scanner_version"),
                "scanner_families": sorted((candidate.get("scanner_evidence") or {}).keys()),
                "horizon": label,
                "evaluated_at": now.isoformat(),
                "bar_timestamp": end.isoformat(),
                "price_source": "Yahoo Finance (historical OHLCV; may be delayed)",
                "outcome_status": "measured",
                **metrics,
            })
    return results


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if not DECISIONS.exists():
        LOG.info("No TOP decisions found yet.")
        return
    existing = set()
    outcome_files = list(OUTCOMES_DIR.glob("*.jsonl")) if OUTCOMES_DIR.exists() else []
    if LEGACY_OUTCOMES.exists():
        outcome_files.append(LEGACY_OUTCOMES)
    for outcome_file in outcome_files:
        for line in outcome_file.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
                existing.add((row["decision_id"], row["symbol"], row["side"], row["horizon"]))
            except (ValueError, KeyError):
                continue
    decisions = []
    symbols = set()
    for path in sorted(DECISIONS.rglob("*.json")):
        try:
            decision = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        pending = []
        for candidate in decision.get("candidates", []):
            key = (decision.get("cycle_id"), candidate.get("symbol"), candidate.get("side"))
            if any((*key, horizon) not in existing for horizon in ("1h", "4h", "24h", "3d", "5d", "10d")):
                pending.append(candidate)
        if pending:
            decisions.append({**decision, "candidates": pending})
            symbols.update(c["symbol"] for c in pending if c.get("symbol"))
    if not symbols:
        LOG.info("No pending TOP outcomes.")
        return
    market = {}
    for symbol in sorted(symbols):
        try:
            ticker = yf.Ticker(symbol)
            daily = _utc_index(ticker.history(period="4mo", interval="1d", auto_adjust=False, timeout=18))
            hourly = _utc_index(ticker.history(period="7d", interval="1h", auto_adjust=False, timeout=18))
            market[symbol] = (daily, hourly)
        except Exception as exc:
            LOG.warning("Outcome price history unavailable for %s: %s", symbol, type(exc).__name__)
            market[symbol] = (None, None)
    now = datetime.now(timezone.utc)
    new_rows = []
    for decision in decisions:
        for candidate in decision.get("candidates", []):
            symbol = candidate.get("symbol")
            if symbol not in market:
                continue
            key_prefix = (decision.get("cycle_id"), symbol, candidate.get("side"))
            # Evaluate only missing horizons; repeated scheduled runs are idempotent.
            daily, hourly = market[symbol]
            rows = evaluate_decision({**decision, "candidates": [candidate]}, daily, hourly, now)
            for row in rows:
                key = (*key_prefix, row["horizon"])
                if key not in existing:
                    existing.add(key)
                    new_rows.append(row)
    if new_rows:
        OUTCOMES_DIR.mkdir(parents=True, exist_ok=True)
        daily_outcomes = OUTCOMES_DIR / f"{now:%Y-%m-%d}.jsonl"
        with daily_outcomes.open("a", encoding="utf-8") as stream:
            for row in new_rows:
                stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            stream.flush()
        LOG.info("Appended %s outcome rows (included and excluded candidates).", len(new_rows))
    else:
        LOG.info("No matured outcome rows in this run.")


if __name__ == "__main__":
    main()
