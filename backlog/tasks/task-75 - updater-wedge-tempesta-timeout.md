# Task 75: updater Telegram si inceppa dopo tempesta di timeout

Status: Done (fix su fork/main 5e9676b9, merged e deployato su entrambi i bridge 2026-12-12; watchdog trigger aggiunto in cc-config; mac-side sync da fare col prossimo giro)

## Incidente (tutti i fatti verificati)

- 16:26-16:44 locali: tempesta di "Reset Telegram HTTP client (getUpdates/Bot API) after TimedOut" su ENTRAMBI i bridge (produzione pid 559736, pilota pid 622177). getMe da bird rimaneva veloce (3x 200 < 0,7s): solo le connessioni long-lived degradavano.
- Dopo la tempesta i timeout SONO CESSATI ma la ricezione era morta: messaggi consegnati verificabilmente nel gruppo pilota (msg 35, 36 in General) mai ricevuti; nessuna riga di ricezione nel journal.
- Discriminatore decisivo: getUpdates concorrente con offset=-1 (non consuma nulla) rispondeva 200 invece che 409 su ENTRAMBI i token = nessuno dei due bridge teneva il long-poll. Un guasto di rete continuerebbe a produrre timeout a ogni ciclo; il silenzio con getMe pulito = updater wedgeato client-side.
- Il monitor dei trascritti continuava a girare (la produzione processava e droppava messaggi "no routed topic"): il wedge e' solo dell'updater PTB.
- Restart di entrambi (17:05, stamp DoD 72622b0a valido): ripresa PROVATA da (a) righe "Telegram polling conflict" generate dal mio probe di verifica = long-poll di nuovo attivo su entrambi, (b) round-trip end-to-end nel pilota: topic nuovo + "ciao" -> finestra hc:t8n creata con status line.

## Causa radice da trovare

Il percorso resilient di telegram_request.py ("Reset Telegram HTTP client after TimedOut") e' sopravvissuto alla tempesta LOGGANDO ma ha lasciato l'updater morto senza ulteriori log. Ipotesi da verificare nel codice PTB/custom transport: il reset ricrea il client HTTP ma il ciclo getUpdates non riparte (o entra in un await mai completato). Nota: il pilota aveva subito anche un SIGTERM+restart manuale (15:31) prima della tempesta, ma la produzione no ed e' wedgeata uguale: il trigger e' la tempesta, non il restart.

## Mitigazioni da valutare

- Watchdog: ccgram-watchdog.sh controlla solo "Multiplexer listing unavailable"; aggiungere un check di vitalita' dell'updater (es. eta dell'ultimo update processato, o un getUpdates probe esterno che si aspetta 409: 200 = wedge). Il probe esterno col token del bridge e' sicuro con offset=-1.
- Nel bridge: un task di auto-sanitario che, se non arriva nessun update per N minuti e getUpdates esterno non confligge, riavvia il poller (o il processo).

## DoD

Batteria completa; riproduzione del wedge in test (simulare la tempesta di timeout sul transport injectato); fix con test che pinni la ripresa del poller; watchdog aggiornato con prova; post-mortem in questo file con la catena causale completa.

## Post-mortem (2026-12-12, task-75 fix su work/task75-updater-wedge)

### Catena causale (ogni anello nel codice)

1. Degradazione della rete: il long-poll getUpdates va in read timeout (PTB `HTTPXRequest.do_request` traduce `httpx.TimeoutException` in `TimedOut`, _httpxrequest.py:294-305). Corrisponde alla tempesta 16:26-16:44.
2. Il transport resilient di ccgram fa reset del client e ri-alza TimedOut, loggando (src/ccgram/telegram_request.py `do_request`). Corrisponde alle righe "Reset Telegram HTTP client (getUpdates) after TimedOut".
3. PTB `network_retry_loop` tratta TimedOut con `cur_interval = 0` (telegram/ext/_utils/networkloop.py:198-205): retry immediato, zero backoff. Il ciclo reset+poll martella l'endpoint getUpdates per tutta la tempesta.
4. A tempesta finita l'edge inizia a rispondere 429 con `parameters.retry_after` invece di far scadere il timeout: PTB `_request_wrapper` alza `RetryAfter` (_baserequest.py:349-351). ORIGINE INFERITA (un 429 non produce alcuna riga di log; nessuna prova diretta nel journal), coerente con la timbratura: i log di reset cessano esattamente quando la risposta cambia da hang a 429.
5. MECCANISMO DEL WEDGE (dimostrato nel codice): in `network_retry_loop` il ramo RetryAfter imposta `cur_interval = 0.5 + retry_after` e logga SOLO a debug; `on_err_cb` NON viene invocato per RetryAfter (networkloop.py:186 vs 205). Con un retry_after grande (o 429 ripetuti), l'updater dorme in `asyncio.sleep` senza tenere il long-poll e senza alcun log: getMe veloce, monitor trascritti vivo, probe getUpdates?offset=-1 risponde 200 invece di 409. Esattamente lo stato osservato dalle 16:44 al restart 17:05.
6. Nessun altro stato terminale silenzioso esiste nella catena: ogni altro failure mode logga (reset info/warning, error handler per NetworkError/Conflict generici); il task di polling puo' morire solo per CancelledError (solo via Updater.stop, mai avvenuto). Verifica esaustiva letta su PTB 22.8.

### Fix

- src/ccgram/telegram_request.py: la lane di polling (`poll_lane=True`, solo l'istanza getUpdates di bot.py) intercetta `RetryAfter` in `post`, logga warning "getUpdates rate limited", attende `min(retry_after, cap)` (default 30s, cap iniettabile) e ri-alza `TimedOut` cosicche' PTB riprova subito dopo l'attesa gia' honorata. Il wedge silenzioso diventa impossibile: ogni 429 e' visibile e limitato. Le send (istanza Bot API) restano invariate: il RetryAfter delle send e' gestito dal rate limiter ccgram che gia' logga e fa backoff capato.
- Watchdog assist in-process: src/ccgram/poll_liveness.py (orologio attivita' per ciclo completato, successo per poll riuscito) + src/ccgram/handlers/polling/updater_liveness.py: warning singolo per stall "telegram updater liveness: stalled Ns without getUpdates cycle" quando ENTRAMBI gli orologi superano CCGRAM_UPDATER_LIVENESS_STALL_S (default 120s; 0 disabilita), a cavallo del gate periodico 60s (lato monitor, sopravvive al wedge dell'updater). Il testo del warning e' contratto esterno per ccgram-watchdog.sh (cc-config, NON toccato qui).
- Riproduzione end-to-end: tests/ccgram/test_updater_wedge_repro.py guida Updater reale + network_retry_loop contro un falso Bot API locale: 4 poll in hang (TimedOut + reset), poi 3x 429 con retry_after 3600, poi normalita'. SU CODICE PRE-FIX l'update non arriva mai (wait 10s scaduta, l'updater dorme 3600s); POST-FIX arriva in ~4s.

### DoD residual

- ccgram-watchdog.sh AGGIORNATO 2026-12-12: trigger aggiunto su 'telegram updater liveness: stalled' (cc-config, non committato: appartiene al lavoro live di bird-tuning/sessioni).
- Backoff anti-martellamento sui TimedOut consecutivi non aggiunto: il cap sul 429 rende lo stato patologico autorientante; PTB resta a retry immediato per TimedOut per design. Residuo accettato.
