# Claude voice skills

Talk to [Claude Code](https://claude.com/claude-code) out loud. Speech is turned into text **on your own machine**, lands in the chat as a question, and the answer is read back to you.

| Skill | Say | What it does |
|---|---|---|
| **listen** | "listen" / "stop listening" | Hands-free voice chat with Claude. No screenshots. |
| **hold-my-hand** | "hold my hand" / "stop holding my hand" | Same, plus a screenshot every few seconds so Claude can see what you're doing. Good for learning a new app or a setup flow. Inside listen, "hold my hand" turns the screenshots on. |
| **look** | "can you see this?" | One screenshot on demand. No constant capture. |
| **jarvis** | "Jarvis, ..." / "Jarvis, stop listening" | Always-on wake word. Everything is transcribed locally, but only sentences with "Jarvis" (plus a few seconds of what came just before, as context) reach Claude, so TV audio and room chatter cost nothing. "Turn on Jarvis" / "Jarvis, switch to listen" hand the mic back and forth. |

Waiting for you to talk costs nothing; only the questions you actually ask reach Claude. Say "use the local model" to have a local LLM answer instead (any OpenAI-compatible server).

## How it works

- **Speech to text:** [Parakeet TDT 0.6B v2](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v2-onnx) via `onnx-asr`, on the CPU. Downloaded once from Hugging Face. Other models (Canary, Whisper, any OpenAI-compatible transcription server) can be picked in a small local web app: `hmh.py app`.
- **Voice activity detection:** WebRTC VAD. The mic is muted while the helper is talking, so it doesn't hear itself.
- **Into the chat:** questions go to a local inbox. Claude waits on `hmh.py next --wait N` and answers with `hmh.py answer "..."`.
- **Speech out:** if the [tldr skill](https://github.com/petermart/tldr-skill) (local Kokoro voice) is installed, it uses that voice. Otherwise it uses the computer's own voice: `say` on macOS, `spd-say` / `espeak-ng` on Linux, Windows' built-in speech on Windows.

## Platforms

Everything that differs between systems is in `hold-my-hand/plat.py`.

| | Linux | macOS | Windows |
|---|---|---|---|
| Status | tested daily (Fedora, KDE Plasma) | supported | best effort, untested |
| Screenshots | Spectacle (monitor under the mouse) | `screencapture` (main display) | Pillow `ImageGrab` |
| Audio out | `pw-play` / `paplay` / `aplay` | `afplay` | `winsound` |
| Spotting Claude's own voice | `/proc` | `psutil` | not needed (plays in-process) |

**macOS:** the first time, allow your terminal app (Terminal, iTerm, VS Code, …) to use the **Microphone** and to **Record the Screen** in System Settings → Privacy & Security. Restart the terminal after granting Screen Recording.

**Linux on another desktop:** without Spectacle (KDE), change `screenshot()` in `plat.py` to your tool, e.g. `grim` (Sway/Hyprland) or `gnome-screenshot`.

## Install

```bash
git clone https://github.com/petermart/claude-voice-skills
cd claude-voice-skills
cp -r hold-my-hand listen look jarvis ~/.claude/skills/
python3 -m venv ~/.claude/skills/hold-my-hand/.venv
~/.claude/skills/hold-my-hand/.venv/bin/pip install -r requirements.txt
```

On Windows, use `py -m venv` and `.venv\Scripts\pip`.

Then in Claude Code, say or type "listen". The first start downloads the speech model (~600 MB).

Settings live in `~/.claude/skills/hold-my-hand/config.json` (defaults are at the top of `hmh.py`): speech model, wake words, barge-in volume, session limits.
