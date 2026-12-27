---
id: TASK-194
title: Correggere il commento sul delay background (15s non 12s) in telegram_rate_limiter.py
status: To Do
assignee: []
created_date: '2026-12-27'
updated_date: '2026-12-27'
labels: [docs, rate-limiter]
milestone: m-0
dependencies: []
priority: low
ordinal: 19400
---

# Correggere il commento sul delay background

## Contesto

Sulla PR upstream #282 (fusa) il bot Greptile ha segnalato che il commento
in telegram_rate_limiter.py:56 sottostima il delay: quattro release
interattive prima del prossimo token background significano ~15 secondi
al ceiling di 20/min, non i 12 dichiarati. Ho promesso la correzione in
una reply pubblica: la promessa va mantenuta.

## Cosa fare

Aggiornare il commento alla riga ~56 di
src/ccgram/telegram_rate_limiter.py per dichiarare ~15 secondi invece
di ~12, coerente con il comportamento effettivo dello scheduler
(quattro release interattive prima del prossimo background token).
