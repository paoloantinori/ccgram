---
id: TASK-191
title: Esperienza pilota da solo Telegram: scelte e dialoghi senza terminale di servizio
status: To Do
assignee: []
created_date: '2026-12-22 23:05'
updated_date: '2026-12-22 23:05'
labels: [ux, pilot, flip-gate]
milestone: m-0
dependencies: [TASK-77]
priority: high
ordinal: 19100
---

# Esperienza pilota da solo Telegram

## Il rilievo del maintainer (2026-12-22, sessione 3 del pilota)

"Via Telegram non riesco a scegliere la cartella, ne' a scegliere quel
yes/no con i pulsanti freccia. Se risolvi tu per me, mascheriamo il
problema e basta." Corretto: il criterio 1 di TASK-77 e' l'uso quotidiano
da Telegram senza terminali di servizio; gli sblocchi manuali (hc keys,
userbot) non valgono come superamento.

## Gap A: la cartella non si sceglie

Con un mru preferito (user_dir_favorites), il primo messaggio in un topic
nuovo NON mostra il directory browser: lancia direttamente con la
cartella ricordata (evidenza: t6 e t7, thread 158/177, niente riga
"showing directory browser" nel log, solo "Window created"). L'utente che
si aspetta il menu si ritrova una sessione nella cartella sbagliata senza
aver scelto nulla. Da decidere: il fast path con mru deve comunque offrire
il cambio (un bottone "altra cartella"), o mostrare sempre il picker al
primo messaggio e usare l'mru solo come preselezione.

## Gap B: i dialoghi del programma non si rispondono da Telegram

Una sessione appena creata che si blocca su un dialogo (Trust this
folder? di Claude Code, ma vale qualunque prompt a frecce) finisce in
quarantena "foreground unverified" e da lì NON esiste percorso di
risposta da Telegram: la vista del terminale arriva ("Unverified terminal
view - refresh") ma e' read-only, e la barra tasti NON c'e' perche' la
finestra non e' verificata. La machineria per rispondere esiste gia' per
i pannelli verificati (blocked panes -> inline keyboard, quick keys);
la quarantena la bypassa. Da decidere: estendere il surfacing dei prompt
bloccati anche alle finestre in quarantena (almeno frecce+invio+esc), o
far riconoscere al verify i dialoghi noti e rispondere a bottoni
("Yes, I trust this folder" -> due tasti).

## Note

- Il flag host hasTrustDialogAccepted per /Users/pantinor (config zai,
  .claude.json del mirror) e' la cura config della causa piu' frequente
  del Gap B nella home: decisione di fiducia del maintainer, non fix.
- Il verdetto della finestra pilota resta rosso sul criterio 1 finche'
  A e B non sono risolti o accettati consapevolmente dal maintainer.

## Implementazione Gap A (2026-12-22 notte)

Done: istruzione nuda (nessun agente/progetto/branch digitato) ricade nel
menu con preselezione mru; qualsiasi slot digitato mantiene il fast path a
un messaggio. Primitiva unica get_last_used_dir nelle preferenze, usata
dal browser e dal piano digitato. Anche il "New Session" del picker ora
preseleziona invece della cwd del demone.

Confine deciso e registrato: "codex fix it" (solo agente digitato,
progetto implicito dall'mru) resta fast path: e' l'invocazione esplicita
del piano digitato, la convenienza per cui e' nato. Se in uso reale
sorprende anche questa forma, il confine si sposta con lo stesso cambio
(togliere agent_typed dalla guardia in typed_topic.start_from_text).

Gap B (tasti in quarantena + bottoni per dialoghi noti, scelta "entrambe")
resta da implementare.
