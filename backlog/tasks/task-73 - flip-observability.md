# Task 73: osservabilita' del flip (binding stranieri + errore accurato)

Status: Done (implementato il 2026-12-22, vedi Esito in coda)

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

## Esito (2026-12-22)

Implementato su fork/main in giornata. Tre pezzi:

1. reconciliation: is_foreign_window_id (la prova positiva di estraneita',
   gemella operativa di _window_id_is_in_backend_namespace, che resta la
   lettura di reconciliation e non trasforma mai l'id straniero in prova di
   assenza) + backend_display_name; refactoring dell'estrazione delle
   capabilities in _declared_capabilities/_backend_window_id_validator.
2. handlers/polling/namespace_watch: nuovo watch agganciato al gate del
   topic-check accanto a delivery_watch. WARNING nel journal a cambio di
   stato (latch sull'insieme globale), UNA notifica per chat latched per
   insieme, inviata nel thread di un topic interessato (non bare General),
   riprovata al pass successivo solo se la consegna fallisce; silenzio
   totale coi binding coerenti (caso pilota parallelo).
3. text_handler: _reply_permanent_binding_block fonde il ramo legacy-herdr
   con il nuovo ramo foreign-namespace; il messaggio ora nomina il backend
   attivo e la via di migrazione, senza invitare a ritentare; il testo
   condiviso vive in migration_guidance (namespace_watch) perche' le due
   superfici descrivono la stessa condizione.

Test: test_reconciliation_namespace.py (mute-not-dead entrambe le direzioni
del flip = esito del punto 6 di TASK-72, matrice is_foreign_window_id),
test_namespace_watch.py (7 casi: latch, cambiamento di insieme, ricorrenza
post-clear, retry fallito, due chat, mai raise), 2 casi in
test_text_handler.py. Batteria completa 10321 passed + test cicli import
267 passed; ruff, lazy-lint, pyright puliti.

Gates: /simplify (3 revisori paralleli: riuso, qualita', efficienza) e
code-review high eseguiti; i 4 nits del review (corsa latch con send in
volo, promessa eccessiva nel testo ora attenuata a "does not recognize",
consegna senza thread, commento Lazy stantio) sono tutti sistemati. I
consolidamenti troppo larghi per questo diff (pattern notifica diretta nei
tre watch, flush helper di test) sono file in TASK-189.

Nota di perimetro: l'implementazione e' per il lato Telegram del fork; il
diff tocca solo moduli fork-side gia' fuori dall'hot upstream.
