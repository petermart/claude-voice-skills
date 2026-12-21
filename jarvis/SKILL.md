---
name: jarvis
description: Wake-word voice helper. The mic is transcribed locally all the time, but only sentences around the word "Jarvis" reach this chat, so idle talk and TV audio cost nothing. Use when the user says or types "Jarvis" to start it (e.g. "Jarvis", "start Jarvis", "turn on Jarvis"), "Jarvis stop listening" to stop it, or asks for its status. Sibling of the listen skill; works with any agent that has a shell.
---

# Jarvis

The listen helper with a wake word. While it's on, it:
- transcribes every utterance locally (Parakeet, shared settings in `~/.claude/skills/hold-my-hand/config.json`) and keeps the last few seconds as context. Nothing is sent and nothing is played unless "Jarvis" is heard.
- **"Jarvis, <request>"** or **"<request>, Jarvis"**: sends the request plus up to ~8 s of what was said just before it (marked as context, may be TV or other people). Plays the usual "Ok / On it" ack.
- **"Jarvis." / "Hey Jarvis" alone**: says "Yes?" and sends the next sentence (within 8 s). If nothing follows, it sends the preceding context if there is any, otherwise nothing.
- **after a spoken answer**: the next sentence within 8 s counts without saying Jarvis (a short follow-up window).
- **"Jarvis, stop listening"** (or "Jarvis, go to sleep" / "shut down") switches it off. Plain "stop listening" without the wake word does nothing.
- **"Jarvis, switch to listen"** (or "listen to everything") hands the mic to the listen skill (everything said is sent).
- **Taking over from listen:** saying "turn on Jarvis" while listen runs, or `$J start`, stops listen. Its waiter ends with `[listen] switched to jarvis: ...`; wait on `$J next --wait 7100` from then on. The reverse prints `[jarvis] switched to listen: ...`; then follow the listen skill.
- no screenshots, no "hold my hand" here. Starting listen or hold-my-hand stops Jarvis (one helper owns the mic). Safety watchdog: 12 h.

Tunables in `config.json`: `jarvis_words` (misheard spellings to accept), `jarvis_before_seconds`, `jarvis_context_chars`, `jarvis_wait_seconds`, `jarvis_followup_seconds`, `jarvis_max_session_minutes`.

`J=~/.claude/skills/jarvis/jarvis.py`. Same commands as `hmh.py`. Always use the full path (bare `hmh.py` talks to the wrong profile).

## When the user says "Jarvis" (start)
1. Run `$J start` (up to ~15 s while the speech model loads). If it says "already on", just re-attach the watcher.
2. Receive requests with the cheapest waiter, so the idle cost is near zero:
   - **Claude Code:** Bash with `run_in_background` and a 7200000 ms timeout: `$J next --wait 7100`. It exits when one request arrives (you're woken with it) or after ~2 h with "no new question yet". Either way, start it again right after you answer. On `stopped`, don't restart it.
   - **Only a shell:** loop `$J next --wait 100`.
3. Tell the user in one line that Jarvis is on, and that "Jarvis, stop listening" ends it.

## Answering a request
Lines look like `[jarvis] question N: <request> || context heard just before (may be unrelated, e.g. TV): <text>`.
1. Act on the request. Use the context only when the request needs it ("what did he just say", "add that to the list"); ignore it otherwise. It's speech-to-text, so expect small errors.
2. Keep the chat reply short, and speak it with `$J answer "<one to three short plain sentences, no markdown>"`. No TL;DR line on these, since `answer` already speaks.
3. If the request is a stray mention (someone just talking about Jarvis, or TV dialogue), don't act and don't speak; just re-arm the waiter.

## "Jarvis stop listening" typed in the chat
`$J stop`

## Other commands
`$J status` (state, last heard text, log tail; log at `$XDG_RUNTIME_DIR/jarvis/log.txt`), `$J mode [chat|claude|local]` (mode is shared with listen and hold-my-hand; `local` answers with a local model (any OpenAI-compatible server) for zero cloud spend), `$J app` (speech-model switcher).
