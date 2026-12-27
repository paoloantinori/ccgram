---
id: TASK-191
title: Esperienza pilota da solo Telegram: scelte e dialoghi senza terminale di servizio
status: In Progress
assignee: []
created_date: '2026-12-22 23:05'
updated_date: '2026-12-27 19:00'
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

Gap B: vedi la sezione successiva.

## Implementazione Gap B (2026-12-24, commit 98d5ad60)

Implementato con i gate completi (/simplify, code-review high, 10339 test verdi secondo il messaggio di commit). La tastiera della vista in quarantena porta ora le righe di navigazione complete, e i dialoghi bloccanti noti hanno bottoni a un tocco (callback aq:trustkey): prima di eseguire la sequenza il ponte ricattura lo schermo e obbedisce solo se lo stesso dialogo e' ancora presente. Le sequenze assumono il cursore sulla voce negativa, come lo rendeva Claude Code il 2026-12-22.

## Stato al 2026-12-26 (verifica di fable sui processi vivi)

- Mac: il ponte gira 4.25.1.dev255 (avvio 2026-12-24 13:48:16 UTC), quindi contiene Gap A e Gap B.
- bird: il ponte gira 4.25.1.dev247 (commit 2f5995e0, avvio 2026-12-23 07:38 CET), quindi NON contiene ne' Gap A (f0fb3fd2) ne' Gap B (98d5ad60). Il resoconto del 24/12 diceva "installato su entrambi i ponti": vale per i ponti del Mac, non per bird. Il deploy su bird resta da fare con ccgram-bridge-deploy.sh e richiede il GO del maintainer.

## Cosa manca per chiudere

1. Tocco dal vivo di un bottone di dialogo (Gap B) a carico normale del Mac. Il tentativo del 24/12 e' fallito per timeout del callback con load 81-90 (dettaglio in TASK-190). Lo fa il maintainer dal telefono: e' anche la prova d'uso del criterio 1 di TASK-77.
2. Giudizio del maintainer sul menu nuovo (Gap A) in uso reale.
3. Deploy di f0fb3fd2 e 98d5ad60 su bird.

## Gap B implementato (2026-12-25) e verificato dal vivo (2026-12-26)

Deploy su entrambi i ponti Mac (dev258, ramo pr/interactive-join-window,
commit e0a5f90b del fork). Verifica dal vivo nel gruppo pilota: la vista
advisory mostra i tasti di navigazione e i bottoni espliciti del dialogo
di fiducia; il click Yes ha sbloccato la sessione e la risposta e'
arrivata in telegram. Ulteriore verifica con AskUserQuestion su un'altra
cartella: stessa copertura. Il maintainer puo' rispondere dal telefono
come prova finale di usabilita'.

Il Gate A (menu sempre con preselezione mru) e' implementato nello
stesso deploy: l'istruzione nuda non lancia piu' silenziosamente sulla
cartella ricordata, ricade nel menu (test wired di regressione incluso).

## Stato al 2026-12-27 sera: cosa resta

La lista "Cosa manca per chiudere" sopra è superata in due punti: il punto 3 è fatto (bird gira dev263 dalle 12:16 CET del 27/12, quindi contiene f0fb3fd2 e 98d5ad60) e il tocco del punto 1 è stato eseguito dall'agente nel gruppo pilota il 26/12. Restano solo due giudizi del maintainer: una prova dal proprio telefono dei bottoni di dialogo e il parere sul menu nuovo in uso reale. Con quei due il task si chiude e sblocca il criterio 1 di TASK-77.

## Decisione del maintainer (2026-12-27 sera)

Menu nuovo (Gap A): "va bene così". Gap A è chiuso. Resta solo la prova dei bottoni di dialogo dal telefono del maintainer; fino ad allora nessun lavoro su questo task.
