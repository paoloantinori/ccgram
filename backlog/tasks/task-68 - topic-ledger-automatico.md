# Task 68: topic ledger passivo + sweeper orfani (cancellazione automatica totale)

Status: Done (2026-12-24, evidenza di campo in coda; approvato 2026-12-04; direttiva permanente del maintainer: mai cancellazione manuale di topic in stato stazionario; stato 2026-12-22: codice in tree, restano batteria, gate, deploy strumentato su entrambi i bridge e osservazione post-deploy)

## Obiettivo

Rendere l'insieme dei topic noti indipendente dall'insieme dei topic bound:
ogni topic del forum (creato dal bridge, dal maintainer dal telefono, o
osservato tramite un suo messaggio) entra in un ledger persistente; gli
orfani (senza binding, senza claim, senza pausa, silenziosi oltre la TTL)
vengono promossi al drain retired-topics esistente e cancellati in batch
automatici. Complemento: motore di regole generico config-driven in
ForkDroid per lo sweep enumerante (design separato, pane/checkout del
client da definire).

## Design (convergenza consulto 2026-12-04 + secondo parere)

- topic_ledger in state.json: chiave "chat_id:thread_id", voce con
  name/icon/created_at/last_seen_at/source(service|message|create|seed)/
  promoted_at. CAMPO DEL DESIGN: state(open|closed) e icon scartati alla
  convergenza (write-only, nessun consumatore); i promotion stamps sono
  process-local (il loader li azzera: il drain persiste per conto suo).
  Un topic cancellato a mano da un admin lascia una voce fantasma che
  sara' promossa entro la TTL e risolta dal drain come already_gone.
- topic_ledger_handler: gruppo dedicato in registry, osserva
  forum_topic_created/edited/closed/reopened (topic_id = message_id) e
  aggiorna last_seen/learn-on-message da ogni messaggio con
  message_thread_id (assente = General, immune, thread 1).
- window_launch_service: capture deterministico alla createForumTopic.
- orphan_sweeper dentro il gate topic_check (pass orario, dopo il drain):
  promuove a RetiredTopic(reason="orphan_ledger") le voci senza binding
  (chat_thread_bindings), senza provisioning/pause, thread != 1,
  last_seen > CCGRAM_ORPHAN_TTL_DAYS (default 14).
- Config: CCGRAM_ORPHAN_LEDGER (default on), CCGRAM_ORPHAN_TTL_DAYS.
- exclude_reasons del drain estendibile per opt-out separato.
- sync_command: riga di audit (voci ledger, orfani pending, promozioni).
- Bootstrap del mucchio esistente: seed via sweep ForkDroid (design a
  parte) o script Telethon one-shot (fallback documentato).

## DoD

Batteria completa + /simplify + /code-review high; test che pinnano
(upsert eventi, learn-on-message, immunita' General, regole promozione,
flusso nel drain, wiring registry senza chiamate client); deploy entrambi
i bridge con strumentazione rollout (creare topic dal telefono e
verificare la riga di log del ledger); osservazione post-deploy.

## Evidenza di campo (2026-12-24) e chiusura

Il codice e' vivo e osservato su entrambi i bridge: il log del pilota Mac
registra "Topic ledger learned forum_topic_created" a ogni topic nuovo
(visti il 22 e il 24/12), e il journal di bird conta 15 righe uguali negli
ultimi 3 giorni. La direttiva permanente (mai cancellazione manuale di
topic stazionari) e' rispettata dall'unico percorso di drain esistente.
Chiudo: la batteria e i gate originali sono nel commit b3eb1cea e
seguenti; l'osservazione post-deploy e' la prova sopra.
