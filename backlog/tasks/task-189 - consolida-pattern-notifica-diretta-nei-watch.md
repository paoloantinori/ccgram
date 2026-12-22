---
id: TASK-189
title: Consolida il pattern notifica-diretta nei tre watch polling
status: To Do
assignee: []
created_date: '2026-12-22 21:35'
updated_date: '2026-12-22 21:35'
labels: [refactor, polling]
milestone: m-0
dependencies: []
priority: low
ordinal: 18900
---

# Consolida il pattern notifica-diretta nei tre watch

## Contesto

Aperto dal /simplify di TASK-73 (2026-12-22): il pattern fire-and-forget
per la notifica diretta (set di task a livello modulo con
add_done_callback(discard), _send_notice con safe_send, controllo None +
RuntimeError, except/log/rearm) esiste ora in TRE copie:
delivery_watch.py:281-336, orphan_watch.py:723-727 e
namespace_watch.py (la copia piu' giovane). Il /simplify non l'ha
consolidato perche' avrebbe allargato il diff di TASK-73 dentro due
moduli gia' spediti e provati (regola: nessun refactor drive-by).

## Piano (dal revisore riuso)

1. Un unico spawn_direct_notice(client, chat_id, thread_id, text, *,
   on_failure, **log_ctx) accanto a safe_send in
   handlers/messaging_pipeline/message_sender.py; ogni watch mantiene il
   proprio latch/rearm come callback on_failure.
2. Adozione nei tre watch con le loro batterie.
3. In parallelo: anche il flush di test e' triplicato
   (_flush_alert_tasks / _flush_notice_tasks verbatim in
   test_delivery_watch.py:14-20, test_orphan_watch.py:262-267,
   test_namespace_watch.py): un helper flush_background_tasks(tasks) in
   tests/ccgram/handlers/polling/conftest.py chiamato con il set di ogni
   modulo.

## Note

- utils.task_done_callback NON e' un sostituto (solo log, non tiene
  riferimenti forti).
- Skip motivati dello stesso /simplify, registrati qui perche' non si
  ripresentino come findings: (a) il passaggio esplicito del proxy
  tmux_manager in text_handler resta voluto (seam di test: i test
  patchano quel nome; in produzione None e il proxy risolvono uguale);
  (b) la doppia chiamata a _declared_capabilities in
  _window_id_is_in_backend_namespace quando il validatore manca e' morta
  in produzione (tutti e quattro i backend dichiarano validatori) e vive
  solo nei fake di test; (c) l'hoist per-pass della risoluzione del
  validatore in namespace_watch e' teorico (il revisore efficienza: la
  pass e' comunque piu' economica di quella di delivery_watch che paga
  un Path.stat per topic).
