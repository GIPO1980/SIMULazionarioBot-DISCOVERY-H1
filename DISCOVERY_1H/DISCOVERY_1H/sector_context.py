"""Evidence-separated cross-asset interpretation; only directly observed sector ETFs are sector returns."""
from __future__ import annotations


def sector_implications(context):
    flat={n:v for group in context.get("groups",{}).values() for n,v in group.items()}

    def value(name):
        item=flat.get(name,{})
        raw=item.get("bnp_change_pct",item.get("change"))
        try:return float(raw) if raw is not None else None
        except (TypeError,ValueError):return None

    notes=[]
    # Sector returns: use only the directly observed sector ETF, never proxy a
    # sector's performance with oil, gas, Treasury yields or a broad index.
    for label,etf in (("Energia","XLE"),("Tecnologia","XLK"),
                       ("Semiconduttori","SMH"),("Industriali","XLI"),
                       ("Finanziari","XLF")):
        move=value(label)
        if move is not None and abs(move)>=0.25:
            notes.append({"sector":"ETF "+label,"move":move,"stance":"favorevole" if move>0 else "critico",
                "confidence":"osservata","text":f"ETF {label} ({etf}) {move:+.2f}%: rendimento osservato direttamente; non implica causalità."})

    # Cross-asset variables are displayed as input/channel observations,
    # explicitly not as sector returns or a composite sector score.
    for name,channel,threshold,interpretation in (
        ("WTI","Petrolio WTI · variazione del future",0.5,"shock input: può aiutare produttori upstream e penalizzare trasporti/consumatori; segno netto non deducibile"),
        ("Brent","Brent · variazione del future",0.5,"shock input: impatto diverso per produttori e utilizzatori; non è rendimento settoriale"),
        ("Gas naturale","Gas · variazione del future",0.7,"costo energetico potenziale per utilities e industria; non è rendimento settoriale"),
        ("Rame","Rame · variazione del future",0.4,"indicatore di ciclo/input industriale, non rendimento del settore"),
        ("Treasury 10Y yield","Treasury 10Y (^TNX) · variazione % dell'indice",0.25,"non è variazione in punti base né rendimento obbligazionario; senza livello e delta bps non inferire impatto sui margini bancari"),
        ("Dollaro index","DXY · variazione dell'indice",0.35,"possibile canale FX su commodities/export, non rendimento settoriale")):
        move=value(name)
        if move is not None and abs(move)>=threshold:
            notes.append({"sector":"Input "+name,"move":move,"stance":"misto","confidence":"indicativa",
                "text":f"{channel} {move:+.2f}%: {interpretation}; non è rendimento settoriale."})

    # Cash index and futures are never averaged together: sessions and timing
    # can differ. Report each as a separate observation.
    for name,label in (("Nasdaq 100","Nasdaq 100 cash/index"),("Nasdaq future","Nasdaq future"),
                       ("S&P 500","S&P 500 cash/index"),("S&P future","S&P future")):
        move=value(name)
        if move is not None and abs(move)>=0.35:
            notes.append({"sector":"Benchmark "+label,"move":move,"stance":"favorevole" if move>0 else "critico",
                "confidence":"indicativa","text":f"{label} {move:+.2f}%: dato separato, sessione/timestamp da confrontare; non è rendimento ETF settoriale."})
    return notes


def format_sector_implications(context):
    notes=sector_implications(context)
    if not notes:
        return "Settori/intermarket: dati insufficienti per una lettura significativa; nessun rendimento settoriale sintetico viene stimato."
    return "Settori e canali osservati (tipi di dato separati):\n"+"\n".join("• "+n["text"] for n in notes[:8])
