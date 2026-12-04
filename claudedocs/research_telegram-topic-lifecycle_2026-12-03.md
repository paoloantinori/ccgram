# Research Report: gestione automatica dei topic Telegram oltre i limiti del Bot API

**Date**: 2026-12-03
**Depth**: deep (high)
**Confidence**: HIGH sul gap del Bot API e sulla via MTProto; MEDIUM sui rischi userbot (politiche non documentate formalmente)

## Executive Summary

Il Bot API non ha alcun metodo per elencare i topic di un forum, confermato fino all'API attuale: il gap non si chiude lato bot. La via che lo chiude davvero è MTProto: `messages.getForumTopics` elenca tutti i topic (titolo, id, stato closed) ma, verificato empiricamente, viene rifiutato alle sessioni bot ("cannot be executed as a bot", Telethon issue #4160), quindi richiede una sessione utente Telethon dedicata all'amministrazione. Le alternative senza MTProto sono due e si combinano bene: lifecycle morbido con `closeForumTopic` (i topic chiusi restano visibili, ricercabili, riapribili: il mucchio diventa gestibile a vista senza cancellazioni) e il pattern reply-thread (un solo topic longevo, sessioni come catene di risposte) che elimina alla radice il churn di creazione ma stravolge l'UX di ccgram.

## Findings

### 1. Il Bot API non elenca i topic, confermato all'API corrente (HIGH)

I metodi forum esposti sono solo: createForumTopic, editForumTopic(Name), closeForumTopic, reopenForumTopic, deleteForumTopic, unpinAllForumTopicMessages, getForumTopicIconStickers. Nessun elenco, nessun conteggio messaggi, nessuna ricerca per id. Il changelog 2024-2026 non introduce enumerazione; l'unico server alternativo (tdlib/telegram-bot-api) espone le stesse primitive bot. La sola primitiva di verifica esistente è negativa (un probe su un id noto fallisce con Topic_id_invalid se il topic è sparito: è esattamente ciò che ccgram usa già).

### 2. MTProto `messages.getForumTopics`: l'unica enumerazione reale (HIGH sul metodo, MEDIUM sull'uso da bot)

`messages.getForumTopics#3ba47bff` (peer, q, offset_date, offset_id, offset_topic, limit) restituisce la lista completa dei topic del forum: id, titolo, icona, stato closed, e può paginare. La documentazione Telethon dice "Both users and bots may be able to use this request", ma il report empirico (Telethon issue #4160) mostra il rifiuto reale per account bot: "The method you tried to invoke cannot be executed as a bot". Conclusione: serve una sessione UTENTE (Telethon con api_id/api_hash dell'account del maintainer), che può essere solo-lettura e limitata alla chat del bridge. Rischio ToS: Telegram persegue gli userbot spam e le automazioni mass-distribution; un userbot personale admin-duty con richieste a bassa frequenza (una riconciliazione a settimana: una chiamata, poi N deleteForumTopic via Bot API) è uso comune e non ha precedenti di ban documentati, ma è il tuo account in ballo: il rischio è reputazionale/tos, non tecnico. Implementazione: sidecar script (o dipendenza opzionale) di ~80 righe.

### 3. Lifecycle morbido: close invece di delete (nativo Bot API, MEDIUM-HIGH)

`closeForumTopic` richiede can_manage_topics (che il bot già ha) e chiude il topic senza cancellarlo: resta visibile nell'elenco, ricercabile, riapribile con reopenForumTopic. Per un mucchio di topic morti ciò significa: archiviazione visiva gestibile (i chiusi affondano nell'elenco e sono distinguibili), niente perdita irreversibile, niente MTProto. Combinabile con una cancellazione batch periodica volontaria (quando il mucchio chiuso infastidisce, si cancella a mano in un gesto). Nota UX: risolve anche la severità di "cancellare il topic di una sessione attiva ammazza l'agente": la chiusura può archiviare il topic mentre la sessione vive, separando archive (topic) da stop (sessione). Nota tecnica: il General topic non è cancellabile né chiudibile; i topic chiusi da un admin possono essere riaperti da admin.

### 4. Pattern reply-thread: un solo topic, sessioni come catene (MEDIUM come alternativa, LOW per ccgram)

