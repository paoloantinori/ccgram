# Task 72: recinto identita' hc (core.id) + gate pre-cutover

Status: F3 IMPLEMENTATO e unito su fork/main (88d527fe, 06928455, c50080be; 2026-12-11). Review: /simplify, code-review high, verdetto zai APPROVE-WITH-FINDINGS (unico finding: residuo CCGRAM_DIR dell'hook, documentato in architecture.md). Il task resta APERTO per il gate pre-cutover qui sotto: punto 2 fatto, punti 4 e 5 fatti lato host da local_ai (draft_wait = 0 su entrambi; hc.service persistente su bird; Mac in staging, attende i due sudo del maintainer; doc in local_ai/docs/HC_CORE_SERVICE.md), punti 1 e 3 da eseguire. Forma finale del recinto, diversa dal fix economico descritto sotto: nessuna cache, ogni chiamata diversa da hello e' preceduta da un hello confrontato col pin ~/.ccgram/hc_core_pin.json; il pin lo creano solo mutazioni e stream eventi (status e doctor non pinnano); l'hook salta la scrittura se il core differisce dal pin. Aggiunte al gate emerse il 2026-12-11: (6) verificare cosa succede ai binding herdr esistenti quando il bridge parte su hc, prima del cutover e ai fini del rollback; (7) sul Mac il socket vive nella state dir, serve CCGRAM_HC_SOCKET=/Users/pantinor/.local/state/herdr-core/default/default.sock nel .env del bridge.

## F3: recinto sul core

Lo schema hc dice che core.id si azzera solo al wipe di stato, e allora gli
indirizzi ripartono da t1: un binding persistito hc:t7 punterebbe a un terminale
estraneo (classe cross-delivery). hc.py:465-468 cachea core.id una volta e non
lo ricontrolla mai. Fix economico: persistere core.id insieme al primo binding
(campo nel window state o a fianco dei thread bindings), e su mismatch
rispondere None dai listing e rifiutare i send (fail closed, mai consegnare a un
t7 di un'altro core). Il mismatch si logga una volta con l'azione suggerita
(unbind/rebind). Doctor aggiunge una riga col core.id atteso vs osservato.

## F4: trappola inversa self-identify (documentata, recinto opzionale)

Un server tmux o herdr AVVIATO da dentro un terminale hc eredita
HC_TERMINAL_ID: finche' quel terminale vive, i suoi pane si attribuiscono al
terminale hc (coarse ma coerente); quando muore, tutti gli hook di quel server
cadono muti (no-fallthrough). Oggi non e' il caso su bird ne' Mac (herdr non ha
variabili HC_, verificato). Recinto preciso se il caso si presenta: l'hook
accetta l'identita' hc solo se il pid del terminale (terminal.get.pid) e'
antenato del processo hook; altrimenti scende la lista. Non implementare ora.

## Gate pre-cutover (checklist obbligatoria prima di cambiare CCGRAM_MULTIPLEXER su un bridge)

1. Eseguire la gamba restart del core una volta: CCGRAM_HC_RESTART_CORE=1
   uv run pytest tests/integration/test_hc_contract.py -m hc (verifica che gli
   indirizzi sopravvivano al riavvio del demone; oggi e' skip di default,
   tests/integration/test_hc_contract.py:329-332).
2. Questo task (F3) implementato e verificato.
3. Probe TUI manuale paste+Enter su Claude Code reale, MISURANDO la durata
   della send (draft_wait interplay; timeout client 8s vs core che consegna
   entro pochi secondi dallo status started; un cliente che scade NON riceve
   consegna tardiva ne' duplicati, sondato da fable su sh).
4. Compose mobile: documentato il limite enter=False (solo charset dei key
   name: niente accenti, niente caratteri fuori tabella; fallback rifiuto
   esplicito).
5. Config host bridge: draft_wait=0 in ~/.config/herdr-core/config.toml e
   stesso ambiente del demone per gli agenti (ereditano l'env del core, non
   della sessione bridge).

## DoD

Batteria completa + suite live -m hc; test del recinto (mismatch core.id ->
listing None + send rifiutato, fail closed); riga doctor; osservazione post-cutover.
