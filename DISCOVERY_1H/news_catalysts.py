"""News screening with concise Italian explanations; titles remain verbatim for traceability."""
from __future__ import annotations
import asyncio, html, re
from datetime import datetime, timezone
from urllib.parse import quote
import yfinance as yf
import urllib.request, urllib.parse, xml.etree.ElementTree as ET

POSITIVE={
 "acquisition":("M&A / acquisizione",2,["acquire","acquisition","merger","takeover","buyout"]),
 "contract":("Contratto / partnership",2,["award","contract","partnership","customer","order","deal"]),
 "approval":("Approvazione regolatoria",2,["fda approval","approved","clearance","regulatory approval"]),
 "results":("Risultati / guidance",1,["beats","raises guidance","record revenue","profit","earnings beat"]),
 "capital":("Finanziamento / capitale",1,["funding","investment","financing","raises capital"]),
}
NEGATIVE={
 "dilution":("Rischio diluizione",-2,["offering","registered direct","at-the-market","atm offering","dilutive","convertible"]),
 "regulatory":("Rischio legale/regolatorio",-2,["sec investigation","lawsuit","subpoena","fraud","delisting","halt"]),
 "results":("Risultati / guidance deboli",-2,["misses","cuts guidance","going concern","loss widens"]),
 "clinical":("Esito clinico negativo",-3,["clinical hold","trial failed","fails primary endpoint","rejected"]),
}
ITALIAN={
 "shares":"azioni","stock":"titolo","share":"quota/azione","earnings":"risultati","revenue":"ricavi",
 "quarter":"trimestre","quarterly":"trimestrale","forecast":"previsioni","guidance":"indicazioni aziendali",
 "beat":"supera le attese","beats":"supera le attese","miss":"delude le attese","misses":"delude le attese",
 "rise":"sale","rises":"sale","fell":"scende","fall":"calo","surge":"forte rialzo","drops":"scende",
 "launch":"lancio","announces":"annuncia","announced":"ha annunciato","acquires":"acquisisce",
 "acquisition":"acquisizione","partnership":"partnership","deal":"accordo","contract":"contratto",
 "approval":"approvazione","approved":"approvato","investigation":"indagine","lawsuit":"causa legale",
 "offering":"emissione/offerta di azioni","buyback":"riacquisto di azioni","forecast":"stima",
 "cuts":"riduce","raises":"aumenta","profit":"utile","loss":"perdita","analyst":"analista",
 "price target":"obiettivo di prezzo","downgrade":"revisione al ribasso","upgrade":"revisione al rialzo",
 "dividend":"dividendo","fda":"autorità regolatoria FDA","clinical trial":"studio clinico",
 "artificial intelligence":"intelligenza artificiale","chip":"chip/semiconduttore","technology":"tecnologia",
}
def italian_summary(title, summary=""):
    """Translate source headline/excerpt to Italian before formatting the published news."""
    raw=re.sub(r"\s+"," ",(title+" "+summary)).strip()
    translated=""
    # Google Translate's public web endpoint: best-effort, no key; fallback is explicitly labeled.
    try:
        import json, urllib.request
        payload=urllib.parse.urlencode({"client":"gtx","sl":"auto","tl":"it","dt":"t","q":raw[:2500]}).encode()
        req=urllib.request.Request("https://translate.googleapis.com/translate_a/single",data=payload,
            headers={"User-Agent":"Mozilla/5.0 (compatible; SimulazionarioBot/1.0)"})
        with urllib.request.urlopen(req,timeout=8) as response:
            data=json.loads(response.read().decode("utf-8"))
        translated="".join(part[0] for part in data[0] if part and part[0])
    except Exception:
        translated=""
    if translated:
        return "Traduzione automatica IT (Google; verificare termini finanziari):\n"+translated[:650]
    # Fallback is not presented as a complete translation.
    low=raw.lower()
    if any(k in low for k in ["earnings","revenue","guidance","quarter","profit","loss","beat","miss"]):
        desc="Sintesi: notizia legata a risultati, ricavi o aspettative aziendali."
    elif any(k in low for k in ["acquisition","acquires","merger","deal","partnership","contract"]):
        desc="Sintesi: possibile operazione societaria, accordo o partnership."
    elif any(k in low for k in ["offering","dilutive","convertible","shares"]):
        desc="Sintesi: verificare eventuale emissione di titoli e rischio di diluizione."
    else:
        desc="Traduzione automatica non disponibile: titolo originale riportato senza alterazioni."
    return desc+"\nTitolo originale: "+title[:280]
def assess(title: str, summary: str = "") -> tuple[str, str, str]:
    text=(title+" "+summary).lower(); hits=[]; score=0
    for group in (POSITIVE,NEGATIVE):
        for _,(label,value,terms) in group.items():
            if any(term in text for term in terms):hits.append(label);score+=value
    if not hits:return "⚪ IMPATTO NON DETERMINATO","Nessun catalizzatore riconosciuto dalle parole chiave; leggere il testo completo.","neutral"
    verdict="🟢 POTENZIALMENTE POSITIVO" if score>=2 else "🔴 POTENZIALMENTE NEGATIVO" if score<=-2 else "🟡 MIXED / DA VERIFICARE"
    return verdict,"Tema: "+", ".join(dict.fromkeys(hits))+". Classificazione euristica, non previsione.","positive" if score>0 else "negative" if score<0 else "mixed"
