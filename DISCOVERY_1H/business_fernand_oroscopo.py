# -*- coding: utf-8 -*-
"""
BUSINESS - Oroscopo di Fernan Dalio
Contenuto ufficiale approvato il 30 dicembre 2026.
Le pose sono abbinate in ordine inverso: posa = 13 - configurazione.
"""

VERSION = "1.0.0"
PROJECT = "BUSINESS"
CHARACTER = "Fernan Dalio"

DISCLAIMER_TITLE = "DISCLAIMER — ATTENZIONE, ASTROLOGIA FINANZIARIA!"

DISCLAIMER = (
    "Fernan Dalio, tabaccaio di professione ma astrologo della Borsa "
    "per irresistibile vocazione, ci propone la sua riflessione finale "
    "sulle analisi delle pagine precedenti, eleggendo il SEGNO DEL GIORNO! "
    "Le sue previsioni nascono dall'incontro fra trendline, Fibonacci, "
    "medie mobili, indicatori e volumi… con una piccola, inevitabile "
    "interferenza astrale. "
    "L'oroscopo è puramente ironico e non costituisce consulenza finanziaria, "
    "sollecitazione all'investimento né garanzia di risultati. "
    "Le decisioni spettano sempre al lettore, che non potrà rivalersi "
    "né sulle stelle né su Fernan!"
)

CONFIGURATIONS = (
    {
        "number": 1,
        "sign": "Ariete",
        "symbol": "♈",
        "configuration": "Rottura rialzista confermata",
        "evidence": (
            "Superamento della trendline/resistenza, chiusura valida, "
            "volumi e indicatori coerenti."
        ),
        "headline": "ARIETE: ALLA CARICAAA!",
        "comment": (
            "Le stelle sono favorevoli, ma stavolta anche i volumi "
            "sembrano d'accordo!"
        ),
    },
    {
        "number": 2,
        "sign": "Toro",
        "symbol": "♉",
        "configuration": "Rottura ribassista confermata",
        "evidence": (
            "Perdita del supporto, chiusura sotto il livello, "
            "volumi e indicatori coerenti."
        ),
        "headline": "TORO: L'ECCEZIONE CHE CONFERMA LA REGOLA!",
        "comment": (
            "Le APPARENZE INGANNANO e stavolta non è sinonimo di BULLISH!"
        ),
    },
    {
        "number": 3,
        "sign": "Gemelli",
        "symbol": "♊",
        "configuration": "Ritracciamento rialzista",
        "evidence": (
            "Prezzo in correzione verso supporto, trendline o Fibonacci, "
            "con ripresa della pressione compratrice."
        ),
        "headline": "GEMELLI: DUE ANIME, UN SOLO TITOLO!",
        "comment": (
            "Una candela mi dice compra, l'altra aspetta. "
            "Per fortuna c'è Fibonacci a fare da arbitro!"
        ),
    },
    {
        "number": 4,
        "sign": "Cancro",
        "symbol": "♋",
        "configuration": "Ritracciamento ribassista",
        "evidence": (
            "Risalita verso resistenza, trendline o Fibonacci, "
            "con ripresa della pressione venditrice."
        ),
        "headline": "CANCRO: SI TORNA NEL GUSCIO!",
        "comment": (
            "Sembrava una ripartenza, invece era soltanto il mercato "
            "che prendeva la rincorsa... al contrario!"
        ),
    },
    {
        "number": 5,
        "sign": "Leone",
        "symbol": "♌",
        "configuration": "Inversione rialzista",
        "evidence": (
            "Cambio della struttura dei massimi/minimi, reazione sul "
            "supporto e conferme di momentum e volumi."
        ),
        "headline": "LEONE: RUGGISCE IL TORO!",
        "comment": (
            "Il re è tornato sul trono! Ma prima voglio vedere "
            "se i volumi gli pagano l'affitto!"
        ),
    },
    {
        "number": 6,
        "sign": "Vergine",
        "symbol": "♍",
        "configuration": "Inversione ribassista",
        "evidence": (
            "Perdita della struttura rialzista, reazione negativa "
            "su resistenza e conferme degli indicatori."
        ),
        "headline": "VERGINE: QUI NON TORNA QUALCOSA!",
        "comment": (
            "Ho controllato EMA, MACD e RSI. Non è paranoia: "
            "qualcosa sta cambiando davvero!"
        ),
    },
    {
        "number": 7,
        "sign": "Bilancia",
        "symbol": "♎",
        "configuration": "Accelerazione del trend",
        "evidence": (
            "Aumento della pendenza del canale, allontanamento "
            "dalle medie e volumi coerenti."
        ),
        "headline": "BILANCIA: EQUILIBRIO… FINCHÉ DURA!",
        "comment": (
            "Il mercato ha perso la pazienza. "
            "Io ho perso il cappuccino!"
        ),
    },
    {
        "number": 8,
        "sign": "Scorpione",
        "symbol": "♏",
        "configuration": "Esaurimento del trend",
        "evidence": (
            "Perdita di forza, divergenze, difficoltà a superare "
            "livelli strutturali o estensioni Fibonacci."
        ),
        "headline": "SCORPIONE: IL VELENO È NEL DETTAGLIO!",
        "comment": (
            "Il prezzo continua a salire, ma il motore tossisce. "
            "Non sarà mica arrivata la riserva?"
        ),
    },
    {
        "number": 9,
        "sign": "Sagittario",
        "symbol": "♐",
        "configuration": "Compressione in preparazione di una rottura",
        "evidence": (
            "Canale convergente, oscillazioni ridotte "
            "e contrazione dell'attività."
        ),
        "headline": "SAGITTARIO: FRECCIA IN CANNA!",
        "comment": (
            "Il mercato sta caricando il colpo. "
            "Peccato che non abbia ancora deciso il bersaglio!"
        ),
    },
    {
        "number": 10,
        "sign": "Capricorno",
        "symbol": "♑",
        "configuration": "Falsa rottura",
        "evidence": (
            "Superamento temporaneo di un livello seguito da rientro "
            "nel canale o sotto la resistenza."
        ),
        "headline": "CAPRICORNO: LA VETTA ERA UN MIRAGGIO!",
        "comment": (
            "Avevamo già stappato lo spumante. "
            "Adesso ci tocca rimettere il tappo!"
        ),
    },
    {
        "number": 11,
        "sign": "Acquario",
        "symbol": "♒",
        "configuration": "Consolidamento laterale",
        "evidence": (
            "Prezzo compreso tra supporto e resistenza, "
            "senza direzione strutturale prevalente."
        ),
        "headline": "ACQUARIO: ACQUA IN BOCCA E PREZZI FERMI!",
        "comment": (
            "Il titolo non si muove. Almeno oggi non devo inseguire nessuno!"
        ),
    },
    {
        "number": 12,
        "sign": "Pesci",
        "symbol": "♓",
        "configuration": "Divergenza prezzo-indicatori",
        "evidence": (
            "Prezzo e RSI/MACD mostrano comportamenti divergenti, "
            "con eventuali segnali di conferma strutturale."
        ),
        "headline": "PESCI: OGNUNO NUOTA PER CONTO SUO!",
        "comment": (
            "Il prezzo va a nord, gli indicatori a sud. "
            "Fernan ha deciso: oggi non fa il bagnino!"
        ),
    },
)

