# Task 72: recinto identita' hc (core.id) + gate pre-cutover

Status: F3 IMPLEMENTATO e unito su fork/main (88d527fe, 06928455, c50080be; 2026-12-11). Review: /simplify, code-review high, verdetto zai APPROVE-WITH-FINDINGS (unico finding: residuo CCGRAM_DIR dell'hook, documentato in architecture.md). Il task resta APERTO per il gate pre-cutover qui sotto: punto 2 fatto, punti 4 e 5 fatti lato host da local_ai (draft_wait = 0 su entrambi; hc.service persistente su bird; Mac in staging, attende i due sudo del maintainer; doc in local_ai/docs/HC_CORE_SERVICE.md), punti 1 e 3 da eseguire, punto 6 FATTO 2026-12-22 (vedi "Esito punto 6" in coda). Forma finale del recinto, diversa dal fix economico descritto sotto: nessuna cache, ogni chiamata diversa da hello e' preceduta da un hello confrontato col pin ~/.ccgram/hc_core_pin.json; il pin lo creano solo mutazioni e stream eventi (status e doctor non pinnano); l'hook salta la scrittura se il core differisce dal pin. Aggiunte al gate emerse il 2026-12-11: (6) verificare cosa succede ai binding herdr esistenti quando il bridge parte su hc, prima del cutover e ai fini del rollback; (7) sul Mac il socket vive nella state dir, serve CCGRAM_HC_SOCKET=/Users/pantinor/.local/state/herdr-core/default/default.sock nel .env del bridge.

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

## Esito punto 6 (2026-12-22, con TASK-73)

I binding herdr esistenti quando il bridge parte su hc restano MUTI, mai
morti: window_snapshot risponde (False, None) e window_presence None per
un id fuori dal namespace del backend attivo, quindi nessun percorso di
cleanup, dead-window o sync li slega o cancella (il guard
_window_id_is_in_backend_namespace non trasforma mai l'id straniero in
prova di assenza). Simmetrico per il rollback: binding hc sotto herdr si
comportano identico. Pinnato da tests/ccgram/test_reconciliation_namespace.py
(entrambe le direzioni del flip + la matrice di is_foreign_window_id).
L'osservabilita' della condizione (warning + notifica una-tantum per chat +
messaggio outbound stabile) e' TASK-73. Nota operativa di contesto: il
verdetto silenzioso vale per il pilota parallelo perche' i suoi binding
nascono coerenti col backend hc dal primo avvio.

## Gap di flip emersi dall'assessment 2026-12-22 (da chiudere prima del cutover)

- (8) Pilota e produzione NON possono condividere il core hc al flip: gli
  hook scriverebbero nella session map del pilota via CCGRAM_DIR. Serve
  cambiare l'env del demone e riavviare il core, passo assente da ogni gate
  (verificato: task-72 cita CCGRAM_DIR solo come residuo del recinto, il 73
  mai). Da pianificare come passo esplicito del cutover.
- (8 bis, 2026-12-26, dal TASK-192) Il gemello è già attivo oggi nel verso opposto: gli hook dei terminali hc del pilota sul Mac scrivono nella session map di PRODUZIONE (~/.ccgram), perché il demone hc del Mac non porta CCGRAM_DIR nell'ambiente che re-inietta. Effetto osservato: il pilota va in "Timed out waiting for session_map entry" alla prima consegna e l'input pendente si perde finché la mappa non viene curata a mano. Va chiuso prima del flip insieme al punto (8).
- (9) Deriva documentale: TASK-74 descrive ancora il pilota su bird a
  settimana intera, la realta' e' Mac 24h con bird disabilitato; il verdetto
  del 77 copre il percorso launchd del Mac, non il systemd di bird.
- (10) Il gate 1 (gamba restart) e' scritto contro 0.1.22 mentre il core e'
  0.1.23; il reboot del Mac lo osserva ma non lo sostituisce.
- (11) Il gate 3: una send scaduta non viene riconsegnata; sotto carico come
  il 22/12 (load 46-70) e' input utente perso in silenzio: la misura va
  fatta anche a macchina carica, non solo a riposo.
- (12) Al flip i 17-24 topic restano muti ma non cancellati; il rischio
  autodelete nasce solo se qualcuno li slega a mano (orphan sweeper, TTL 14
  giorni). Non slegare a mano.

## Decisione del maintainer (2026-12-27 sera)

Il punto (8 bis), cioè gli hook del pilota che scrivono nella session map di produzione sul Mac, va corretto subito, senza aspettare la preparazione del flip. Implementazione affidata a zai il 27/12.

## Residuo 8 bis (2026-12-27, da fable)

ccgram_dir() restituisce Path(raw) senza expanduser ne' resolve: se un
ponte ha CCGRAM_DIR relativo o con la tilde, il terminale (che ha un
altro cwd) scriverebbe altrove. Oggi il pilota ha un percorso assoluto,
quindi non e' un guasto attuale. Da valutare senza urgenza col prossimo
commit su hc.py.

## Deploy del 2026-12-27 (fable, 22:57 CET bird, 22:58 CET Mac)

d8c61999 (punto 8 bis) è in esecuzione sui tre ponti, dev272. Vale per i terminali hc creati da ora in poi; quelli pilota già vivi restano col vecchio ambiente finché non vengono ricreati. Non ancora osservata dal vivo una sessione pilota nuova che riceve il primo messaggio senza cura manuale della mappa: è la prova che manca.
