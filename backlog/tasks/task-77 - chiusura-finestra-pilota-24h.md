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

## Esito uso reale (2026-12-22 sera, sessione 1 su 2-3)

Eseguita da ccg-hc-zai via userbot Telethon per delega del maintainer. Il
flusso meccanico funziona MA ha trovato un difetto reale di consegna.

Sequenza: topic "uso reale 1" (141) -> directory browser -> provider claude
-> mode yolo -> finestra hc t5 creata su /Users/pantinor (20:35 UTC). Tre
attriti trovati:

1. QUARANTENA ANTICIPATA: al primo avvio il verify del foreground non vede
   claude entro 30s ("Bypass permissions prompt not detected") e il topic
   viene messo in quarantena, mentre claude era semplicemente lento a
   partire. Il termine della corsa e' il dialogo "Trust this folder?" che
   blocca claude in status blocked.
2. RECUPERO FUNZIONA: dal telegram "try again" fa il relink automatico
   (sessione 47d2e52b, hookless hc:t5) e mostra la vista del terminale
   bloccato. Il dialogo trust va risposto a mano (hc keys, o dal terminale);
   dopo, claude e' idle al prompt.
3. DIFETTO DI CONSEGNA (il piu' grave): il prompt ripetuto arriva, claude
   risponde correttamente NEL TERMINALE ("Si, ci sono. Ciao Paolo..."),
   il ponte consegna la riga di stato "Churned for 24s - done" ma il testo
   della risposta NON arriva mai a Telegram, senza alcun errore nel log del
   pilota (ultimo send ok thread 141 alle 20:37:17 UTC, poi nulla). Il
   prompt pendente pre-sessione ("ciao, apro una sessione") e' andato perso
   nella quarantena. Sospetto: il seed dell'offset alla relink della
   sessione hookless (il relink dice "earlier output is not replayed" ma la
   risposta e' POSTERIORE al relink).

Evidenze: log pilota Mac ccgram-hc.log 20:34-20:37 UTC; hc read t5;
messaggi thread 141 letti via userbot. Il mio click provider duplicato ha
inoltre beccato la race guard del provisioning (traceback atteso e
correttamente rifiutato: funzionamento corretto).

Prossimo passo: la sessione 1 resta aperta e viva (t5) per la prova d'uso
dal telefono del maintainer; aprire le sessioni 2-3 ora riprodurrebbe lo
stesso gap: prima diagnosticare il punto 3, poi riprendere il conteggio.

## Sessione 2 (2026-12-22 notte, post-fix) e stato del criterio 1

Fix del gap di consegna deployato su entrambi i bridge Mac (dev247,
2f5995e0): seed di prima-registrazione dopo l'ultimo prompt utente
recente, limitato dal cap di replay, mai a zero su errore I/O. Verifica
end-to-end dopo cura manuale dell'attribuzione: prompt, thinking e
risposta consegnati nel topic giusto. Sessioni usate davvero: 2 di 2-3.

Due nuovi rilievi dalla sessione 2, file in TASK-190:
- l'orphan watch ha rubato il transcript fresco di t6 per la finestra t5
  (entry stale, candidato fresco, nessun claim della giovane t6):
  cross-delivery osservata e curata a mano; serve corroborazione per
  testo consegnato (design in TASK-190);
- risposta duplicata per un turno (seed + vivo sovrapposti) e un retry
  perso nella rampa di restart del long-poll.

Il dialogo "Trust this folder?" di Claude Code resta da rispondere a mano
alla prima sessione per cwd (hc keys down enter, o dal terminale): e'
l'attrito che innesca la quarantena; con il seed fix la risposta non si
perde piu', arriva dopo il tick di ricollegamento (max ~60-90s).

## Sessione 3 e rilievo decisivo del maintainer (2026-12-22 notte)

Il maintainer ha aperto il terzo topic da Telegram ("ciao", thread 177,
t7): conferma in campo che da solo Telegram NON si puo' scegliere la
cartella (l'mru ha bypassato il menu) NE' rispondere ai dialoghi del
programma (Trust this folder? senza pulsanti raggiungibili; la vista del
terminale in quarantena e' read-only). Citazione: "se risolvi tu per me,
mascheriamo il problema e basta". Corretto: i criteri di uso reale si
misurano senza terminali di servizio. I due gap sono TASK-191 e il
verdetto del criterio 1 resta rosso finche' non sono risolti o accettati.
