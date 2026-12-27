---
id: TASK-188
title: Residui accettati del gruppo monitor (ex TASK-34/35/36/37)
status: To Do
assignee: []
created_date: '2026-12-22 18:05'
updated_date: '2026-12-22 18:05'
labels: [delivery, debt, monitor]
milestone: m-0
dependencies: []
priority: low
ordinal: 18800
---

# Residui accettati del gruppo monitor

## Contesto

Aperto dalla triage del backlog 2026-12-22 chiudendo TASK-34/35/36/37 (tutti
spediti il 2026-09-20): ogni file portava un FOLLOW-UP accettato come debito
di design in sede di review. La regola delle raccomandazioni impone che quei
residui abbiano una casa; questo task la e'. Nessuno blocca nulla oggi:
sono tutti bounded e coscienti.

## I residui

1. (ex 34) La join bounded da 8s tassa comunque la dispatch sequenziale
   globale una volta per evento interattivo mentre un backlog SANO drena
   (facciata per-user, un worker sequenziale, budget retry fino a 300s: un
   burst di 20 messaggi drena 20-62s); un prompt inviato dopo una join
   scaduta puo' lampeggiare e sparire quando il backlog consegna e pulisce
   il messaggio interattivo. Fix strutturale: scope per-window della join o
   dispatch concorrente.
2. (ex 35) La force-completion ignora purge_complete: una barriera il cui
   purge continuava a fallire puo' ritirarsi con lavoro pre-skip ancora in
   coda; la finestra di doppio guasto e' 600s e il lavoro accodato e'
   bounded, quindi vince la liveness, ma il fix completo e'
   purge-then-complete alla scadenza.
3. (ex 36) Nessuno ri-binda TrackedSession.file_path per una sessione viva
   dopo un cambio di path reale: /skip manuale e
   _settle_all_sessions_at_eof continuano a usare il path tracked stantio;
   la rebind spetta alla machineria di adoption. Inoltre il throttle piatto
   di 30s dopo un singolo None transitorio ritarda la formazione della
   barriera mentre la fonte continua a essere letta.
4. (ex 37) Uno stop utente dentro la finestra di 300s esce con codice 1
   invece del codice segnale: restart.sh puo' riavviare un servizio fermato
   di proposito; bounded alla finestra e preferibile allo zombie.

## Criterio di lavoro

Nessuna scadenza: si apre un turno dedicato solo se uno dei quattro si
manifesta in campo (burst interattivi lenti, barriere che ritirano lavoro,
/skip su path cambiati, restart indesiderati dopo uno stop). Il punto 1 e'
il piu' probabile a farsi sentire con l'uso intenso del pilota.

## Aggiornamento 2026-12-27 (TASK-192)

La prima metà del punto 1 è realizzata: con f8a2e84c la join prima della bottoniera aspetta solo la coda della finestra della domanda, non quella di tutti i topic dell'utente. Resta come residuo accettato la seconda metà (dispatch concorrente): durante l'attesa della propria finestra il monitor continua a non distribuire gli altri messaggi.

## Decisione del maintainer (2026-12-27 sera)

Tutti i residui minori aperti (188, 189, 190, 63, 64, 67, 70, 71) vanno fatti da zai in ordine di priorità, dopo la correzione del punto (8 bis) di TASK-72.
