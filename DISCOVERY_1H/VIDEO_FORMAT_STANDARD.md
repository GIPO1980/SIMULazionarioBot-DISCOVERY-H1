# Protocollo video SIMULazionario — regole vincolanti

Questa scheda sostituisce ogni precedente istruzione incompatibile sul disclaimer e sul formato dei video.

## 1. Master audiovisivo ufficiale del disclaimer

L'unico master è:

`media/videos/intro/disclaimer/disclaimer_laboratorio_definitivo_360p.mp4`

La sua README nella stessa cartella è la fonte canonica di identificazione e uso.

- È l'apertura obbligatoria di **ogni** video SIMULazionario.
- Va riprodotto integralmente, come primo contenuto, prima di sigla, personaggi, giornali, notizie, rubriche o altre scene.
- Il file deve essere usato direttamente, senza tagli, ricodifica, compressione, conversione, sovrascrittura o sostituzione.
- Non generare, archiviare o usare master alternativi del disclaimer.
- Il comando Telegram `/video` deve inviare questo MP4 ufficiale, non il vecchio disclaimer testuale goliardico.
- In caso di master non disponibile, segnalare l'errore: non inviare una copia alternativa.

## 2. Standard universale MP4: 360p

**Ogni MP4 generato, esportato, consegnato o archiviato per SIMULazionario deve rispettare lo standard 360p.** La regola si applica a intro, personaggi, giornali, animazioni, scene, episodi, trailer, clip, proiezioni e video finali, senza eccezioni implicite.

- Formato contenitore: MP4.
- Risoluzione: 360p; per il formato landscape di riferimento, 640×360.
- Mantenere le proporzioni del contenuto; se necessario usare bande di riempimento, senza deformare soggetti, testi o grafici.
- Codifica compatibile con dispositivi mobili e Telegram (H.264 video e AAC audio quando presenti).
- Controllare risoluzione effettiva, durata e presenza/sincronizzazione delle tracce audio-video prima dell'archiviazione o pubblicazione.
- Non conservare copie 720p o risoluzioni superiori come output standard. Un'eventuale eccezione richiede il consenso esplicito e preventivo dell'utente.
- La regola di esportazione a 360p **non autorizza mai a ricodificare il master del disclaimer**: quel file va riutilizzato byte-per-byte.

## 3. Archiviazione e verifica

- Conservare gli originali sorgente non MP4 separatamente quando necessari al processo creativo; ogni MP4 finale/archiviato resta 360p.
- Non sovrascrivere master o originali.
- Verificare i file reali con metadati multimediali, non dedurre la risoluzione dal nome del file.
- Se una pipeline non può garantire 360p o non può verificare il risultato, fermare l'esportazione/archiviazione e dichiarare il limite.

Queste regole sono tassative e restano attive fino a un consenso esplicito dell'utente che le modifichi.


## 4. Procedura universale di recupero e riuso degli asset creativi approvati

Questa procedura è obbligatoria prima di **ogni** nuova istanza creativa che generi, modifichi o assembli immagini, personaggi, animazioni, video o video con audio per SIMULazionario.

### 4.1 Ricerca prioritaria: non chiedere upload già disponibili

Prima di chiedere all'utente qualsiasi file, cercare nell'ordine:
1. Repository GitHub del progetto, branch attivo e storico/commit pertinenti: Character Bible, schede personaggio, template, cartelle `assets/characters/`, `media/`, `media/videos/`, `audio/` e relativi manifest/README.
2. Archivi e riferimenti già collegati agli strumenti creativi (inclusa la libreria HeyGen), identificativi degli asset e progetti/sessioni precedenti.
3. File e riferimenti già condivisi nelle conversazioni precedenti, incluse le approvazioni esplicite dell'utente.

Cercare anche con nomi alternativi, soprannomi, descrizioni, data, commit e varianti del personaggio. Non limitarsi alla ricerca testuale nel branch corrente: verificare i percorsi e, quando necessario, lo storico Git e gli asset allegati alle issue/PR.

