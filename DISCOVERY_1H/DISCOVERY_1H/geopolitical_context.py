"""ISPI public Telegram feed: source-grounded geopolitical context, no fabricated market signals."""
from __future__ import annotations

import logging
import re
from html.parser import HTMLParser

import requests

CHANNEL_URL = "https://t.me/s/ispionline"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; MarketContextBot/1.0)"}


class _ISPIParser(HTMLParser):
    """Extract visible text from Telegram public-preview message containers."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.posts = []
        self._depth = 0
        self._capture = False
        self._text = []
        self._post_id = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        if tag == "div" and "tgme_widget_message" in classes:
            self._depth = 1
            self._post_id = (attrs.get("data-post") or "").rsplit("/", 1)[-1]
            self._text = []
            self._capture = False
            return
        if self._depth:
            if tag == "div":
                self._depth += 1
            if tag == "div" and "tgme_widget_message_text" in classes:
                self._capture = True
            if self._capture and tag in ("br",):
                self._text.append("\n")

    def handle_endtag(self, tag):
        if not self._depth:
            return
        if tag == "div":
            if self._capture and self._depth == 2:
                self._capture = False
            self._depth -= 1
            if self._depth == 0:
                text = re.sub(r"[ \t]+", " ", "".join(self._text))
                text = re.sub(r"\n{3,}", "\n\n", text).strip()
                if text:
                    self.posts.append({"id": self._post_id, "text": text})
                self._text = []

    def handle_data(self, data):
        if self._depth and self._capture:
            self._text.append(data)


# Rules describe possible transmission channels, not causal predictions.
_IMPLICATIONS = [
    (("petrol", "petrolio", "brent", "wti", "gas naturale", "gas", "hormuz", "energia", "energetic"),
     "Energia e trasporti", "Possibile shock su costi energetici, trasporti e inflazione; impatto netto dipende da durata, prezzi e risposta dell’offerta."),
    (("guerra", "conflitto", "attacco", "missil", "difesa", "militar", "sanzion", "ucraina", "iran", "russia", "israel", "medio oriente"),
     "Rischio geopolitico e difesa", "Possibile aumento del premio per il rischio e attenzione a difesa, assicurazioni e rotte commerciali; intensità e direzione non sono automatiche."),
    (("dazi", "tariff", "trade", "commerc", "export", "import", "usa-cina", "usa cina", "catena di fornitura"),
     "Commercio e supply chain", "Possibile pressione su margini, prezzi e investimenti delle imprese esposte alle rotte o alle tariffe citate."),
    (("ue", "unione europea", "budget", "bilancio", "deficit", "debito", "bce", "inflazione", "crescita"),
     "Europa, crescita e policy", "Possibili riflessi su crescita, tassi e spread europei; verificare dati ufficiali e decisioni effettive."),
    (("cyber", "cyberattacc", "infrastruttur", "data centre", "intelligenza artificiale", "ia"),
     "Tecnologia e infrastrutture", "Tema di rischio/regolazione o investimento infrastrutturale; non equivale a una previsione direzionale sui titoli tech."),
    (("clima", "cop", "elettrific", "transizione", "carbone"),
     "Energia e transizione", "Possibili effetti di policy su utilities, reti e mix energetico, con tempi di attuazione spesso lunghi."),
]


def _headline(text):
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return ""
    first = lines[0]
    # Remove leading emoji/flag decoration while preserving the source wording.
    first = re.sub(r"^[^\wÀ-ÿ]+", "", first).strip()
    return first[:150]


def _classify(posts):
    combined = " ".join(p["text"].lower() for p in posts)
    findings = []
    for terms, title, explanation in _IMPLICATIONS:
        matched = [term for term in terms if term in combined]
        if matched:
            findings.append((title, explanation, matched[0]))
    return findings[:5]


def collect_geopolitical_context(timeout=12, limit=5):
    """Fetch recent public Telegram preview and return source-linked summaries."""
    response = requests.get(CHANNEL_URL, headers=HEADERS, timeout=timeout)
    response.raise_for_status()
    parser = _ISPIParser()
    parser.feed(response.text)
    # Telegram page includes multiple message blocks; deduplicate and retain latest.
    seen, posts = set(), []
    for post in reversed(parser.posts):
        if post["id"] in seen or not post["text"]:
            continue
        seen.add(post["id"])
        post["url"] = f"{CHANNEL_URL}/{post['id']}" if post["id"] else CHANNEL_URL
        post["headline"] = _headline(post["text"])
        if post["headline"]:
            posts.append(post)
    posts = posts[:max(1, int(limit))]  # reversed feed: newest first
    if not posts:
        raise ValueError("No public ISPI posts could be parsed")
    return {"source": "ISPI · Telegram pubblico", "url": CHANNEL_URL,
            "posts": posts, "implications": _classify(posts)}


def format_geopolitical_context(data):
    lines = ["\n\n🌐 GEOPOLITICA · ISPI (feed Telegram pubblico)"]
    lines.append("Sintesi dei post recenti; i collegamenti aprono il contenuto originale.")
    for post in data.get("posts", [])[:5]:
        excerpt = re.sub(r"\s+", " ", post["text"]).strip()
        if len(excerpt) > 420:
            excerpt = excerpt[:417].rsplit(" ", 1)[0] + "…"
        lines.append(f"• {post['headline']}\n  {excerpt}\n  Fonte: {post['url']}")
    implications = data.get("implications", [])
    lines.append("\nPossibili canali economici (lettura condizionale):")
    if implications:
        lines.extend(f"• {title}: {note}" for title, note, _ in implications)
    else:
        lines.append("• Nessun tema macro classificato con sufficiente chiarezza dai post recuperati.")
    lines.append("ISPI fornisce il quadro editoriale; le implicazioni sono inferenze del bot, non conclusioni attribuite all’ISPI né segnali di trading. Verificare articoli, dati e sviluppi.")
    return "\n".join(lines)
