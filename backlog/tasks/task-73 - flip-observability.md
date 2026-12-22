# Task 73: osservabilita' del flip (binding stranieri + errore accurato)

Status: open (aperto 2026-12-11 dalla verifica M3 del premortem cutover hc; non blocca il pilota parallelo, ma va fatto prima di qualsiasi flip di produzione)

## Contesto

Con il bridge su un backend e topic bound a id di un altro backend (caso flip
herdr -> hc), i topic sono muti in lettura E scrittura ma il sistema e'
completamente silenzioso: nessun avviso, nessun banner, delivery-watch cieco
(perche' il watermark non risolve e salta prima di misurare), solo righe INFO
nel journal. Verificato su codice a c50080be e sullo stato live di bird.

## Item 1: early warning per binding col prefisso straniero

Al bootstrap (e/o nel gate orario del topic-check), enumerare i window_id
bound il cui formato NON appartiene al namespace del backend attivo
(reconciliation._window_id_is_in_backend_namespace, reconciliation.py:42) e, se non vuoto: un WARNING nel
journal con conto ed esempio, piu' UNA notifica una-tantum per chat (non per
topic: al flip sono 17-24) che dica cosa fare: quei topic sono muti finche'
il backend non torna quello giusto o i binding non migrano. Latch per stato
(riavvisa solo se l'insieme cambia). Nasce qui il posto giusto: polling
coordinator o delivery_watch, prima della proiezione watermark.

## Item 2: errore outbound che distingua la causa

text_handler._handle_dead_window risponde oggi "Could not reach the
multiplexer, so nothing was changed. Send that again in a moment."
(text_handler.py:396-402) anche quando la causa e' permanente (id fuori dal
namespace del backend attivo): messaggio fuorviante, invita a riprovare.
Distinzione: id straniero -> messaggio stabile che nomini il backend attivo e
dica che il topic e' fermo fino a migrazione/rollback (nessun invito a
ritentare); outage transitorio -> testo attuale.

## DoD

Batteria completa + test che pinnano: warning+notifica una-tantum (conteggio
per chat, latch per insieme), silenzio quando i binding sono coerenti, i due
testi d'errore distinti. Nessun nuovo segnale nel caso pilota parallelo
(binding coerenti con il backend fin dal primo avvio).
