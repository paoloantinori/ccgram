---
id: TASK-76
title: Pin attestazione hc a generazione con minimo (invece di versione esatta)
status: Done
assignee: []
created_date: '2026-12-12 13:10'
updated_date: '2026-12-12 13:10'
labels: [hc, attestation, policy]
milestone: m-0
dependencies: [TASK-111]
priority: high
ordinal: 7600
---

# Pin attestazione hc: stessa generazione, minimo 0.1.22

## Obiettivo

Sostituire il pin esatto "hc 0.1.22" con una policy a stessa generazione con
minimo: sono versioni accettate quelle con major 0, minor 1, patch uguale o
superiore a 22. Decisione del maintainer 2026-12-12 ("teniamo il minimo"),
a valle della ricerca sugli aggiornamenti automatici dell'app Herdr.

## Perche'

- herdr-core si muove solo in avanti dentro la propria generazione: `hc update`
  rifiuta salti di generazione, e l'updater di herdr-app porta il core solo in
  avanti dentro GENERATION=1 (verificato sui sorgenti di herdr-app,
  update.rs `after_update_target`).
- Il core su bird e' passato a 0.1.23 il 2026-12-12 per auto-aggiornamento
  dell'app desktop: sotto il pin esatto ogni scrittura di marchio e il doctor
  avrebbero cominciato a rifiutare in silenzio su bird.
- Il token attestato per hc diventa la GENERAZIONE ("0.1"), quindi i witness
  sopravvivono agli upgrade di patch della stessa linea: gli attempt del
  journal restano recuperabili attraverso un aggiornamento di routine.

## Implementazione (commit 17a8e30a, merged in fork/main, deployato)

- native_process.py: `_NATIVE_FLOOR_BACKENDS = {"hc": (0, 1, 22)}`,
  `_version_matches_policy` (tre componenti numeriche esatte, fail-safe),
  `_attested_token` ("0.1" per hc, versione esatta per gli altri); tutte le
  tre sedi di attestazione (native_version_matches, bundle check macOS,
  code_id e prefix dei witness salvati) usano il token.
- doctor_cmd.py: warning della versione hc contro il floor, non stringa esatta.
- agterm (0.42.3), herdr (0.9.5, fork congelato) e tmux (3.8) restano a pin
  esatto, invariati.

## Nota di migrazione (accettata)

I witness emessi dal codice precedente portano il token "0.1.22" nel code_id e
NON validano sotto il prefix "0.1": le loro retirement barrier risolvono a
unknown (non riconosciute) invece che a retired. Ogni scrittura successiva al
cambio re-minta sul token nuovo. Nessun difetto, conseguenza dichiarata della
definizione del token.

## DoD

- [x] Matrice di match (0.1.22 in, 0.1.23 in, 0.1.21 out, 0.2.0 out, 1.0.0 out,
      "0.1" out, malformati out) in test
- [x] Stabilita' witness: witness emesso con token "0.1" valido dopo che la
      tabella riporta 0.1.23; prefix 0.2 o digest corto rifiutati
- [x] Doctor: stesso-generation-patch-passes testato
- [x] Batteria completa 10272 verde (run indipendente), ruff e pyright puliti
- [x] Deploy su entrambi i bridge + riavvio del pilota, estensione caricata
- [x] Live: core 0.1.23 accettato dalla policy (probe dal vivo)
