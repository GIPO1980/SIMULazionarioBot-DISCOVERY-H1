from pathlib import Path
import sys
import inspect
import ast
import hashlib

ROOT = Path.home() / "SIMULAZIONARIO_H1_COLLAUDO"
sys.path.insert(0, str(ROOT))

import telegram_discovery as td
import rdx_strategy_pro as rdx

def show_function(module, name):
    fn = getattr(module, name, None)
    print(f"\n--- {module.__name__}.{name} ---")

    if fn is None:
        print("NON PRESENTE")
        return

    print("FIRMA:", inspect.signature(fn))
    print("FILE:", inspect.getsourcefile(fn))

    try:
        print(inspect.getsource(fn))
    except Exception as exc:
        print("SORGENTE NON LEGGIBILE:", repr(exc))

def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

print("ISPEZIONE PERCORSO /cerca ISP.MI")
print("Nessuna acquisizione Yahoo.")
print("Nessun bot o webhook avviato.")

show_function(td, "analyze")
show_function(td, "build_rdx_artifacts")
show_function(rdx, "analyze_rdx")
show_function(rdx, "format_report")

for name in ("telegram_discovery.py", "rdx_strategy_pro.py",
             "discovery_H1_data.py"):
    p = ROOT / name
    print("\nSHA256", name, sha(p))

print("\nISPEZIONE_COMPLETATA")
