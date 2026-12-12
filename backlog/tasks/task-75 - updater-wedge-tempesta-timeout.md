# Task 75: updater Telegram si inceppa dopo tempesta di timeout

Status: open (incidente live 2026-12-11 16:26-17:07; mitigato con restart di entrambi i bridge, verificato; causa radice aperta)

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
