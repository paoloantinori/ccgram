# Research Report: hc remote CLI access from laptop

**Date**: 2026-12-27
**Depth**: standard
**Confidence**: HIGH

## Executive Summary

La "regressione" (niente CLI da laptop dopo il flip a hc) ha una soluzione nativa documentata: `hc machine add` sul laptop aggiunge il Mac come macchina remota e i terminali si gestiscono con la stessa sintassi dei pannelli herdr. Il maintainer non l'ha trovata perche' herdr-core e' giovane e la documentazione e' sul sito, non nel repo del bridge. Nessuno si e' lamentato perche' gli utenti attuali usano il telefono come interfaccia primaria (per cui hc e' nato).

## Findings

### hc ha un sistema macchine remoto nativo
Dalla documentazione ufficiale (https://herdr.dev/core/):
`hc machine add box@my-server` aggiunge il Mac come macchina remota.
Dopo, `hc ls` mostra i terminali del Mac insieme a quelli locali, e
`hc attach`, `hc send` etc. funzionano identici.

Il binario hc e' disponibile per Linux x86_64 e aarch64 (install.sh
pubblico), quindi il laptop puo' eseguire il client direttamente.

### Il Mac ha il supporto attivo
`hc machine ls` sul Mac risponde (lista vuota = nessuna macchina
registrata, il comando esiste e funziona). `hc --help` documenta
`machine add|ls|login|update|rename|rm`.

### Nessuno si e' lamentato perche' il progetto e' giovane
herdr-core e' il core mobile di herdr, nato per il telefono: l'interfaccia
primaria e' l'app mobile, non il CLI da laptop. Il CLI esiste ed e'
documentato, ma la community e' piccola e il caso d'uso laptop-cli-e'
remoto non e' il percorso principale.

## Confidence Assessment
- hc machine add/ls esiste e funziona sul Mac: HIGH (verificato con ssh).
- Il laptop puo' installare hc Linux: HIGH (install.sh documentato).
- L'esperienza CLI e' equivalente a herdr: MEDIUM (non testata dal
  laptop ancora; la sintassi e' documentata ma la connessione ssh
  richiede che il laptop raggiunga il Mac).

## Sources
1. https://herdr.dev/core/ (documentazione ufficiale, sezione "Every machine")
2. https://github.com/herdrdev/herdr-core (repo)
3. Verifica diretta: ssh mac, hc machine ls, hc --help
