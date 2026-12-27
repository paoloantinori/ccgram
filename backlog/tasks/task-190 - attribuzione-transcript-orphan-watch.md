---
id: TASK-190
title: Orphan watch: l'attribuzione per freschezza ruba transcript tra finestre
status: To Do
assignee: []
created_date: '2026-12-22 22:35'
updated_date: '2026-12-22 22:35'
labels: [bug, orphan-watch, attribution]
milestone: m-0
dependencies: [TASK-77]
priority: high
ordinal: 19000
---

# Orphan watch: attribuzione per freschezza

## Incidente live (2026-12-22, pilota hc Mac, sessione 2 di TASK-77)

Alle 21:13:41 UTC l'orphan watch, processando l'entry "stale" di t5
(sessione 80194dde ormai quieta oltre i 900s), ha visto il transcript
fresco 0072cd1a (la sessione APPENA creata da t6, non ancora registrata:
hook mai scritto, hookless registration non ancora avvenuta) come unico
candidato sopravvissuto e l'ha RE-LINKATO A T5. Conseguenze osservate:

- La risposta di t6 ("ok3") e' stata consegnata nel topic di t5
  (cross-delivery: thread 141 ha ricevuto msg 168, thread 158 nulla).
- t6 e' rimasto muto finche' la mappa non e' stata curata a mano.

Cura manuale applicata: backup di session_map.json + riscrittura delle due
entry (t5 -> 80194dda, t6 -> 0072cd1a). Dopo la cura il giro completo
funziona end-to-end col seed fix di TASK-77 (prompt, thinking e risposta
"ok4" consegnati nel topic giusto).

## Causa

L'attribuzione del candidato usa cwd + mtime-freshness; le esclusioni per
claim funzionano solo quando l'altra finestra HA un claim registrato
(entry o identity state). Una finestra giovane senza entry (hook in
ritardo, quarantena, provider hookless appena partito) non ha claim: il
suo transcript fresco e' prendibile da qualunque altra finestra con entry
stale dello stesso cwd. In directory affollate (la home) questo e'
sempre in agguato.

## Design della cura (corroborazione per testo consegnato)

Il bridge e' l'unico che sa QUALE testo ha consegnato a QUALE finestra:
registrare un ring in-memory (finestra -> ultimi N prompt utente
inoltrati, maxlen ~8) nel percorso di invio (ActionExecutor/adapter
send_text), e richiedere al relink che l'ultimo record utente RECENTE del
candidato corrisponda a un testo del ring di QUESTA finestra (o che
nessun altro ring lo reclami). Positivo, senza orologi, retrocompatibile
con i container hookless (li' il ring resta vuoto e vale il comportamento
attuale, documentandolo).

## Secondario osservato nello stesso test

- Risposta duplicata ("ok4" due volte, msg 173/174): la consegna dal seed
  e quella dal vivo si sovrappongono per un turno; serve dedup per digest
  consecutive nella stessa finestra, o far partire il monitor dal seed
  senza che il vivo ri-consegni.
- Il primo retry post-quarantena inviato durante la rampa di riavvio del
  long-poll non e' mai stato ricevuto (msg 161: nessun log): verificare
  se il PTB poll lascia buchi su restart immediato.

## Correlazione carico (2026-12-24)

I flap "Multiplexer listing could not be confirmed" del backend hc sono
cronici (175 traceback nel log pilota) e correlano col carico del Mac:
durante la verifica live del TASK-191 Gap B il load era 81-90 e le listing
RPC del ponte andavano in timeout mentre il CLI diretto rispondeva sempre.
Il click di risposta al dialogo e' fallito in quella finestra per timeout
del callback (il ponte non onora il callback entro i 10s di Telegram).
Nota per il flip: sotto carico simile, qualunque operazione del ponte che
richieda una listing hc puo' degradare; e' ambiente, non codice nuovo.

## Monitor 101 finestra allargata (2026-12-27, minix)

Il maintainer ha approvato l'aumento: interval 600, retry_interval 120,
maxretries 3 (prima 60 e 2). DOWN dopo 960s (~16 min), copre la pausa di
cron su cold boot (~15 min) con ~66s di margine. Applicato da minix su
kuma.db (backup pre-apply-20261227-104123), verificato UP post-restart.
Nota: i due campi non sono gestiti dal registry kuma del repo; la
modifica vive solo in kuma.db.
