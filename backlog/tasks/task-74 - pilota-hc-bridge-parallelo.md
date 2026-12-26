# Task 74: pilota hc, bridge parallelo su bird

Status: PILOTA MIGRATO SUL MAC il 2026-12-22 (unit di bird disabilitata, finestra ridotta da una settimana a 24h per scelta del maintainer): criteri di successo, verdetto e stato corrente vivono in TASK-77, i gate del flip in TASK-72. Quanto segue e' lo storico dell'avvio su bird. PILOTA AVVIATO E SMOKE VERDE (2026-12-11). Deploy codice su entrambi i
bridge + start della unit fatti da fable col GO del maintainer (unit attiva,
"Multiplexer backend wired: hc", event stream vivo). SMOKE punto 2 ESEGUITO da
zai via userbot (topic "smoke hc" nel gruppo pilota): flusso completo
directory browser -> provider claude -> finestra hc:t8j creata in /home/pantinor
mode=yolo; le quattro asserzioni passano sui file veri: (1) session_map pilota
contiene hc:t8j (sessione 64d0deab), (2) ~/.ccgram/session_map.json invariata
byte per byte (md5 dad25a4b identico al baseline), (3) hc_core_pin.json creato
in ~/.ccgram-hc col core 0abf3b25... atteso, (4) terminale t8j live con status
working OSC 7501 nativo. Nota operativa: /new in General NON crea (va inoltrato
come comando e trova nessuna sessione); il trigger giusto e' il primo messaggio
in un topic non legato -> directory browser. Warning d'avvio da monitorare:
BotCommandScopeChat refresh fallito (si risolve al primo /start del bot),
"Claude Code hooks incomplete, 2 missing: PermissionRequest, PreToolUse"
(config hooks di macchina, non pilota-specifico). Da qui: criteri di successo
in fondo al task (settimana, zero rollback, tre sessioni, riavvio+reboot
capiti, risposta A1).

## Obiettivo

Un terzo bridge ccgram in parallelo su bird, backend hc, gruppo Telegram
dedicato: Telegram e Herdr Mobile guidano gli stessi terminali senza toccare
i due bridge di produzione (restano su herdr classico). Niente topic muti,
niente rollback da provare. Esito del premortem (.audit/hc-cutover-premortem.md)
e della verifica di convivenza (.audit/hc-pilot-prep.md).

## Preparazione gia' fatta e verificata (2026-12-11)

- Bot @ccgmhcbot creato via BotFather (userbot Telethon, sessione in
  ~/.telegram-userbot, 600); token direttamente in ~/.ccgram-hc/.env (600),
  mai in chat.
- Gruppo forum "CCGram HC Pilot" (id -1005621709221) creato, bot invitato e
  promosso admin con change_info/manage_topics/delete/pin/invite (admin
  bypassa la privacy dei gruppi).
- ~/.ccgram-hc/.env completo: token, CCGRAM_DIR, CCGRAM_MULTIPLEXER=hc,
  CCGRAM_GROUP_ID, ALLOWED_USERS (copiato da produzione). Miniapp/API non
  impostate (produzione possiede la 8765).
- Unit ~/.config/systemd/user/ccgram-hc.service scritta, NON avviata
  (After/Wants=hc.service, Restart=on-failure, binario uv-tool condiviso).
- Drop-in hc.service.d/override.conf: Environment=CCGRAM_DIR=/home/pantinor/.ccgram-hc
  (la riga portante: gli hook dei terminali hc scrivono nella session map
  del pilota; chiude il residuo c50080be). Demone hc riavviato sano in
  finestra a zero terminali.
- DoD: stamp 72622b0a (batteria verde, format ruff allineato, gate review
  eseguiti da fable+zai sul contenuto del recinto; il commit 72622b0a e' solo
  ruff format, genitore c50080be).

## Avvio (al GO)

1. systemctl --user start ccgram-hc.service (poi enable se il periodo di
   prova regge).
2. Smoke test obbligatorio (chiude l'unico punto non riprovato live):
   /new nel gruppo pilota -> sessione hc -> verificare che
   ~/.ccgram-hc/session_map.json guadagni una chiave hc: e che
   ~/.ccgram/session_map.json NON guadagni nulla.
3. Round-trip reale da Telegram e dall'app Android sullo stesso terminale.
4. Criteri di successo (dal premortem): una settimana, zero rollback, almeno
   tre sessioni da /new, un riavvio del core e un reboot vissuti con esito
   capito, risposta scritta al coordinamento agenti (storia 1 premortem).

## DoD del task

Batteria completa + stamp prima di ogni deploy/restart dei bridge; smoke del
punto 2 documentato qui; nessuna modifica ai bridge di produzione se non
attraverso ccgram-bridge-deploy.sh; a fine pilota: decisione documentata su
flip di produzione (gate: task-72 completato, task-73 fatto, gamba restart
nelle tre forme, risposta A1).

## Note

- Dopo ogni ccgram-bridge-deploy.sh il pilota va riavviato a mano (binario
  condiviso).
- Nessun watchdog sorveglia il pilota (gap accettato).
- /send dal pilota puo' leggere file fuori da ~/.ccgram-hc (stessa classe
  bird<->Mac, gruppi del maintainer).
