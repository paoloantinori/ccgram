---
id: TASK-193
title: Checkout del Mac fuori ramo con lavoro non salvato: il deploy standard non funziona più
status: In Progress
assignee: []
created_date: '2026-12-27 19:20'
updated_date: '2026-12-27 19:20'
labels: [deploy, mac, hygiene]
milestone: m-0
dependencies: []
priority: high
ordinal: 19300
---

## Cosa ho trovato (fable, 2026-12-27 sera, verificato via ssh)

Il checkout del Mac da cui il contratto di deploy installa il ponte (`~/data/repo/personal/ccgram`) non è su `fork/main`. Il reflog dice: il 2026-12-19 alle 11:35 CET qualcuno ha fatto `checkout` da `fork/main` a un ramo locale `task-240-positive-presence`; il 2026-12-22 alle 11:08 CET lo script di deploy ha eseguito `pull --ff-only origin fork/main` DENTRO quel ramo, portandolo a 37275e48. Da allora il ramo è fermo lì. Il `fork/main` locale del Mac è 23 commit indietro (72622b0a).

L'albero di lavoro contiene modifiche non committate a tre file, datate 19 dicembre: `src/ccgram/multiplexer/herdr.py`, `src/ccgram/multiplexer/reconciliation.py`, `tests/ccgram/test_herdr_backend.py` (137 righe aggiunte, 14 tolte). Il contenuto è una quarantena dei record herdr ambigui con una conferma di presenza positiva (`confirm_window_present`, `_positive_presence_lookup`, `_log_quarantine_change`). Il ramo non esiste né su bird né sul remoto. Nessun task di questo backlog porta il numero 240 e non ho trovato l'autore: resta ignoto.

## Perché conta

1. Il lavoro esiste in una sola copia non committata. Copia di sicurezza messa nel repo: `backlog/drafts/mac-task-240-positive-presence.patch` (sha256 che inizia per f48449d777695d6b, base 37275e48). La patch non si applica più a `fork/main` attuale: `reconciliation.py` è cambiato con TASK-73.
2. Il passo `--mac` di `ccgram-bridge-deploy.sh` non può più funzionare: il pull fast-forward su un albero sporco con file toccati da commit successivi fallisce. I deploy del 24 e del 26 dicembre sul Mac sono stati fatti aggirando il contratto: la ricevuta di uv indica come sorgente `/tmp/ccgram-deploy-clean`. I ponti del Mac girano comunque il codice giusto (dev258, verificato: `join_window_or_all` presente nel pacchetto installato, "extension loaded" su entrambi i log alle 21:43 UTC del 26/12), ma la prossima persona che lancia lo script standard troverà un errore o, peggio, un Mac rimasto indietro senza accorgersene.

## Da decidere (maintainer)

Cosa fare del lavoro "positive presence": integrarlo (va riportato su `fork/main` attuale, con i gate completi), parcheggiarlo (resta la patch qui), oppure scartarlo.

## Da fare dopo la decisione

- Sul Mac: salvare le modifiche in un commit sul loro ramo (o scartarle se così deciso, solo con conferma esplicita), poi rimettere il checkout su `fork/main` allineato a `origin/fork/main`.
- Verificare che `ccgram-bridge-deploy.sh --mac` torni a funzionare e che la ricevuta di uv punti di nuovo al checkout vero.
- Valutare se lo script debba rifiutarsi di procedere quando il checkout del Mac non è su `fork/main` o è sporco, invece di fare pull nel ramo sbagliato in silenzio.

## Decisione del maintainer (2026-12-27 sera)

Parcheggiare il lavoro, scoprire cos'è e decidere dopo; rimettere il checkout su fork/main; aggiungere la protezione allo script.

Fatto da fable il 27/12:
- Le modifiche sono ora nel commit 5f793be6 sul ramo `task-240-positive-presence`, pubblicato sul fork (`mine`). La copia in `backlog/drafts/` resta.
- Il checkout del Mac è di nuovo su `fork/main`, pulito e allineato a `origin/fork/main` (c9a6c466 al momento del controllo).
- `ccgram-bridge-deploy.sh` (cc-config cfbbc7b) ora rifiuta il passo `--mac` se il checkout non è su `fork/main` o ha modifiche non salvate. Provati entrambi i rami del controllo sul Mac vero: passa sul checkout sano, rifiuta con un ramo diverso.

