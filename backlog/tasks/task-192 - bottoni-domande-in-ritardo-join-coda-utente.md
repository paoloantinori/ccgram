---
id: TASK-192
title: Bottoni delle domande in ritardo o assenti: la join aspetta la coda di tutti i topic
status: In Progress
assignee: []
created_date: '2026-12-26 21:30'
updated_date: '2026-12-27 19:00'
labels: [interactive, delivery, mac, usability]
milestone: m-0
dependencies: []
priority: high
ordinal: 19200
---

# Bottoni delle domande in ritardo o assenti

## Rilievo del maintainer (2026-12-26)

"Mi capita ancora, più spesso che no, che durante le interviste in cui ci sono da scegliere le opzioni nessuna bottoniera mi viene presentata." Giudizio del maintainer: allo stato attuale non è usabile. Ordine: verificare upstream, correggere in locale, provare insieme, poi eventualmente contribuire.

## Diagnosi (fable, 2026-12-26, log del ponte principale del Mac e codice a 312d719b)

Catena, con l'evidenza di ogni anello:

1. Su un tool_use interattivo `handle_new_message` prenota la modalità interattiva e poi attende `queue.join()` con tetto `_INTERACTIVE_QUEUE_JOIN_TIMEOUT_S = 90.0` (`handlers/messaging_pipeline/message_routing.py:235-241`).
2. La coda è per utente. `_ShardedUserQueue.join()` attende `_drained`, cioè il ledger `_unfinished` di tutti gli shard insieme (`message_queue.py:121-127` e `:224`). Gli shard sono per window_id, ma la join non li distingue.
3. Con molti agenti attivi la coda dell'utente non è quasi mai vuota: Telegram lascia passare circa un messaggio ogni 3 secondi nel gruppo, quindi l'attesa vale circa 3 secondi per ogni messaggio in coda di QUALSIASI topic.
4. Durante l'attesa il poller a 1 secondo, che potrebbe mostrare la bottoniera leggendo lo schermo, esce subito perché trova la finestra già prenotata (`handlers/polling/window_tick/apply.py:280`). Questo anello è letto nel codice, non provato dal vivo.
5. Se il maintainer risponde dal terminale durante l'attesa, alla fine della join la cattura non trova più la domanda, `handle_interactive_ui` torna False e la bottoniera non parte mai.
6. Effetto collaterale: `handle_new_message` gira in linea nel dispatch sequenziale del monitor, quindi per tutta l'attesa nessuna sessione riceve consegne nuove.

Caso dimostrativo (tempi UTC): sessione edfdfa5c, finestra 369e7a60, topic 263956. Domanda nel transcript alle 15:41:21.678 del 2026-12-24; "Set interactive mode" alle 15:41:22; risposta del maintainer (tool_result nel transcript) alle 15:41:40.808; nei 67 secondi successivi il log mostra solo "telegram send ok" per i topic 275590 e 275946 e nessun "Dispatching" per alcuna sessione; "Clear interactive mode" alle 15:42:29 senza alcun "Sending interactive UI"; alle 15:42:32 arrivano 31 righe di arretrato di tutte le sessioni.

Misura sul log dal 2026-11-21 (eventi "Set interactive mode" originati dal transcript, 37 in tutto): 16 bottoniere entro 8 secondi, 15 dopo 9-59 secondi, 6 mai inviate (attese di 4, 8, 67, 76, 154 e 460 secondi). Script di misura: `/tmp/auq_stats.py` sul Mac (da rigenerare se serve: abbina ogni Set con session_id al successivo "Sending interactive UI" della stessa finestra o al "Clear interactive mode" dello stesso thread).

Cause secondarie viste e NON coperte da questo task: il 2026-12-21 il processo è rimasto fermo 6 minuti (prima della priorità Interactive del 22/12) e poi `herdr agent list` è andato in timeout; i due casi del 2026-12-12 (76 e 154 secondi) non sono analizzati. Le centinaia di coppie set/clear a un secondo nel log sono notifiche generiche degli hook, non domande.

Non verificato: le domande poste come testo con elenco numerato (senza tool) non producono bottoni per scelta di progetto e non compaiono in questa misura; il log del ponte pilota hc non è stato letto.

## Upstream (verificato 2026-12-26)

upstream/main a ce4c307a (2026-11-30) ha lo stesso codice alle stesse righe: join per utente con tetto 90 s. Ricerca su issue e PR di alexei-led/ccgram: l'unico risultato sul tema è la PR #263 (merged 2026-09-23), cioè il tetto alla join portato dal fork (TASK-34). Nessuna correzione esistente da adottare.

## Correzione richiesta

Attendere solo il lavoro della finestra della domanda, non quello di tutti i topic dell'utente. Lo scopo della join resta: la bottoniera deve arrivare dopo i messaggi già in coda della STESSA finestra.

Vincoli da rispettare nel disegno:

