# SIMULazionario

Bot Telegram per analisi di mercato su richiesta. Non invia ordini e non gestisce portafogli.

## Architettura corrente

L'architettura dati operativa in consolidamento è **MSCYF**:

- **DEF1d su MEGA**: storico Daily e 1H per trend e contesto.
- **M1WEEK su MEGA**: archivio ricorrente M1; gli scanner leggono soltanto le barre canoniche.
- **Adapter e bridge MSCYF**: accesso read-only, stato listing, serie Daily/M1 e provenienza.
- **Interrogatore online**: usa il provider già presente nel progetto per dati temporanei; il fallback automatico è ancora da integrare.
- **Telegram**: coordina scanner specialistici e report.
- **MATH8 → Tensor Engine → WAE → MRC Core**: livelli evolutivi distinti; MRC Olistica resta SHADOW-only.

La documentazione normativa è [ARCHITETTURA.TXT](ARCHITETTURA.TXT). La roadmap e gli stati verificati sono descritti in quel documento.

## Stato effettivo

- DEF1d è stata pubblicata su MEGA e riletta con SHA-256 coincidente.
- M1WEEK contiene una base canonica e uno staging separato. Le nuove barre non certificate non sono input scanner.
- Adapter e bridge MSCYF sono stati verificati in Termux, ma non sono ancora integrati nel repository né nel runtime Render.
- Il runtime Render noto serve attualmente `main`; il collegamento read-only a MEGA non è ancora operativo/verificato.
- Nel branch della PR #79 è presente `/online`, interrogazione esplicita temporanea; non è ancora il fallback automatico MSCYF.
- La PR #79 resta aperta e non unita. I workflow devono essere risolti prima del consolidamento.

## Timeframe e dati

Daily/1H forniscono lo storico; M1 è la granularità intraday operativa canonica. 5m/1h possono essere derivati da M1 quando necessari a uno scanner; 60m/4h da dati orari e Weekly dal Daily quando richiesto. Barre chiuse, sessioni, calendari, timestamp, gap, duplicati e provenienza devono essere rispettati. M1 OHLCV non equivale a tick o order flow.

Nessuna barra NOT_CERTIFIED viene promossa automaticamente. I dati online sono temporanei e non sovrascrivono lo storico MEGA.

## Grafici — impaginazione congelata

L'impaginazione approvata di ogni grafico deve restare invariata: canvas, dimensioni, proporzioni, aree di plot, logo, legenda, colori, font, gerarchia visiva e disposizione non si modificano. Gli scanner e i rispettivi grafici devono condividere la stessa serie e lo stesso timeframe. È consentito aggiornare la sorgente dati, non ridisegnare i grafici.

## Roadmap

1. Collegamento read-only Render → MEGA.
2. Resolver MSCYF e fallback online automatico per ticker fuori catalogo.
3. Scanner collegati a Daily/1H e M1 canonici, con M1 decisionale.
4. Grafici allineati agli scanner senza modifiche di impaginazione.
5. Workflow e test superati.
6. Merge PR #79 su `main`.

Nessun deploy LIVE è implicito. Nessuna modifica diretta a `main` prima del merge approvato.
