# Master strumenti, YEAR_ZERO e raccolta prezzi

Il master contiene 40 componenti FTSE MIB, 60 FTSE Italia Mid Cap, 27 azioni USA, sette indici (FTSE MIB, FTSE Italia Mid Cap, Dow Jones, S&P 500, Nasdaq Composite, DAX, EURO STOXX 50) e nove materie prime riprese dalla sezione Tempo Reale BNP Paribas: Brent, WTI, gas naturale, oro, argento, rame, platino, palladio e benzina RBOB.

Ogni materia prima ha etichetta BNP, ticker Yahoo Finance futures, simbolo Stooq candidato e unità di quotazione. Le associazioni Stooq sono marcate candidate finché il feed non restituisce un CSV valido: non si presume che un simbolo esista solo perché segue una convenzione.

Il collector richiede barre Yahoo a 5 minuti per azioni, indici e materie prime. Per le materie prime, se Yahoo non fornisce una nuova barra, tenta Stooq come fallback **giornaliero**: tale dato non viene mai presentato come intraday e non incrementa la freschezza 5m. Le nuove osservazioni sono aggiunte a `data/equity_price_history.jsonl`; il master conserva l'ultimo prezzo valido.

YEAR_ZERO non inventa prezzi delle materie prime: i nove strumenti sono registrati come PENDING finché non arriva una quotazione valida da Yahoo o Stooq. /statoprezzi mostra la copertura separata.


## Populated baseline snapshot — 27 November 2026

The Year Zero registry contains a priced baseline for all 143 registered instruments (40 FTSE MIB, 60 FTSE Italia Mid Cap, 27 US equities, 7 indices and 9 BNP Paribas commodity benchmarks). The nine commodity futures were populated from Yahoo Finance delayed quotes for the 26 November 2026 session; each row preserves its native USD unit and the quote's US-market timestamp. The append-only `data/equity_price_history.jsonl` is seeded with one Year Zero observation per instrument (143 records). This is a starting snapshot, not a fabricated one-year backfill; subsequent collector runs append new observations as markets publish them. Stooq commodity symbols remain candidate mappings until the feed independently validates them.


## Reconciliation: master 161 vs YEAR_ZERO 143

The 143-instrument YEAR_ZERO cohort is the reference baseline, not a deletion filter. The current master retains 18 supplemental instruments (17 PREMIUM and BABA/USA), so its correct total is 161. All 143 baseline identities are present in the master. The append-only price history currently contains 1,024 records across 143 distinct tickers; these records, all source timestamps, and all later observations must remain intact. The exact supplemental ticker/ISIN list and retention/versioning rules are documented in [Catalog reconciliation](docs/catalog-reconciliation-143-161.md).