- I contatori `unfinished` degli shard asyncio NON sono un'autorità affidabile: il commento a `message_queue.py:121-124` dice che restano fuori per le compensazioni drain/re-enqueue e per i dispatch fusi. Serve un ledger per finestra tenuto dalla facciata, aggiornato negli stessi punti di `_unfinished` (put_nowait, task_done con e senza task, merge con `extra_task_done`, percorsi di drain), oppure un'altra forma che il disegno giustifichi.
- Un task già estratto e in volo conta come lavoro della finestra finché non è consegnato.
- Il tetto di tempo resta, ma va rivalutato: 90 s per finestra è ancora un blocco globale del dispatch per una coda di una sola finestra lenta. Proporre il valore con la motivazione.
- Valutare se la prenotazione prima dell'attesa debba ancora zittire il poller (`apply.py:280`) o se durante l'attesa il poller possa servire la bottoniera; in ogni caso mai due bottoniere per la stessa domanda.
- Nessun cambio al comportamento a coda vuota (le 16 consegne entro 8 secondi devono restare tali).

## DoD

- Test che falliscono sul codice attuale: una coda con lavoro che non si svuota mai su un'ALTRA finestra non ritarda la bottoniera; il lavoro in coda o in volo della STESSA finestra la precede ancora; allo scadere del tetto si procede con l'avviso.
- Batteria completa, ruff, pyright sui file toccati, /simplify e code-review high sul diff finale, commit con marker Gates.
- Deploy su entrambi i ponti SOLO con il GO del maintainer, tramite ccgram-bridge-deploy.sh (push prima del --mac, restart manuale del demone sul Mac, verifica "extension loaded" e della riga di versione su entrambi). Nota: bird è fermo a dev247 e riceverebbe anche Gap A e Gap B di TASK-191.
- Prova dal vivo col maintainer: una domanda con opzioni mentre altri topic stanno consegnando; misurare Set -> "Sending interactive UI" sul log.
- Contributo upstream solo dopo la prova dal vivo: issue prima della PR, ricerca duplicati, /pstack:unslop. È un difetto di codice upstream, non una feature del fork.

## Note

- Residuo collegato: TASK-188 (debito accettato di TASK-34: "per-window join scope or concurrent dispatch"). Questo task ne realizza la prima metà; aggiornare TASK-188 a lavoro finito.

## Prova dal vivo (2026-12-26 sera, pilota hc Mac, post-deploy dev258)

GO del maintainer eseguito: deploy su tutti e tre i ponti (bird, Mac
produzione, Mac pilota) via contratto, extension verificata ovunque.
Prova con due sessioni reali nel gruppo pilota (topic di carico 247/t10
che genera paragrafi, topic domanda 250/t11 che chiama AskUserQuestion):

- finestra decisiva (UTC): contenuto proprio della domanda 21:50:05,
  21:50:14, 21:50:26, 21:50:29; QUATTRO consegne del topic di carico
  intrecciate nell'attesa (21:50:11, :18, :20, :23; 535+2960+2803+455
  char; la quinta, 21:49:17, precede il contenuto della domanda); "Sending
  interactive UI" per t11 alle 21:50:30. La bottoniera
  segue il contenuto proprio della finestra giusta e ignora il traffico
  altrui, che nel vecchio codice teneva la coda utente mai vuota.
- anche il round-robin fra i due topic e' visibile intrecciato: sano.
- Una bottoniera reale con opzioni resta in attesa nel topic "prova 192
  domanda": il maintainer puo' risponderla dal telefono come prova finale
  di usabilita'.

Rilievo collaterale scoperto montando la prova (grave per il flip, da
curare): gli hook dei terminali hc del pilota scrivono sulla session map
di PRODUZIONE (~/.ccgram) perche' il daemon hc del Mac non porta
CCGRAM_DIR nell'ambiente che re-inietta nei terminali. Effetto visto: il
pilota va in "Timed out waiting for session_map entry" alla prima
consegna e l'input pendente si perde finche' qualcuno non cura la mappa
(oggi fatto a mano, con backup). E' il gemello operativo del gate (8)
del TASK-72: prima del flip serve CCGRAM_DIR nel daemon hc del Mac (o
l'hook pilot-side), pena la perdita del primo input di ogni sessione.

## Issue upstream (2026-12-27)

Aperta: alexei-led/ccgram#432 (interactive prompts wait for the whole
per-user queue). Verifiche prima dell'apertura: upstream/main fermo a
ce4c307a con lo stesso codice, nessun fix; scansione duplicati fresca di
issue E PR aperte (niente sul tema; la PR #263 fusa era il tetto, gia'
noto); skeptic su tutte le affermazioni portanti del testo: 5/5 CONFERMATI
(i numeri ricalcolati dal log grezzo in modo indipendente dal verifier);
correzione accolta: le consegne straniere intrecciate sono quattro, non
cinque (sopra). PR solo se il maintainer upstream vuole la direzione.

## Stato al 2026-12-27 sera: cosa resta

Fix f8a2e84c in esecuzione su tutti e tre i ponti (bird dev263 dalle 12:16 CET del 27/12, Mac produzione e Mac pilota dev258 dal 26/12 sera; i commit fra 258 e 263 sono solo documentazione). Restano: (1) la conferma d'uso del maintainer dal telefono, cioè rispondere a una bottoniera vera mentre altri topic consegnano; (2) la risposta del maintainer upstream alla issue #432 (aperta, zero commenti al 27/12 18:52 CET), da cui dipende la PR; il ramo pr/interactive-join-window è già pubblicato sul fork. A conferma d'uso ricevuta il task si chiude lato fork e la parte upstream resta tracciata qui.

## Decisione del maintainer (2026-12-27 sera)

Aprire subito la PR upstream, senza aspettare risposta alla issue #432. La prova dal telefono del maintainer resta da fare: nessun'altra azione lato fork fino ad allora.
