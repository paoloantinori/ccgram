---
id: TASK-187
title: Tetto al lookback della ricorrelazione (scansione startup lenta)
status: Done (verdetto 2026-12-24: non giustificato, misura 71 s)
assignee: []
created_date: '2026-12-22 16:27'
updated_date: '2026-12-22 16:27'
labels: [performance, startup, mac]
milestone: m-0
dependencies: [TASK-77]
priority: high
ordinal: 18700
---

# Tetto al lookback della ricorrelazione

## Contesto

Aperto su ordine del maintainer (inoltrato da zai-local-ai) il 2026-12-22
sera. TASK-74 copre la migrazione hc; questo task traccia il fix della
scansione startup come lavoro proprio, con i dati del 2026-12-22 collegati.

Il 2026-12-22 il bridge principale del Mac e' rimasto sordo ~90 min dopo un
restart. Due cause distinte accertate in giornata:

1. COLLISIONE CMDLINE: ccgram-hc-ensure lanciava il pilota con cmdline
   identica al bridge di produzione e il guard del bot principale si
   uccideva da solo. Fix Mac applicato da local_ai: lancio tramite wrapper
   ~/.local/bin/ccgram-hc-run (cmdline diversa), ensure sistemato, copie
   di staging riallineate.
2. CARESTIA DI CPU: il bridge girava a priorita' 4 (ProcessType Background)
   sotto carico 46-70. Fix applicato dal maintainer alle 16:03:
   ProcessType Interactive su entrambi i plist live (PRI 4 -> 37; avvio
   27+ min -> 6 s al restart del pilota delle 16:09).

La parte che la priorita' NON risolve: la scansione di ricorrelazione puo'
restare lenta perche' e' bound sulle attese per file, non sulla CPU.

## Dati di misura (zai-local-ai, 2026-12-22, stack py-spy)

- Projects dir: 2498 file / 7,4 GB.
- Attese per-file a EOF; 3,4 s di CPU in 40 min: NON parse-bound.
- Scansione osservata ~90 min a priorita' Interactive (dato riportato da
  zai-local-ai; da riconciliare con la misurazione controllata post-reboot
  di TASK-77, perche' l'avvio del pilota post-Interactive delle 16:09 ha
  consegnato la prima consegna in 6 s).
- Lo stack py-spy e' versionato nel repo local_ai:
  `/Users/pantinor/data/repo/personal/local_ai/claudedocs/pyspy-ccgram-stall-20261222.txt`
  (commit c4fcdfc sul master di local_ai). Originale non versionato sul Mac
  in ~/pyspy-ccgram-20261222.txt.

## Ipotesi tecnica

`_correlate_unindexed` (def a `src/ccgram/session_protocol/service.py:845`,
corpo ~868). Alla ricorrelazione con `since` impostato chiama
`source.scan(0, source.consumed, newest_first=True)`: rilegge il file
intero da offset 0. Il tetto al lookback = limitare l'offset di partenza
(o la finestra) di quella scansione.

## Baseline dai log passati (2026-12-22 sera, pre-reboot)

Finestra Starting -> prima consegna "telegram send ok" nel log datato del
bridge principale del Mac (UTC; misura proxy: include anche il tempo in cui
non c'e' niente da consegnare, quindi e' un limite SUPERIORE della sola
scansione):

