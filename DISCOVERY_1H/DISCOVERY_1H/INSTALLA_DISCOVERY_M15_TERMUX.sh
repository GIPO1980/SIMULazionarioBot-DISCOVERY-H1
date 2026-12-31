#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail

# SIMULazionarioSMARTbot - adeguamento isolato Discovery/RDX a H1.
# Eseguire dalla directory ROOT del progetto Termux (dove sono telegram_discovery.py e rdx_strategy_pro.py).

ROOT="$(pwd)"
for f in telegram_discovery.py rdx_strategy_pro.py rdx_H1_structure.py; do
  [[ -f "$ROOT/$f" ]] || { echo "ERRORE: $f non trovato. Entra nella root del progetto e rilancia."; exit 2; }
done
command -v python >/dev/null 2>&1 || { echo "ERRORE: python non disponibile."; exit 2; }
python - <<'PY'
import importlib.util, sys
for name in ('pandas','numpy','yfinance'):
    if importlib.util.find_spec(name) is None:
        print(f'DIPENDENZA_MANCANTE={name}')
        sys.exit(3)
PY

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP="$ROOT/BACKUP_DISCOVERY_H1_$STAMP"
mkdir -p "$BACKUP"
cp -p telegram_discovery.py rdx_strategy_pro.py rdx_H1_structure.py "$BACKUP/"
[[ ! -f discovery_H1_data.py ]] || cp -p discovery_H1_data.py "$BACKUP/"
sha256sum "$BACKUP"/* > "$BACKUP/SHA256SUMS"
echo "BACKUP=$BACKUP"

ROLLBACK=1
rollback() {
  rc=$?
  if [[ $rc -ne 0 && "$ROLLBACK" == 1 ]]; then
    echo "ERRORE: ripristino automatico dei soli file Discovery/RDX modificati..."
    cp -p "$BACKUP/telegram_discovery.py" telegram_discovery.py
    cp -p "$BACKUP/rdx_strategy_pro.py" rdx_strategy_pro.py
    cp -p "$BACKUP/rdx_H1_structure.py" rdx_H1_structure.py
    if [[ -f "$BACKUP/discovery_H1_data.py" ]]; then cp -p "$BACKUP/discovery_H1_data.py" discovery_H1_data.py; else rm -f discovery_H1_data.py; fi
    echo "ROLLBACK_COMPLETATO"
  fi
  exit "$rc"
}
trap rollback EXIT

cat > discovery_H1_data.py <<'PY'
"""Acquisizione Yahoo H1 isolata per Discovery Termux: massimo 31 sedute."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
import math
import pandas as pd
import yfinance as yf

STEP = timedelta(minutes=15)
MAX_SESSIONS = 31


def validate_frame(frame: pd.DataFrame, symbol: str) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError(f"{symbol}: risposta Yahoo vuota")
    f = frame.copy()
    if isinstance(f.columns, pd.MultiIndex):
        # yfinance può restituire colonne multi-indice anche per un solo ticker.
        f.columns = [next((str(x) for x in col if str(x).strip().lower().replace(' ', '_') in
                           {'open','high','low','close','adj_close','volume'}), str(col[0])) for col in f.columns]
    f.columns = [str(c).strip().lower().replace(' ', '_') for c in f.columns]
    if f.columns.duplicated().any():
        raise ValueError('Colonne OHLCV duplicate dopo la normalizzazione Yahoo')
    if 'adj_close' in f.columns and 'close' not in f.columns:
        f['close'] = f['adj_close']
    required = ('open','high','low','close','volume')
    missing = [c for c in required if c not in f.columns]
    if missing:
        raise ValueError('Schema OHLCV Yahoo incompleto: ' + ', '.join(missing))
    if not isinstance(f.index, pd.DatetimeIndex):
        raise ValueError('Indice Yahoo non temporale')
    if f.index.tz is None:
        raise ValueError('Timestamp Yahoo senza fuso orario')
    f = f.loc[:, list(required)].copy()
    f.index = f.index.tz_convert('UTC')
    for c in required:
        f[c] = pd.to_numeric(f[c], errors='coerce')
    f = f.replace([float('inf'), float('-inf')], float('nan')).dropna()
    f = f[~f.index.duplicated(keep='last')].sort_index()
    if f.empty:
        raise ValueError('Nessuna barra OHLCV valida')
    if (f[['open','high','low','close']] <= 0).any().any() or (f.volume < 0).any():
        raise ValueError('Prezzi/volumi Yahoo non validi')
    if (f.high < f[['open','close','low']].max(axis=1)).any() or (f.low > f[['open','close','high']].min(axis=1)).any():
        raise ValueError('OHLC Yahoo incoerente')
    return f


def fetch_H1(symbol: str, ticker_factory=None, now=None) -> pd.DataFrame:
    symbol = str(symbol or '').strip()
    if not symbol or any(ch.isspace() for ch in symbol):
        raise ValueError('Ticker Yahoo non valido')
    factory = ticker_factory or yf.Ticker
    # Yahoo limita lo storico intraday: 3 mesi consente di coprire normalmente 31 sedute.
    raw = factory(symbol).history(period='3mo', interval='1h', auto_adjust=False,
                                  actions=False, raise_errors=True)
    f = validate_frame(raw, symbol)
    clock = pd.Timestamp(now or datetime.now(timezone.utc))
    if clock.tzinfo is None:
        clock = clock.tz_localize('UTC')
    else:
        clock = clock.tz_convert('UTC')
    # Una barra è utilizzabile solo quando sono trascorsi tutti i 1 ora.
    closed = f.loc[f.index + pd.Timedelta(minutes=15) <= clock].copy()
    if closed.empty:
        raise ValueError('Yahoo non ha restituito barre H1 già chiuse')
    # Conta soltanto sedute con barre OHLCV valide, usando il fuso restituito da Yahoo.
    market_tz = raw.index.tz
    if market_tz is None:
        raise ValueError('Yahoo ha restituito timestamp senza timezone')
    session_dates = pd.Index(closed.index.tz_convert(market_tz).date).unique()
    if len(session_dates) > MAX_SESSIONS:
        keep = set(session_dates[-MAX_SESSIONS:])
        local_dates = closed.index.tz_convert(market_tz).date
        closed = closed.loc[[day in keep for day in local_dates]].copy()
    f = closed
    if f.empty:
        raise ValueError('Campione H1 vuoto dopo il limite delle 31 sedute')
    f.attrs['timeframe'] = 'H1'
    f.attrs['sessions_requested'] = MAX_SESSIONS
    f.attrs['sessions_returned'] = int(len(pd.Index(f.index.tz_convert(market_tz).date).unique()))
    f.attrs['closed_bars_only'] = True
    f.attrs['provider'] = 'Yahoo Finance / yfinance'
    return f
PY

python - <<'PY'
from pathlib import Path
p=Path('telegram_discovery.py')
s=p.read_text()
s=s.replace('"""Yahoo Discovery con preacquisizione M5 e selezione Telegram senza nuovi download."""', '"""Yahoo Discovery H1: massimo 31 sedute e selezione senza download duplicati."""')
s=s.replace('from crypto_shadow.monitor import YahooFinanceClient', 'from discovery_H1_data import fetch_H1')
s=s.replace('OHLCV M5:', 'OHLCV H1:').replace('dataset M5', 'dataset H1').replace('download M5', 'download H1').replace('Timeframe: M5', 'Timeframe: H1').replace(' · M5 · ', ' · H1 · ')
s=s.replace('client = YahooFinanceClient()\n                frame = await asyncio.to_thread(client.fetch, symbol)', 'frame = await asyncio.to_thread(fetch_H1, symbol)')
s=s.replace('Acquisizione del solo dataset H1 selezionato…', 'Acquisizione Yahoo H1: massimo 31 sedute, sole barre chiuse…')
if 'from discovery_H1_data import fetch_H1' not in s or 'YahooFinanceClient' in s:
    raise SystemExit('Patch Discovery non applicata in modo completo')
p.write_text(s)

p=Path('rdx_strategy_pro.py')
s=p.read_text()
s=s.replace('"""RDX Strategy Pro M5: analisi indipendente sul dataframe già acquisito da Discovery."""', '"""RDX Strategy Pro H1: analisi del dataframe già acquisito da Discovery."""')
s=s.replace('from crypto_shadow.monitor import validate_frame, STEP', 'from discovery_H1_data import validate_frame, STEP')
s=s.replace('M5', 'H1').replace('m5', 'H1')
s=s.replace('analyze_m5_patterns', 'analyze_H1_patterns')
p.write_text(s)

p=Path('rdx_H1_structure.py')
s=p.read_text()
s=s.replace('analyze_m5_patterns', 'analyze_H1_patterns')
s=s.replace('M5', 'H1').replace('m5', 'H1')
# Mantiene compatibilità del nome file storico, ma espone alias esplicito solo per il nuovo percorso.
s += '\n\n# Alias storico: il percorso Discovery importa la funzione H1.\n'
p.write_text(s)
PY

python -m py_compile discovery_H1_data.py telegram_discovery.py rdx_strategy_pro.py rdx_H1_structure.py
python - <<'PY'
import pandas as pd
from discovery_H1_data import validate_frame, fetch_H1, STEP, MAX_SESSIONS
from rdx_H1_structure import analyze_H1_patterns

# Smoke RDX/struttura su dataframe sintetico.
idx = pd.date_range('2026-12-01 09:00', periods=80, freq='1 hour', tz='UTC')
base = pd.Series(range(100,180), index=idx, dtype=float)
frame = pd.DataFrame({'open':base,'high':base+1,'low':base-1,'close':base+0.2,'volume':1000}, index=idx)
validated = validate_frame(frame, 'TEST')
result = analyze_H1_patterns(validated)
assert STEP.total_seconds() == 900
assert MAX_SESSIONS == 31
assert result.get('timeframe') == 'H1', result.get('timeframe')
assert len(validated) == 80

# Smoke provider mock: 40 sedute, tre barre per seduta; la barra 10:00 dell'ultima
# seduta è ancora aperta alle 10:05 e deve essere esclusa. Devono restare 31 sedute.
days = pd.bdate_range(end='2026-12-28', periods=40)
ix = [pd.Timestamp(f'{d.date()} {tm}', tz='America/New_York')
      for d in days for tm in ('09:30','09:45','10:00')]
vals = pd.Series(range(100, 100+len(ix)), index=pd.DatetimeIndex(ix), dtype=float)
yahoo_frame = pd.DataFrame({'Open':vals,'High':vals+1,'Low':vals-1,
                            'Close':vals+0.2,'Volume':1000}, index=pd.DatetimeIndex(ix))
class FakeTicker:
    def history(self, **kwargs):
        assert kwargs.get('interval') == '1h'
        assert kwargs.get('period') == '3mo'
        return yahoo_frame
out = fetch_H1('TEST', ticker_factory=lambda symbol: FakeTicker(),
                now=pd.Timestamp('2026-12-28 10:05', tz='America/New_York'))
assert out.attrs['sessions_returned'] == 31, out.attrs
assert len(pd.Index(out.index.tz_convert('America/New_York').date).unique()) == 31
assert out.index[-1].tz_convert('America/New_York').strftime('%H:%M') == '09:45'
assert out.attrs['closed_bars_only'] is True
print('SMOKE_H1_OK', len(validated), result.get('timeframe'),
      'FETCH_MOCK_OK', out.attrs['sessions_returned'], len(out))
PY

# Guardrail: il percorso Discovery/RDX non deve più richiamare il client 5m né etichettare M5.
if grep -nE 'YahooFinanceClient|M5|m5|crypto_shadow\.monitor' telegram_discovery.py rdx_strategy_pro.py rdx_H1_structure.py; then
  echo 'ERRORE: residui M5/client esterno nel perimetro Discovery/RDX.'
  exit 4
fi
sha256sum discovery_H1_data.py telegram_discovery.py rdx_strategy_pro.py rdx_H1_structure.py | tee DISCOVERY_H1_SHA256SUMS.txt
ROLLBACK=0
trap - EXIT
echo 'INSTALLAZIONE_CODICE_DISCOVERY_H1=OK'
echo "BACKUP=$BACKUP"
echo 'NOTA: eseguire il collaudo Yahoo reale in Termux prima di avviare il bot.'
