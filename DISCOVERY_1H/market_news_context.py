"""Source-linked macro/geopolitical context from public Telegram previews.

Only public preview text is fetched. Bots/private chats are not scraped or bypassed.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import requests
import xml.etree.ElementTree as ET

FEEDS = (
    {"name": "Scenari Economici · commento", "handle": "economiciscenari",
     "url": "https://t.me/s/economiciscenari", "kind": "commentary", "format": "telegram"},
    {"name": "BBC News · Business", "url": "https://feeds.bbci.co.uk/news/business/rss.xml",
     "kind": "news", "format": "rss"},
    {"name": "Reuters · titoli via Google News RSS",
     "url": "https://news.google.com/rss/search?q=when:24h+site:reuters.com/markets+OR+site:reuters.com/business&hl=en-US&gl=US&ceid=US:en",
     "kind": "news", "format": "rss", "aggregator": "Google News"},
)
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; MarketContextBot/1.0)"}
MAX_TEXT = 650


class _PublicPreviewParser(HTMLParser):
    """Extract visible text and linked URLs from Telegram public post cards."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.posts = []
        self.depth = 0
        self.capture = False
        self.capture_depth = 0
        self.text = []
        self.links = []
        self.post_id = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        if tag == "div" and "tgme_widget_message" in classes:
            self.depth, self.capture = 1, False
            self.post_id = (attrs.get("data-post") or "").rsplit("/", 1)[-1]
            self.text, self.links = [], []
            return
        if self.depth:
            if tag == "div":
                self.depth += 1
            if tag == "div" and "tgme_widget_message_text" in classes:
                self.capture = True
                self.capture_depth = self.depth
            if self.capture and tag == "br":
                self.text.append("\n")
            if self.capture and tag == "a":
                href = (attrs.get("href") or "").strip()
                if href.startswith(("https://", "http://")):
                    self.links.append(href)

    def handle_endtag(self, tag):
        if not self.depth or tag != "div":
            return
        if self.capture and self.depth == self.capture_depth:
            self.capture = False
            self.capture_depth = 0
        self.depth -= 1
        if self.depth == 0:
            body = re.sub(r"[ \t]+", " ", "".join(self.text))
            body = re.sub(r"\n{3,}", "\n\n", body).strip()
            if body:
                self.posts.append({"id": self.post_id, "text": body,
                                  "links": list(dict.fromkeys(self.links))})
            self.text, self.links = [], []

    def handle_data(self, data):
        if self.depth and self.capture:
            self.text.append(data)


# Heuristic topic mapping: possible channels, not causal forecasts.
RULES = (
    (("brent", "wti", "petrolio", "gas", "gnl", "hormuz", "energia", "carbur"),
     "Energia e inflazione", "Costi energetici, trasporti e aspettative d’inflazione; verificare prezzi e durata dello shock."),
    (("bce", "fed", "tassi", "inflazione", "rendimenti", "spread", "debito", "deficit"),
     "Tassi, credito e debito", "Possibili riflessi su costo del capitale, obbligazioni e spread; distinguere dichiarazioni da decisioni."),
    (("dazi", "tariff", "export", "import", "commerc", "supply chain", "catena di fornitura"),
     "Commercio e filiere", "Esposizione a dazi, domanda e approvvigionamenti; l’effetto varia per impresa e area geografica."),
    (("guerra", "conflitto", "attacco", "sanzion", "ucraina", "iran", "russia", "israel", "medio oriente", "difesa"),
     "Geopolitica e rischio", "Possibile premio per il rischio e impatti su rotte, difesa e assicurazioni; direzione dei mercati non automatica."),
    (("pil", "crescita", "recess", "occupaz", "consumi", "produzione", "manifattur"),
     "Ciclo economico", "Indizi su domanda e ciclo; controllare periodo, fonte statistica e revisioni."),
    (("ia", "intelligenza artificiale", "semicondutt", "chip", "data center", "cyber"),
     "Tecnologia e infrastrutture", "Tema di investimenti, produttività o regolazione, non un segnale direzionale sui titoli."),
    (("oro", "rame", "litio", "terre rare", "miner"),
     "Materie prime e supply", "Possibili implicazioni per input industriali e transizione; servono dati su prezzi e disponibilità."),
    (("italia", "europa", "ue", "commissione europea", "manovra", "bilancio"),
     "Italia ed Europa", "Possibili effetti su policy, crescita e spread; separare proposta, approvazione e attuazione."),
)


def _headline(text):
    lines = [re.sub(r"\s+", " ", x).strip() for x in text.splitlines() if x.strip()]
    return (re.sub(r"^[^\wÀ-ÿ]+", "", lines[0]).strip()[:170] if lines else "")


