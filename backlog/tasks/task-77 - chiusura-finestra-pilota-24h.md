---
id: TASK-77
title: Chiusura finestra pilota 24h (uso reale + reboot controllato + verdetto)
status: To Do
assignee: []
created_date: '2026-12-22 16:20'
updated_date: '2026-12-22 16:20'
labels: [hc, pilot, cutover]
milestone: m-0
dependencies: [TASK-74]
priority: high
ordinal: 7700
---

# Chiusura finestra pilota 24h

## Contesto

Il pilota hc vive sul Mac dal 2026-12-22 11:10 CET (finestra 24h, scelta del
maintainer al posto della settimana intera). La finestra chiude 2026-12-23
11:10 CET ma i criteri non si comprano col tempo: servono uso reale e un
riavvio controllato. Il maintainer ha chiesto di rinviare a quando ha
attenzione libera (2026-12-22 16:15).

## Checklist (tutte necessarie per il verdetto)

1. USO REALE: 2-3 sessioni vere nel gruppo pilota (CCGram HC Pilot, bot
   @ccgmhcbot) via /new da Telegram o dall'app Herdr Mobile. L'esperienza
   conta quanto la meccanica: e' il banco di prova dell'uso quotidiano su hc.
2. REBOOT CONTROLLATO DEL MAC: il maintainer riavvia il Mac quando comodo.
   Vale quattro verifiche in una: (a) il bridge pilota riparte da solo al
   boot (wait-unlock + LaunchDaemon RunAtLoad + KeepAlive), (b) l'heartbeat
   kuma sopravvive alla pausa (finestra 12 min, un reboot normale ci sta),
   (c) il core hc 0.1.23 e il resume dei terminali kept (gamba restart),
   (d) la VPN su bird resta su (gia' collaudata al boot del 17, osservazione).
3. MISURAZIONE SCAN STARTUP: al riavvio, dal log del bridge principale,
   cronometrare Starting -> prima consegna "telegram send ok". A priorita'
   37 (Interactive dal 2026-12-22 16:03): se la finestra e' di secondi, la
   causa era tutta la carestia di CPU e il bound non serve; se resta di
   decine di minuti, il fix e' il tetto al lookback della ricorrelazione
   (service.py:868, ipotesi confermata dai rilievi zai-local-ai: 2498 file /
   7,4 GB projects dir, attese per file a EOF, 3,4s CPU in 40 min) e va
   aperto task dedicato nel repo ccgram.
4. ZERO ROLLBACK: nessun intervento manuale necessario oltre i normali
   comandi durante la finestra.

## Verdetto

Con 1-4 spuntati: finestra chiusa verde, il flip di produzione entra in
agenda (gate residui: task-72 completato, task-73, bump ratificato 0.1.23,
binding legacy). Con un criterio rosso: diagnosi e decisione se la finestra
si allarga o il problema si apre come task.

## Note

- Il pilot bridge su bird resta disabilitato (migrazione Mac 2026-12-22).
- Priorita' Interactive applicata ai due plist live Mac il 2026-12-22 16:03
  (avvio 27+ min -> 6 s, PRI 4 -> 37; staging gia' Interactive).
- Se il reboot avviene oltre le 11:10 del 23/12, la finestra si intende
  estesa al momento del reboot (criterio > orologio).
