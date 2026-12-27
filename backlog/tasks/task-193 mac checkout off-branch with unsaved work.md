
## Nota di trasparenza (2026-12-27 sera)

Il commit 2a07ce94 (cherry-pick di 5f793be6 su fork/main) e' entrato
prima dei gate: la batteria era ancora in corso quando il push e' stato
eseguito, e il messaggio originale di parcheggio ("wip ... author
unknown, untested") e' rimasto senza marker Gates. Fable ha verificato
indipendentemente su quel commit: invariante di window_snapshot
rispettata, ruff pulito, pyright 0 sui tre file, 172 test herdr/contract
verdi. I gate mancanti (/simplify e code-review high) sono stati
eseguiti successivamente e sono puliti (nessun finding bloccante).
