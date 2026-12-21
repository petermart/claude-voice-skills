---
name: listen
description: Voice-only helper that routes the user's spoken questions into this chat, without screenshots. Use when the user says "listen" (start it) or "stop listening" (stop it), or asks for its status. Like hold-my-hand but it never looks at the screen. Works with any agent that has a shell.
---

# Listen

The Hold My Hand voice helper with the screen turned off. While it's on, it:
- listens to the mic and transcribes each utterance locally (Parakeet by default), then plays a short "Ok" / "On it" so the user knows it was heard.
- takes **no screenshots** and sends no images.
- **mode `chat` (default):** puts each spoken question in an inbox for **the agent in this chat**, i.e. you. You answer in the chat and speak your reply through the helper.
- ignores the mic while anything is talking (its own voice, the TL;DR voice, the acks) unless the user talks louder than `barge_in_rms`, and filters out its own acknowledgement phrases.
- stops when the user says "stop listening", and by itself after 3 hours.

It shares code, settings (`config.json`) and the speech-model switcher with `~/.claude/skills/hold-my-hand`. Only one helper owns the mic at a time.
The wake-word sibling is `~/.claude/skills/jarvis` (only speech around "Jarvis" is sent); starting either stops the other.

## "Hold my hand" while listening
- **Said aloud:** listen turns screenshots on in the same session ("I can see your screen now"). Questions keep arriving on the same `[listen]` watcher, now ending in `| screenshot: <path>`. Look at the screen as the hold-my-hand skill describes, using `$L zoom|frames|desktop`.
- **Typed in the chat:** following the hold-my-hand skill, `hmh.py start` sees listen running and turns its screen on instead of starting a second helper. Keep the existing listen watcher.
- **"Stop holding my hand"** (said aloud, or `hmh.py stop` typed): screenshots go off and are deleted, and it keeps listening ("I'm still listening").
- **"Stop listening"** ends everything, with or without the screen on.

`L=~/.claude/skills/listen/listen.py`. It takes the same commands as `hmh.py`. Use the full path in commands.

## Switching to Jarvis
- **Said aloud** ("turn on Jarvis", "switch to Jarvis", or just "Jarvis"): listen says "switching to Jarvis", stops, and starts Jarvis itself.
- **Typed, or a spoken question asking for Jarvis that reached you anyway:** run `~/.claude/skills/jarvis/jarvis.py start`; it stops listen.
- Either way the listen waiter ends with `[listen] switched to jarvis: ...`. Don't restart it: follow the jarvis skill and wait on `jarvis.py next --wait 7100` instead. "Jarvis, switch to listen" hands back the same way.

## When the user says "listen"
1. Run `$L start` (up to ~15 s while the speech model loads).
2. If the mode is `chat`, receive questions:
   - **Background shell command, preferred** (Claude Code: Bash with `run_in_background` and a 7200000 ms timeout): run `$L next --wait 7100`. It exits as soon as one question arrives (you're woken with it), or after about 2 hours with "no new question yet". Either way, start it again in the same turn, right after you answer. Idle cost is one wake-up per 2 hours instead of one per 30 minutes with a monitor, and each question already wakes you. On `stopped`, don't restart it.
   - **A background monitor tool**: run `$L watch` under it with the longest timeout. Each line `[listen] question N: <text>` is one spoken question. Monitors expire after 30 minutes and must be restarted, so this costs more when idle.
   - **Only a shell:** loop `$L next --wait 100`. It prints one question, `no new question yet` (call again), or `stopped` (stop looping).
3. Tell the user in one line that it's listening and that "stop listening" ends it.

## Answering a spoken question
1. Answer in the chat. There is no screenshot, so answer from the words and the conversation. If you truly need to see the screen, say so; the user can switch to "hold my hand".
2. Speak a short version with `$L answer "<one to three short plain sentences, no markdown>"`.
3. The text is speech-to-text, so expect small errors. If a "question" is just an echo of something spoken aloud (a TL;DR line, an "Ok" / "On it"), ignore it and don't speak a reply. Don't add a TL;DR line to these answers, since `answer` already speaks them.

## "Stop listening" typed in the chat
`$L stop`

## Other commands
`$L status` (state, last heard text, log tail; log at `$XDG_RUNTIME_DIR/listen/log.txt`), `$L mode [chat|claude|local]`, `$L app` (speech-model switcher, shared with Hold My Hand).
