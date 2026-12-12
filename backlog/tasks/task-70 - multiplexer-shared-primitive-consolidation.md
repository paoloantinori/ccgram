# Task 70: consolidazione primitive condivise multiplexer (herdr + hc)

Status: open (aperto 2026-12-11; findings dal /simplify + altitude review del backend hc, diff b3eb1cea..63e0a8c0)

## Obiettivo

Il backend hc ha introdotto quarte copie di primitive che i backend condividono
gia' in coppie. Consolidare in un modulo unico per coppia, migrando TUTTI i
consumer e verificando con le suite esistenti (test_herdr_events, test_herdr_backend,
test_herdr_socket, test_agterm_backend) piu' le gambe hc. Ogni item sotto e' un
finding reviewato con file:line verificati al 2026-12-11.

## Items

1. Framing subscribe-stream: hc_events.open_event_stream (hc_events.py:64-113)
   duplica herdr_events.open_socket_stream (herdr_events.py:56-113) riga per
   riga (connect, write request, validate ack, sentinel, readline loop, teardown);
   entrambi hand-rollano il teardown che jsonrpc_socket._close_writer gia'
   centralizza; anche il meccanismo sentinel e' doppio. Fix: un opener
   parameterizzato in jsonrpc_socket (subscribe_lines(socket_path, request,
   validate_ack)), entrambi i backend migrati, un solo predicato sentinel.
   Aggiornare il docstring herdr_events.py:1 ("only long-lived unix-socket
   reader", ora falso).
2. Derivazione witness/owner: hc_targets.derive_topic_owner (hc_targets.py:71-81)
   e l'inline uuid5 di herdr (_topic_mark_snapshot, herdr.py:952-960) serializzano
   layout testimone indipendenti. Fix: helper unico in topic_mark_types
   (topic_owner_witness + derive_topic_owner), herdr migrato; i layout esistenti
   restano stabili per retrocompatibilita' dei mark persistenti (versionare il tag).
3. Vocabolario tasti tmux: _KEY_ALIASES/_CONTROL_CHORD_LEN/_key_names in hc.py
   (140-163, 321-336) duplicano l'inventario di agterm (_KEY_BYTES, _key_to_bytes).
   Fix: multiplexer/keys.py con l'inventario dei token e il parser chord; ogni
   backend tiene solo la mappa di destinazione (byte pty per agterm, nomi hc).
4. Costanti backoff stream: _STREAM_BACKOFF_BASE/MAX doppie (hc.py:122-123,
   herdr.py:176-178). Fix: spostare in base.py accanto ai capability type.
5. Messaggi d'errore del trasporto condiviso: jsonrpc_socket mantiene wording
   "herdr socket ..." (verbatim al momento del move); su macchine solo-hc doctor
   e hook mostrano "herdr socket transport failed". Fix: wording neutro o label
   parameter, con test herdr aggiornati.
6. Walker unico per snapshot mark/proiezione: _mark_snapshot (hc.py:1170-1192)
   re-implementa il walk decode/count/derive di _project_records (hc.py:561-595).
   Fix: un builder per-record parameterizzato dalla failure policy
   (poison-and-continue vs all-or-nothing).

## DoD

Batteria completa + ruff + pyright + make lint; suite herdr/agterm verdi senza
cambio di comportamento (i test esistenti pinnano il wire order: aggiustare i
pin solo dove il refactor li sposta, non i comportamenti); nessun nuovo import
concreto-backend fuori dalla seam (F1).

## Note

Non fare tutto in un commit: item per item, sequence-verifiable (ogni item
termina con suite verde). Item 1 e 5 toccano entrambi jsonrpc_socket: ordinarli
insieme se conveniente.