FINAL_SIGNATURE = (
    "Cari investitori, io vi ho avvertiti. Le stelle non fanno miracoli, "
    "Fibonacci non legge il futuro e il mercato non conosce il mio conto corrente!"
)

CHARACTER_SIGNATURE = (
    "Fernan Dalio — Tabaccaio di professione. "
    "Astrologo della Borsa per vocazione. Investitore per ostinazione."
)


def get_configuration(number):
    """Restituisce la configurazione numerata da 1 a 12."""
    if not isinstance(number, int) or not 1 <= number <= 12:
        raise ValueError("Configurazione ammessa: da 1 a 12.")
    return CONFIGURATIONS[number - 1]


def get_pose_number(configuration_number):
    """Abbinamento inverso delle dodici pose originali."""
    get_configuration(configuration_number)
    return 13 - configuration_number


def get_daily_sign(configuration_number):
    """Restituisce segno, battuta e posa per la configurazione scelta."""
    item = get_configuration(configuration_number)
    return {
        **item,
        "pose_number": get_pose_number(configuration_number),
    }


def validate():
    assert len(CONFIGURATIONS) == 12
    assert len({x["sign"] for x in CONFIGURATIONS}) == 12
    assert len({x["symbol"] for x in CONFIGURATIONS}) == 12
    assert [get_pose_number(n) for n in range(1, 13)] == list(range(12, 0, -1))
    assert get_daily_sign(1)["pose_number"] == 12
    assert get_daily_sign(12)["pose_number"] == 1
    assert "tabaccaio di professione" in DISCLAIMER
    assert all(x["headline"] and x["comment"] for x in CONFIGURATIONS)
    return True


if __name__ == "__main__":
    validate()
    print("BUSINESS FERNAN OROSCOPO: TEST SUPERATI")
    print("VERSIONE:", VERSION)
    print("CONFIGURAZIONI:", len(CONFIGURATIONS))
    print("ABBINAMENTO POSE: 12 -> 1")