| restart (UTC) | delta |
|---|---|
| 2026-12-11 14:21 | 110 s |
| 2026-12-14 05:37 | 87 s |
| 2026-12-15 21:14 | 461 s |
| 2026-12-16 10:24 | 6596 s (~110 min) |
| 2026-12-16 12:11 | 201 s |
| 2026-12-22 11:26 | 11755 s (~3h16) |
| 2026-12-22 14:16 | 1538 s (~26 min; il restart pre-Interactive dell'incidente) |
| 2026-12-22 15:03 | 41 s (unico restart post-Interactive, 16:03 CET) |

Distribuzione fortemente bimodale: tipico sotto i ~500 s, ma code multi-ora
riprovate due volte in sei giorni + quella dell'incidente. I 41 s
post-Interactive NON chiudono la questione: un restart a caldo con watermark
caldi dice poco di una scansione fredda post-reboot. La misura controllata
del reboot (punto 1) resta l'arbitro.

Nota di coerenza: l'handoff del 2026-12-22 citava "avvio 6 s" post-Interactive;
la misura odierna sul log del bridge principale dà 41 s alla prima consegna.
Il "6 s" era un marker diverso (probabilmente l'avvio del pilota). Vale 41 s.

## Confronto upstream (2026-12-22 sera)

Il difetto ESISTE in alexei-led/ccgram HEAD: upstream/main porta
`_correlate_unindexed` con la stessa `source.scan(0, source.consumed,
newest_first=True)` a `src/ccgram/session_protocol/service.py:858` (verificato
con git grep sul remote aggiornato). Se il tetto al lookback si implementera',
il contributo upstream e' possibile e segue la regola permanente: issue prima
di ogni PR, mai feature del fork, accordo esplicito del maintainer per aprire.

## Checklist

1. La misurazione post-reboot di TASK-77 decide la severita': finestra
   Starting -> prima consegna "telegram send ok" nel log del bridge
   principale. Secondi = era tutta carestia di CPU, chiudi questo task
   come non giustificato. Decine di minuti = il tetto e' giustificato,
   punto 2.
2. Implementare il tetto con i gate completi (repo rule: /simplify +
   code-review high + tests; commit con marker Gates:).
3. Upstream: verificare se il difetto esiste in alexei-led/ccgram
   (confrontare il codice della ricorrelazione con l'HEAD upstream). Se
   esiste: contribuzione SOLO via issue prima di ogni PR (direttiva
   2026-10-08) e mai proporre feature o seam del fork upstream senza
   accordo esplicito del maintainer (direttiva 2026-08-31).

## Note

- TASK-77 possiede la misurazione controllata; TASK-182 e' il sibling
  cronico (CPU idle del polling; cita py-spy come strumento di evidence,
  non traccia questa scansione).
- Fix Mac di riferimento gia' applicati il 2026-12-22: plist Interactive
  (ore 16:03), wrapper ccgram-hc-run in ccgram-hc-ensure.

## Verifica di meccanismo (2026-12-24, prima dell'issue upstream)

Letti scan/_line_windows sul codice (identico in upstream): la ricorrelazione
con since legge ALL'INDIETRO da fine file e si ferma alla finestra piu'
vecchia del delivery pendente ("a caller that stops early reads only the
windows it took"). Il costo file-intero-da-zero NON e' quindi il meccanismo
delle finestre pluriorarie: il sospetto si sposta sulla passeggiata startup
sui molti file (2498) con attese a EOF. L'issue upstream si apre DOPO la
misurazione post-reboot di TASK-77, quando il percorso caldo e' inchiodato:
aprire ora significherebbe dichiarare un meccanismo non provato. Nessun
duplicato aperto upstream sul tema (ricerca del 24/12 fatta).

## Verdetto (2026-12-24): CHIUSO come non giustificato

La misura controllata esiste: reboot reale del 23/12 17:09 CET, finestra
fredda Starting -> prima consegna (kind=message) = 71 secondi sul bridge
principale, con priorita' Interactive. La regola del punto 1 della
checklist e' netta: secondi = era tutta carestia di CPU, il tetto non
serve. Chiudo.

Caveat onesti che restano a verbale:
- le finestre pluriorarie del 22/12 erano riavvii a caldo in giornata
  (il giorno della carestia sotto carico 46-70), non boot: la bimodalita'
  resta attribuita a quel regime, non spiegata da questo task;
- la lettura del codice (24/12) mostra la ricorrelazione gia' limitata
  all'indietro per costruzione: il sospetto file-intero-da-zero era
  infondato;
- l'issue upstream e' di conseguenza ritirata: nessun meccanismo provato
  da riportare. Se una futura finestra controllata dovesse tornare a
  decine di minuti, si riapre da qui con i candidi gia' scritti.

I dati py-spy e la baseline dei log restano in questo file come cronaca.