**Non chiedere di ricaricare un asset finché queste fonti non sono state controllate.** Se una fonte non è accessibile, dichiarare precisamente quale verifica non è stato possibile completare; non concludere che l'asset non esista.

### 4.2 Registro di identità e approvazioni

Per ogni personaggio distinguere e mantenere separati:
- template/immagine master e sue varianti;
- reference per volto, corpo, costume e accessori;
- rig, parametri e animazioni del volto (occhi, bocca, espressioni);
- voce/persona vocale approvata;
- registrazione audio originale, ritaglio approvato e singole battute;
- output di prova e output finali.

Registrare per ciascun elemento, quando disponibile: percorso o asset ID, fonte, versione/commit, hash, data, stato (bozza, test, approvato, superato) e approvazione dell'utente. Un riferimento vocale, una voce clonata e un file audio già renderizzato sono elementi distinti: non confonderli né sostituirli l'uno con l'altro.

### 4.3 Riuso e modifiche circoscritte

- Riutilizzare esattamente gli elementi già approvati, senza rigenerarli inutilmente e senza sostituirli con equivalenti solo simili.
- Modificare esclusivamente ciò che l'utente ha chiesto. Esempio: rimuovere uno sfondo marino superfluo mantenendo identità, volto, corpo, costume e template validato del personaggio.
- Per una battuta già registrata e approvata, riutilizzare il ritaglio audio esistente se corrisponde esattamente al testo richiesto. Per una nuova battuta, usare la voce approvata e conservarne pronuncia, accento, timbro e stile.
- Se il materiale approvato non è rintracciabile o non è tecnicamente riutilizzabile, fermarsi e spiegare il preciso ostacolo prima di chiedere un nuovo upload o proporre una sostituzione.

### 4.4 Prova, approvazione e conservazione

- Produrre prima una prova autonoma, scaricabile e chiaramente identificata come TEST.
- Specificare quali asset preesistenti sono stati riutilizzati e quali elementi sono stati modificati o generati ex novo.
- **Uso in demo senza pre-approvazione del singolo asset:** se un elemento creativo (incluso un audio) è già disponibile e serve a realizzare la demo richiesta, procedere direttamente al suo utilizzo. Non bloccare il lavoro e non chiedere un'approvazione preventiva separata per quell'elemento. La disponibilità e l'uso in una demo non equivalgono, da soli, all'approvazione definitiva del singolo asset.
- **Approvazione implicita tramite approvazione dell'output:** quando l'utente approva esplicitamente il risultato complessivo della demo, tale approvazione convalida implicitamente anche gli elementi che lo compongono e che sono stati effettivamente usati per generarlo (immagini, animazioni, audio, voce, montaggio e relativi parametri), salvo riserve espresse dall'utente. Non chiedere quindi approvazioni ripetute elemento per elemento dopo che l'output è stato approvato.
- Fino all'approvazione dell'output, identificare e conservare la versione come TEST/bozza; non etichettare i singoli elementi come approvati in via definitiva. Dopo l'approvazione dell'output, aggiornare il registro degli asset indicando che la convalida deriva dall'approvazione complessiva della demo e collegandola alla versione esatta.
- Conservare originali, ritagli e versioni precedenti separatamente. Vietato sovrascrivere o cancellare un master approvato.
- Dopo l'approvazione dell'output, archiviare la demo come variante versionata, aggiornando il registro degli asset e i riferimenti di progetto.

### 4.5 Controllo finale audio-video

Prima di consegnare verificare che la clip contenga il personaggio corretto, l'animazione richiesta, la traccia audio corretta e il numero esatto di pronunce richiesto. Controllare sincronizzazione labiale, inizio/fine del ritaglio, assenza di doppioni, durata e specifiche MP4 360p della sezione 2. Se una verifica fallisce, non presentare il risultato come pronto o approvato.

Questa procedura è universale e prevale su qualsiasi richiesta operativa di rigenerare da zero quando esistono già asset approvati riutilizzabili. Non modifica le regole del disclaimer ufficiale né autorizza modifiche ai master protetti.