In un forum, ogni risposta con reply_to_message_id dentro un topic resta nella catena; il routing bot usa message_thread_id. Progetti comparabili (es. hermes-agent di NousResearch, documentazione Telegram del progetto) instradano le risposte nella catena del messaggio sorgente invece di creare topic per sessione: zero churn di creazione, zero orfani per costruzione (il topic unico è uno e noto), l'identità di sessione vive nell'ancora del messaggio e nelle quote-link. Costo per ccgram: enorme, perché tutta l'architettura è topic-per-sessione (binding, rebind familiare, icone identità, dead-topic policy). Vale come direzione di lungo periodo o per un'istanza futura, non come patch.

### 5. Ledger completo e reconciliamento (MEDIUM-LOW)

Persistere id->metadata a ogni creazione e riconciliare contro edit/close/delete eventi elimina gli orfani futuri da perdita di stato (oggi i binding vivono in state.json e sono l'unico ricordo dei topic). Non risolve gli orfani esistenti, non aggiunge enumerazione, e ccgram già fa l'essenziale (bindings + retired_topics). Valore reale solo se abbinato al punto 2 (il ledger diventa il lato ccgram del diff con l'enumerazione MTProto).

### 6. Cosa fanno gli altri (LOW-MEDIUM)

L'ecosistema dei support-bot su forum (aiogram ticket-tool family) evita il problema per costruzione: il bot crea ogni topic e non lo perde mai (creazione = fonte di verità persistente), e gli orfani li crea solo l'utente a mano, caso che accettano. Nessun progetto trovato che risolva la discovery post-perdita-di-stato senza MTProto: il gap è reale e sentito (la domanda StackOverflow del 2023 è ancora aperta senza risposta Bot-side).

## Ranking azionabile

1. **Sidecar MTProto di riconciliazione** (risolve tutto: elenca, confronta col ledger, cancella solo gli orfani confermati). Rischio ToS personale, peso basso. Prerequisito empirico: probe di 15 righe con sessione utente per confermare la paginazione sulla tua chat.
2. **Close-don't-delete come default di pulizia** (nativo, tre righe: il flag autodelete passa da delete a close + drain periodico manuale). Rende il mucchio visivamente governabile oggi stesso.
3. **Ledger + reconciliamento** (complemento del 1, poco utile da solo).
4. **Reply-thread** (ridisegno di lungo periodo, non patch).

Combinazione consigliata: 2 subito (mitiga la scomodità senza rischi), 1 come tool on-demand quando vuoi lo sweep profondo, 3 come igiene interna al prossimo giro sul codice.

## Confidence Assessment

- HIGH: assenza del metodo di enumerazione nel Bot API; esistenza e firma di messages.getForumTopics; rifiuto empirico per account bot; semantica di closeForumTopic.
- MEDIUM: politiche ToS su userbot admin-duty (Telegram non documenta soglie; il rischio è per natura non quantificabile); stabilità futura del metodo MTProto.
- Non verificato da qui: che GetForumTopics pagini oltre 100 topic senza limiti pratici sulla tua chat (probabile, non testato); comportamento dei client ufficiali su topic chiusi in massa.

## Sources

1. https://core.telegram.org/bots/api - Bot API ufficiale: primitiva forum (nessun elenco).
2. https://tl.telethon.dev/methods/messages/get_forum_topics.html - messages.getForumTopics: firma, paginazione, "users and bots may be able to use".
3. https://github.com/LonamiWebs/Telethon/issues/4160 - rifiuto empirico del metodo per account bot.
4. https://stackoverflow.com/questions/76757112/ - domanda storica sull'enumerazione (ancora senza via Bot-side).
5. https://github.com/stebin-george/TelegramForwarder/blob/main/list_forum_topics.py - enumerazione con sessione utente, esempio completo.
6. https://gramio.dev/telegram/methods/closeforumtopic e https://docs.staticgram.top/methods/closeForumTopic - semantica di closeForumTopic (can_manage_topics, visibilità post-chiusura).
7. https://github.com/NousResearch/hermes-agent/blob/main/website/docs/user-guide/messaging/telegram.md - routing reply-based di un bridge comparabile.
8. https://www.bitbear.net/en-US/blog/telegram-forum-bot-topic-routing - routing topic/thread lato bot.
9. https://github.com/topics/forum-topics - ecosistema support-bot su forum topics (creazione come fonte di verità).
