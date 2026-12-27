---
id: TASK-182
title: Reduce chronic bridge polling CPU (43% of a core at idle)
status: Open (richiede decisione di prodotto sul modello di polling a 1s: il residuo non e' riducibile a fix locale)
assignee: []
created_date: '2026-10-25 16:20'
updated_date: '2026-10-25 16:20'
labels:
  - kind/performance
dependencies: []
references: []
priority: high
ordinal: 100
---

## Description

The bridge burns a third to nearly half of a CPU core while completely
idle, on both hosts and both current build generations:

- bird, 4.17 line, 49 monitored sessions: ~43% of one core steady state
  (measured 2026-10-25: 1288 scheduler ticks over 30 s with no delivery
  activity).
- Mac, 4.14 line: ~31% of one core steady state (6.28 s CPU over 20 s).

This is chronic, not a regression of any recent change: it predates the
2026-10-25 skip-path hardening (the reverted known-good tree spun
identically) and the v4.17 shared-session-core merge (the Mac pre-v4.17
build shows it too). It was simply never measured before.

Ruled out as causes (2026-10-25 evidence): subprocess spawn storms (zero
execve in a 4 s strace of the spinning process), herdr socket connection
storms (daemon log quiet), journald saturation side effects (CPU
unchanged after the flood source was removed). The spin is in-process
asyncio work with ~150 syscalls/s (fcntl/getsockopt heavy, negligible
write volume): a hot await/yield loop in the polling path.

## Progress 2026-10-25 (evening)

SLICE 1 SHIPPED (fork/main cbb9d426, deployed on both bridges): the
per-cycle transcript prefix re-verification (full read + sha256 of the
whole consumed prefix, twice per cycle) is now marker-fast-path for
appends with exponential digest backoff; deterministic side-by-side on
30 poll cycles over a 10 MB transcript: 90 digest calls / 902.7 MB
hashed on the old line vs 2 calls / 20 MB on the new one; all
replacement-protection tests green unchanged (branch
fix/prefix-verify-cost, commits 8ecc7ab1..cbb9d426).

MEASURED STEADY STATE AFTER SLICE 1 (298 s cProfile of the live-shaped
foreground run, /tmp/ccgram-prof.out): the remaining cost decomposes as
(1) pyte screen rendering driven by handlers/polling/polling_state.py:
parse_with_pyte re-feeding FULL pane captures every tick:
pyte/screens.py render hit ~7M internal calls, the biggest named item;
(2) sha256 prefix verification with the new 32-cycle backoff cap;
(3) transcript JSON parsing of genuinely new entries. Live CPU now
17-31% of a core depending on agent activity (was 30-43% baseline).

INDEPENDENT VERIFICATION (skeptic agent, fresh session, 2026-10-25):
the twice-per-cycle mechanism is CONFIRMED by code reading of 2c627d29
(and a third unconditional digest site was found in
_prepare_observed_generation, gated by the fix); an independent harness
reproduced 61 digest calls / 610.7 MB hashed pre-fix vs 1 / 10 MB
post-fix (the in-session harness numbers 90/902.7 MB used a different
append schedule and are superseded); tests 42 focused + 8124 full and
live post-fix CPU 18-19% independently reproduced. The live before/after
A/B and the pyte attribution of the remaining cost stay unproven.

## SLICE 2 SHIPPED (2026-10-25 late, fork/main d0b098d7, both bridges)

Escape-free captures skip pyte entirely (staged admission: isprintable,
isascii, wcwidth on the remainder, margin check; 68 us vs 6823 us per
feed+display on a 44-line 2.9 KB capture, 100x). Deliberate behavior
change on the herdr path: bare-LF captures no longer render cumulatively
staggered (pyte LNM-off artifact present since the tmux-era wrapper);
parity tests pin the CRLF-equivalent frame. Follow-up idea from the
altitude review (not built): a captures_rendered_text capability on the
multiplexer seam so text backends skip the ScreenBuffer cycle entirely.

## HONEST ACCEPTANCE STATUS: 5% NOT REACHED, AND WHY

Slices 1 and 2 removed exactly the two named hotspots (verified
deterministically: digests 902 MB to 20 MB per 30 cycles; pyte feed+display
100x), but live steady-state CPU on bird is still ~18-19% of a core
(measured twice past the startup sweep) versus the 30-43% baseline. The
profile shows the remaining cost is DISTRIBUTED across the whole 1 s
polling machinery (49 sessions' mtime scans, 11 windows' status work,
parse of genuinely new entries, asyncio overhead), not concentrated in a
named function: no single-site fix reaches 5%. Reaching it requires doing
less work per tick (adaptive polling: active windows at 1 s, idle ones at
10-30 s, or event-driven status), which changes freshness behavior and is
a product decision for the maintainer. This task stays Open with that
decision point; slices 1 and 2 are kept regardless (real costs removed,
100x and 100x locally, measured numbers above).

## REVIEW HARDENING SHIPPED (2026-10-26, fork/main 99d21f84, both bridges)

A high-effort review of the fast path (run by the maintainer) found
three verified defects and one measured gap, all fixed: CRLF replay
join (pyte re-staggered fast lines on fallback), bare-LF normalization
on the escape-free fallback (identical rendering on both paths, no
phantom hash flips in shell_capture), raw feed always attempted after a
replay exception (shared _feed_pyte helper), and newline-terminated
exact-margin rows now ADMIT: frames carrying Claude Code full-width
separators had been permanently relegated to ~9x pyte re-emulation
(0.65 ms vs 0.07 ms per feed, measured); they now stay fast. Gates:
/simplify 3 passes, /code-review high 8 angles, suite 8154, pyright 0/0
(BoomStream stub got the file's own type-ignore idiom). Steady-state
CPU after deploy: 15-18% of a core (two windows, past the sweep), from
the 30-43% baseline.

## UPSTREAM PORT STATUS (chiuso: assorbito upstream in v4.22.0)

Aggiornamento 2026-12-26, letto su GitHub: l'issue #354 e la PR #355 sono state aperte il 2026-10-25. Il maintainer upstream ha chiuso la PR senza unirla il 2026-11-09 e ha riscritto la correzione in #379 (append verificati con dimensione, tail marker e hash incrementale, digest completo solo al cambio di inode, nessuno schedule di backoff), rilasciata in v4.22.0 con co-author; #354 e' chiusa come completata. Il fork la contiene dal merge v4.25. Nessun lavoro upstream residuo su questo tema. Il paragrafo sotto e' lo stato storico del 2026-10-25.

Upstream main moved to v4.18.4 (refactor #350 isolated monitor/lifecycle
callbacks) and the 5-commit cherry-pick (branch pr/transcript-prefix-rehash,
aborted) conflicts structurally in transcript_reader.py + tests (10 hunks).
The port needs the marker fast path and digest backoff re-applied to the
refactored read path; do it in a fresh session against upstream/main, then
open the upstream issue + PR together (approved by the maintainer). The
codex system-entry issue is DEPRIORITIZED for this round per maintainer
(we do not run codex); fold it into the #343 contribution later if that
lands first.

## NEXT (hotspot 1 named)

parse_with_pyte should feed only the delta since the last capture or
skip unchanged captures entirely (content-hash gate like live_view's);
protects the same buffers, cost moves from O(captured bytes) per tick
to O(delta). After that lands, re-measure with the tick-delta method;
if still above 5%, the residual is the 1s polling model itself
(interval tuning is a product decision, not a bug).

## Acceptance

- The hot loop is NAMED with a profile or equivalent evidence (py-spy
  does not support Python 3.15; use a sampling hack, asyncio
  instrumentation, or a bisection of the polling components), not guessed.
- Steady-state CPU on bird with ~49 monitored sessions is below 5% of a
  core, measured with the same /proc/<pid>/stat tick-delta method, with
  no change in delivery latency or status freshness.
- The measurement method is recorded here so the number stays
  explainable (see the explain-the-number principle: what limits the
  cost, what the new cost is, why).

## Decisione del maintainer (2026-12-27 sera)

Rimandato: non è il momento. Nessun lavoro finché il maintainer non lo riapre.