Resta:
- Chiarire origine e scopo del lavoro, poi la decisione finale del maintainer (integrare o scartare).
- La ricevuta di uv sul Mac punta ancora a `/tmp/ccgram-deploy-clean`: si corregge da sola al prossimo deploy fatto con lo script standard, da verificare in quell'occasione.

## Origine chiarita e decisione (2026-12-27, tarda sera)

Il lavoro è il TASK-240 del backlog di local_ai sul Mac, scritto da una sessione fable di local_ai il 19/12. Corregge un incidente reale del ponte di produzione (17/12 dalle 20:38 CET per oltre tre ore, recidiva il 19/12 per oltre due ore): quando due pane herdr riportano lo stesso agent_session, il listing va in quarantena e `window_snapshot` nega la conferma a QUALSIASI finestra, quindi ogni messaggio di ogni topic rimbalza con "Could not reach the multiplexer". La modifica conferma come presenti i target fuori dalla quarantena anche a listing incompleto e riduce il warning a uno per cambio di stato. Secondo la nota di quel task: 3 test nuovi, suite verde il 19/12, review fatta, mai committata né deployata, in attesa del via del maintainer. Residui dichiarati là: il polling di stato e la riconciliazione del monitor restano sospesi per tutti i topic durante una quarantena; il messaggio al topic in quarantena non nomina ancora la causa.

Decisione (delegata a fable dal maintainer con "scopri cos'è e decidi dopo avere chiarito"): si integra. Affidato a zai: riportare 5f793be6 su fork/main attuale, gate completi, push; deploy solo con il GO del maintainer. In coda dopo il punto (8 bis) di TASK-72 e la PR upstream, prima dei residui minori.

## Nota di trasparenza (2026-12-27 sera, duplicata dal file inglese)

Il commit 2a07ce94 e' entrato su fork/main prima dei gate (batteria in
corso al momento del push). Verifica indipendente di fable: invariante
ok, ruff/pyright/test verdi. Gate retroattivi puliti.

## Deploy del 2026-12-27 (fable, 22:57 CET bird, 22:58 CET Mac)

Installazione unica con lo script standard, GO del maintainer ("aspetta, ma fallo succedere"): contiene d8c61999 (TASK-72 8 bis) e 2a07ce94 (positive presence). I tre ponti girano 4.25.1.dev272 (26543e65): riga di versione ed "extension loaded" lette su tutti e tre i log, zero traceback nei primi due minuti, consegne Telegram attive su tutti e tre. La guardia nuova dello script è passata sul Mac e la ricevuta di uv punta di nuovo a `~/data/repo/personal/ccgram`. I warning visti dopo il riavvio sul Mac ("Retaining unrecognized session_map key", "auto backlog skip", "Session-orphaned binding") esistevano già prima: 1385, 65 e 104 occorrenze nel log del 26-27/12 prima del riavvio.

Premortem rapido prima del deploy (contesto singolo, indipendenza non raggiunta), fiducia 80 poi 88. Unico rilievo confermato: il comando di riavvio documentato (`pgrep -f "ccgram run"`) trova solo il ponte di produzione del Mac, quindi il pilota sarebbe rimasto sul codice vecchio; corretto uccidendo i due processi per pid e scritto in CLAUDE.md. Batteria intera rieseguita da fable prima del deploy: 10348 passati, 25 saltati, 1 fallito (`test_lean_residency.py::test_telegram_only_retained_memory_is_constant_in_transcript_size`), che passa da solo (7 su 7): ipotesi instabilità sotto esecuzione parallela, causa non letta.

Resta per chiudere: la conferma che durante una vera quarantena herdr (due pane con la stessa sessione) i topic sani continuano a funzionare. Non è stata provocata apposta.
