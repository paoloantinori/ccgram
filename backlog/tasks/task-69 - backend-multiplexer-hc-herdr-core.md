# Task 69: backend multiplexer hc (herdr-core) per Herdr Mobile

Status: MERGED su fork/main (6c7525ae, 2026-12-11; 18 commit: backend + /simplify round
+ code-review round + round fable APPROVE-WITH-FINDINGS con F1/F2 risolti). Batteria
10227 verde sul merged, suite live -m hc 8 passate, ruff/pyright/make lint verdi.
NON pushato. Cutover a CCGRAM_MULTIPLEXER=hc bloccato dal checklist task-72 (recinto
core.id, gamba restart, probe TUI con misura durata). Deploy dei bridge: decisione
del maintainer. Follow-up: task-70 (consolidazione primitive), task-71 (trasporto
pooled), task-72 (recinto identita' + gate cutover).

## Obiettivo

Aggiungere herdr-core (`hc`, linea 0.1.x: il core delle app Herdr Mobile/Android e
Herdr Core.app) come quarto backend della seam `Multiplexer`, accanto a tmux/herdr/agterm.
Con questo backend i terminali creati/gestiti via hc diventano topic ccgram: le sessioni
che l'app Android vede (via hc) e quelle che ccgram pilota (via Telegram) coincidono.
Oggi i demoni coesistono ma non si toccano: tutti i panes vivono sotto herdr classico
0.9.5 e i demoni hc (bird + Mac, 0.1.22) servono zero terminali.

## Fatti accertati sul reale (2026-12-10, bird, hc 0.1.22)

- API completa come OpenRPC: `hc schema` (36 metodi, salvata in /tmp/hc-schema.json).
  Metodi che servono: terminal.run/list/get/kill/rm/label/read/send/keys/interrupt/wait,
  events.subscribe (snapshot + cambi in ordine), hello (handshake per "generation"),
  server.status.
- `hc run --bg --name X --cwd Y --labels k=v <argv|line>` crea; `name` univoco tra i
  live (1-32, [a-z0-9-_.]); `address` tipo t7 vale "per sempre su questo core"
  (ids_stable_across_restart=True); param `env` consente di override/omit delle vari
  di identita' del terminale; `no_parent`/`outlive_parent` per la vita del terminale.
- Terminal e' agent-aware nativamente: run riporta {address, agent: "sh", cwd, state,
  turn}; send rifiuta programmi "blocked" senza `force`; interrupt preme lo stop key
  giusto per gli agent che riportano lo status. Mappa naturale su AgentStatus.
- Identita' self-identify dentro i terminali hc: HC_TERMINAL_ID, HC_TERMINAL_SOCKET,
  HC_SCOPE. TRAPPOLA provata: hc propaga l'env del caller, quindi un terminale creato
  da un pane herdr eredita HERDR_PANE_ID (e uno da tmux erediterebbe TMUX_PANE):
  self_identify.py va esteso e l'ordine va deciso (hc prima di HERDR_PANE_ID ereditato;
  il backend deve scrub-bare le var estranee via param env alla create).
- Eventi: `hc events --json` una riga JSON per cambio (filtri per terminal/labels);
  events.subscribe da snapshot + cambi (created/lost/restarted/...): candidato per
  watch_events (supports_event_stream=True).
- CLI con --json di default quando piped: adapter con command runner iniettabile,
  stesso pattern di herdr.py (fixture JSON nei test unitari).
- send/keys hanno semantiche "draft/quiet" (~3s di quiet, fino a 60s se una persona
  ha una draft): valutare impatto sull'iniezione automatica e il config
  (~/.config/herdr-core/config.toml, notes=false raccomandato per ccgram).

## Design (convergenza arena 2026-12-11; contratto pieno in .audit/hc-design.md)

Arena a 3 candidati + cross-judge; base = candidato 3 (trasporto socket JSON-RPC
verificato in prima persona) con innesti dai candidati 1 e 2. Punti chiave:
window_id = address grezzo (t7), validatore in src/ccgram/hc_targets.py top-level,
registrato in reconciliation nello stesso commit; trasporto socket via
jsonrpc_socket.py estratto da herdr_socket dietro shim; nativo_topic_targets=True
(run transazionale senza attesa identita', rm:true, no_notify, scrub env a
stringa vuota - il demone inietta il proprio HERDR_PANE_ID in OGNI terminale,
verificato); marchi topic su label ccgram-topic-v1 con write witnesses complete
(pin 0.1.22); eventi firehose events.subscribe con seq floor, morti da
finished/removed/lost/restarted (keep = flag, ignorato); self-identify
HC_TERMINAL_ID PRIMO (trappola iniezione demone); send sempre force (i prompt
interattivi sono input a programma bloccato); rename/title via label ccgram-name /
ccgram-provider. Integrazione -m hc sul demone reale + gate TUI pre-deploy.

## DoD

Batteria completa (pytest tests/ccgram -q + ruff + pyright sui toccati) + /simplify +
code-review high; test che pinnano (fixture adapter, contract parametrico, ordering
self-identify con HERDR_PANE_ID ereditato); verifica live sul demone hc di bird
(create/send/read/kill + events); deploy entrambi i bridge solo su esplicita richiesta
(il bridge resta su herdr classico finche' il maintainer non cambia CCGRAM_MULTIPLEXER).
Mai proporre upstream senza accordo esplicito.
