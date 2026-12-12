# Task 71: trasporto jsonrpc pooled per i backend socket (hc + herdr)

Status: open (aperto 2026-12-11; finding efficiency dal review del backend hc)

## Obiettivo

Ogni RPC di hc (e di herdr classic) apre e chiude una connessione unix socket
completa: create, connect, StreamReader/Writer, drain, readline, close,
wait_closed. Il bridge chiama terminal.list una volta per tick di polling (1s)
piu' un terminal.read per finestra bound, quindi lo stato steady e' ~1+W
lifecycle di connessione al secondo per backend. Il demone hc mantiene gia'
connessioni long-lived (l'event stream ne tiene una aperta), quindi un client
persistente e' supportato dal protocollo.

## Design (indicativo)

- Modalita' pooled opzionale in multiplexer/jsonrpc_socket: un reader/writer
  persistente per socket path risolto, richieste correlate via id (il protocollo
  e' gia' id-correlated), riconnessione su errore con invalidazione delle
  richieste in flight.
- HcManager passa alla pooled mode per le chiamate hot (listing, read, status);
  la scrittura dei mark mantiene il percorso one-shot se il witness/attestazione
  dipende dalla connessione (verificare: witness_for_connection cattura la
  connessione; una pooled potrebbe riutilizzare attestazioni).
- Il backend herdr eredita la pooled mode dietro flag, con misura prima/dopo
  del costo cronico del polling (task-182 contesto: 43% core idle sul bridge).

## DoD

Batteria completa + suite di carico locale (N finestre, cicli di listing) con
before/after di CPU tempo e syscall connect count; nessuna regressione nei
contratti; misure in questo file.

## Note

Nato come finding E1.4 del /simplify sul diff b3eb1cea..63e0a8c0: non applicato
in quel diff perche' il one-shot e' la shape production-proven di herdr e il
cambio tocca il modulo condiviso. task-182 (CPU cronico polling) e' il
contesto storicamente correlato.