def _get_news(symbol,limit=8):
    return yf.Ticker(symbol).news[:limit]

def _get_google_news(symbol,limit=8):
    """Free RSS fallback, no API key; unofficial feed, headlines only."""
    query=urllib.parse.quote('"' + symbol + '" stock')
    url="https://news.google.com/rss/search?q="+query+"&hl=en-US&gl=US&ceid=US:en"
    req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0 (compatible; SimulazionarioBot/1.0)"})
    with urllib.request.urlopen(req,timeout=12) as response:
        root=ET.fromstring(response.read())
    articles=[]
    for item in root.findall(".//item")[:limit]:
        articles.append({
            "title":item.findtext("title") or "Titolo non disponibile",
            "publisher":item.findtext("source") or "Google News",
            "link":item.findtext("link") or "",
            "pubDate":item.findtext("pubDate") or "data n/d",
            "summary":""
        })
    return articles


def _ai_news_summary(symbol: str, title: str, summary: str = "") -> str:
    """Italian evidence-bound news commentary; AI is optional and never simulated."""
    import json, os, urllib.request
    key=os.getenv("OPENAI_API_KEY","").strip()
    if not key:
        return italian_summary(title,summary)+"\n_AI non configurata: sintesi euristica sul titolo/estratto disponibile._"
    model=os.getenv("OPENAI_NEWS_MODEL","gpt-4o-mini").strip() or "gpt-4o-mini"
    prompt=("In italiano, 2-4 frasi: riassumi evento, possibile rilevanza per azienda/titolo, "
      "impatto qualitativo (positivo/negativo/misto/incerto) e cosa verificare. Non inventare; "
      "se c'è solo un titolo, dillo. Distingui fatto da inferenza. Niente target, percentuali o consigli. "
      "Max 500 caratteri.\nTicker: "+symbol+"\nTitolo: "+title+"\nEstratto: "+summary[:1600])
    body=json.dumps({"model":model,"messages":[{"role":"system","content":"Analista prudente; rispondi esclusivamente in italiano."},{"role":"user","content":prompt}],"temperature":0.2,"max_tokens":180}).encode()
    request=urllib.request.Request("https://api.openai.com/v1/chat/completions",data=body,headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(request,timeout=9) as response: data=json.loads(response.read().decode())
        answer=data["choices"][0]["message"]["content"].strip()
        if answer: return answer[:650]+"\n_Commento AI sul contenuto disponibile; non è una previsione._"
    except Exception as exc:
        return italian_summary(title,summary)+f"\n_AI non raggiungibile ({type(exc).__name__}); fallback euristico._"
    return italian_summary(title,summary)

async def get_catalysts(symbol: str,limit: int=8)->str:
    symbol=re.sub(r"[^A-Za-z0-9.^=_-]","",symbol.upper())
    if not symbol:return "Ticker non valido. Esempio: /news NVDA"
    source="Yahoo Finance"
    try:
        articles=await asyncio.to_thread(_get_news,symbol,limit)
    except Exception:
        articles=[]
    if not articles:
        try:
            articles=await asyncio.to_thread(_get_google_news,symbol,limit)
            source="Google News RSS (backup gratuito)"
        except Exception as exc:
            return (f"📰 *{symbol} — notizie momentaneamente non disponibili*\n"
                    f"Feed primario e alternativo non rispondono ({type(exc).__name__}). "
                    "Non significa che non ci siano eventi: riprova o consulta i comunicati ufficiali.")
    if not articles:
        return (f"📰 *{symbol} — nessun articolo restituito dai feed*\n"
                "Nessuna notizia viene inventata. Verifica i comunicati ufficiali e riprova.")
    lines=[f"📰 *Catalizzatori — {symbol}*",
           f"_Fonte: {source}. commento sintetico in italiano; giudizio qualitativo prudenziale._"]
    for item in articles:
        content=item.get("content",item) if isinstance(item,dict) else {}
        title=html.unescape(str(content.get("title") or "Titolo non disponibile"))
        summary=str(content.get("summary") or content.get("description") or "")
        publisher=str(content.get("publisher") or content.get("provider",{}).get("displayName") or "Fonte")
        link=content.get("link") or content.get("canonicalUrl",{}).get("url") or ""
        pub=content.get("pubDate") or content.get("providerPublishTime")
        try:
            date=datetime.fromtimestamp(pub,timezone.utc).strftime("%d/%m %H:%M UTC") if isinstance(pub,(int,float)) else str(pub or "data n/d")[:30]
        except Exception:
            date="data n/d"
        verdict,judgement,_=assess(title,summary)
        commentary=await asyncio.to_thread(_ai_news_summary,symbol,title,summary)
        lines += [f"\n*{verdict}*",f"*Titolo:* {title[:200]}",f"_{publisher} · {date}_","*Commento in breve:*",commentary,judgement]
        if link.startswith("http"):lines.append(link)
    lines += ["\n*Fonte primaria da verificare:*",
              f"SEC EDGAR: https://www.sec.gov/edgar/search/#/q={quote(symbol)}&forms=8-K",
              f"NASDAQ: https://www.nasdaq.com/market-activity/stocks/{quote(symbol.lower())}/news-headlines",
              "_Feed aggregati e gratuiti; verifica comunicati ufficiali. Nessuna raccomandazione._"]
    return "\n".join(lines)