def _collect_rss(feed, timeout):
    response=requests.get(feed["url"],headers=HEADERS,timeout=timeout)
    response.raise_for_status()
    root=ET.fromstring(response.content)
    entries=root.findall(".//item")
    if not entries:
        entries=root.findall(".//{http://www.w3.org/2005/Atom}entry")
    posts=[]
    for item in entries[:12]:
        def field(tag):
            node=item.find(tag)
            if node is None: node=item.find("{http://www.w3.org/2005/Atom}"+tag)
            return (node.text or "").strip() if node is not None else ""
        title=field("title")
        link=field("link")
        if not link:
            node=item.find("{http://www.w3.org/2005/Atom}link")
            if node is not None: link=node.attrib.get("href","")
        summary=field("description") or field("summary")
        published=field("pubDate") or field("published") or field("updated") or field("date")
        published_at=""
        if published:
            try:
                from email.utils import parsedate_to_datetime
                dt=parsedate_to_datetime(published)
                if dt.tzinfo is None: dt=dt.replace(tzinfo=timezone.utc)
                published_at=dt.astimezone(timezone.utc).isoformat()
            except Exception:
                try:
                    dt=datetime.fromisoformat(published.replace("Z","+00:00"))
                    if dt.tzinfo is None: dt=dt.replace(tzinfo=timezone.utc)
                    published_at=dt.astimezone(timezone.utc).isoformat()
                except Exception: pass
        summary=re.sub(r"<[^>]+>"," ",summary)
        summary=re.sub(r"\s+"," ",summary).strip()
        if title:
            posts.append({"id":field("guid") or link,"headline":title[:170],
                "text":(title+(". "+summary if summary else ""))[:MAX_TEXT],
                "links":[link] if link.startswith("https://") else [],"url":link or feed["url"],"published_at":published_at})
    return {**feed,"available":bool(posts),"posts":posts[:4],
            "reason":"" if posts else "RSS senza titoli leggibili."}


def _collect_one(feed, timeout):
    if feed.get("format")=="rss":
        return _collect_rss(feed,timeout)
    response = requests.get(feed["url"], headers=HEADERS, timeout=timeout,
                           allow_redirects=True)
    response.raise_for_status()
    parser = _PublicPreviewParser()
    parser.feed(response.text)
    unique, posts = set(), []
    for post in reversed(parser.posts):  # preview is normally newest first
        if post["id"] in unique:
            continue
        unique.add(post["id"])
        post["headline"] = _headline(post["text"])
        post["url"] = (f"https://t.me/{feed['handle']}/{post['id']}"
                       if post["id"] else feed["url"])
        if post["headline"]:
            posts.append(post)
    posts = posts[:4]
    return {**feed, "available": bool(posts), "posts": posts,
            "reason": "" if posts else "Telegram non espone post leggibili nel preview pubblico."}


def collect_news_sources_context(timeout=10):
    """Fetch public preview sources concurrently, isolating source failures."""
    results = []
    with ThreadPoolExecutor(max_workers=len(FEEDS)) as pool:
        futures = [pool.submit(_collect_one, feed, timeout) for feed in FEEDS]
        for feed, future in zip(FEEDS, futures):
            try:
                results.append(future.result())
            except Exception as exc:
                results.append({**feed, "available": False, "posts": [],
                               "reason": f"Feed non raggiungibile ({type(exc).__name__})."})
    cutoff=datetime.now(timezone.utc).timestamp()-24*60*60
    for source in results:
        recent=[]
        for post in source.get("posts",[]):
            try:
                parsed=datetime.fromisoformat(str(post.get("published_at","")).replace("Z","+00:00"))
                if parsed.tzinfo is None: parsed=parsed.replace(tzinfo=timezone.utc)
                if parsed.timestamp()>=cutoff: recent.append(post)
            except Exception: continue
        source["posts"]=recent
        source["available"]=bool(recent)
        if source["available"]:
            text = " ".join(p["text"].lower() for p in source["posts"])
            hits = []
            for terms, title, note in RULES:
                matched = next((term for term in terms if term in text), None)
                if matched:
                    hits.append({"title": title, "note": note, "term": matched})
            source["themes"] = hits[:5]
        else:
            source["themes"] = []
    return results


NEWS_IMPACT_TERMS=("contract","award","order","acquisition","merger","guidance","results","earnings","profit warning","dividend","buyback","downgrade","upgrade","regulatory","approval","investigation","fine","lawsuit","recall","capacity","investment","deal","tender","backlog","revenue","forecast","outlook","default","bankruptcy","secures","notice to proceed","project","funding","rate decision","inflation","central bank","tariff","sanction","petrolio","brent","wti","gas","energia","tassi","bce","fed","dazi","conflitto","attacco","sanzioni","pil","recessione","crescita","manovra","spread","commodities","oil","crude","opec","hormuz")

def _impactful_news(post):
    text=(str(post.get("headline",""))+" "+str(post.get("text",""))).lower()
    return any(term in text for term in NEWS_IMPACT_TERMS)


def format_news_sources_context(sources):
    """Show only recent, market-relevant news; omit empty-feed and methodology boilerplate."""
    lines = []
    for source in sources:
        if not source.get("available"):
            continue
        impactful = [p for p in source.get("posts", []) if _impactful_news(p)]
        if not impactful:
            continue
        if not lines:
            lines.append("📰 NEWS DI MERCATO RILEVANTI")
        lines.append(f"\n{source['name']} · {source['url']}")
        if source.get("aggregator"):
            lines.append("  Aggregatore: " + source["aggregator"] + " · attribuzione Reuters tramite aggregatore.")
        for post in impactful:
            excerpt = re.sub(r"\s+", " ", post["text"]).strip()
            if len(excerpt) > MAX_TEXT:
                excerpt = excerpt[:MAX_TEXT - 1].rsplit(" ", 1)[0] + "…"
            lines.append(f"• {post['headline']}\n  {excerpt}\n  Fonte: {post['url']}")
        themes = source.get("themes") or []
        if themes:
            lines.append("Temi macro da verificare:")
            lines.extend(f"• {x['title']}: {x['note']}" for x in themes)
    return "\n".join(lines)
