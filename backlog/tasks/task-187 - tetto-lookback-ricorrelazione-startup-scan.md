---
id: TASK-187
title: Tetto al lookback della ricorrelazione (scansione startup lenta)
status: To Do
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
