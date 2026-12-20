---
name: hold-my-hand
description: Voice helper that watches the user's screen and routes their spoken questions into this chat. Use when the user says "hold my hand" (start it), "stop holding my hand" / "let go" (stop it), asks for its status, or wants to change who answers or its speech-to-text model ("use Claude", "use the local model", "open the speech model app"). Works with any agent, cloud (Claude) or local (Qwen etc. in OpenCode/Orca); it needs only a shell.
---

# Hold My Hand

A background helper on this computer (Linux, macOS, or Windows). While it's on, it:
- screenshots the monitor under the mouse every 5 s into a tmpfs temp folder. Anything older than 5 min is deleted, and the folder is wiped on stop.
- transcribes each spoken utterance locally (Parakeet by default) and plays a short "Ok"/"On it" so the user knows it was heard.
- **mode `chat` (default):** puts each question, with a 1568 px screenshot, in an inbox for **the agent in this chat**, i.e. you, whatever model you are. The user sees the questions and answers in this chat. You speak your reply through the helper, which mutes the mic while it talks.
- **modes `claude` / `local`:** answer out of sight with a headless Claude session or local Qwen4 on Gufo instead. Nothing to do in the chat.
- stops when the user says "stop holding my hand" (or "let go of my hand"), and by itself after 3 h. Saying "use the chat", "use Claude" or "use the local model" switches modes.

`H=~/.claude/skills/hold-my-hand/hmh.py` (it runs itself inside its own venv). Use the full path in commands.

## When the user says "hold my hand"
1. Run `$H start`. Loading takes up to ~15 s; it prints the mode and how to receive questions.
   - **If the listen skill is already running**, `start` doesn't start a second helper. It turns on listen's screenshots and says so. Keep using the listen watcher (`~/.claude/skills/listen/listen.py watch`, lines tagged `[listen]`) and `listen.py answer|zoom|frames|desktop`, and skip step 2. In that case, "stop holding my hand" (or `$H stop`) only turns the screen off and listening carries on. "Stop listening" ends it.
2. If the mode is `chat`, start receiving questions. Use whichever your harness supports:
   - **A background monitor/stream tool** (e.g. Claude Code's Monitor): run `$H watch` under it with the longest timeout. Each line `[hold-my-hand] question N: <text> | screenshot: <path>` is one spoken question. When the monitor expires and `$H status` still says running, start it again. On `[hold-my-hand] stopped`, stop watching.
   - **Only a shell** (OpenCode, local-model agents): call `$H next --wait 100` in a loop. Each call prints one question, or `no new question yet` (call it again), or `stopped` (stop looping). Keep a short status line in the chat between calls.
3. Tell the user in one line that it's on and they can just talk.

## Answering a spoken question (mode chat)
1. Look, cheapest first, and stop as soon as you can answer. The user pays per image on cloud models.
   1. Read the screenshot path that came with the question.
   2. Small text: `$H zoom X Y W H` (fractions 0-1; pixels are converted), then read the path it prints.
   3. Something that changed or scrolled away: `$H frames 2`, or `$H frames N --span SECONDS`. Three or more come back as ONE low-res contact sheet labelled by age.
   4. Not on this monitor: `$H desktop`.
2. Write the answer in the chat. It can be fuller there.
3. Speak it with `$H answer "<one to three short plain sentences, no markdown>"`.
4. The text is speech-to-text, so expect small errors. The user may also type or dictate the same thing into the chat; answer once. You only look at the screen; never click or type on the computer for them unless they ask in the chat. Don't add a TL;DR line to these answers, since `answer` already speaks them.

## "Stop holding my hand" typed in the chat
`$H stop` kills the helper and any hidden session, and deletes the screenshots and queued questions.

## Other commands
- `$H status`: state, mode, last heard text and answer, screenshot count, log tail. Full log: `$XDG_RUNTIME_DIR/hold-my-hand/log.txt`.
- `$H mode [chat|claude|local]`: show or change who answers. The running helper switches in ~2 s and says so.
- `$H app` opens the switcher page (http://127.0.0.1:4120, also "Hold My Hand Speech Models" in the app menu). There the user picks who answers and A/B-tests speech-to-text models on a recorded clip: Parakeet v2/v3/CTC/RNNT, Canary 1B, Whisper base/large-v3-turbo, or any OpenAI-compatible transcription server. Models are in `stt.py` `CATALOG`.

Settings live in `config.json` (defaults in `hmh.py` `DEFAULTS`): `dispatch` chat|headless, `answer_backend` claude|gufo, `interval_seconds` 5, `retention_seconds` 300, `wake_words` [] (set e.g. ["hey hand"] if background talk triggers questions), `max_session_minutes` 180.
