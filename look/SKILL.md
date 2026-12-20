---
name: look
description: Take one screenshot of the user's screen on demand and look at it. Use when the user says or types "look at this", "can you see this", "do you see this", "take a look", "what's on my screen" or similar, and no screenshot came with the message. One picture only, no continuous capture (that's hold-my-hand).
---

# Look

One fresh screenshot of the monitor under the mouse, on demand.

1. Run `~/.claude/skills/hold-my-hand/hmh.py look`. It prints the path of a JPEG at most 1568 px wide; no helper needs to be running.
2. Read that path and answer from it. For small text, zoom with your image viewer or take another look after the user scrolls; for every monitor at once, use `hmh.py desktop`.

## With listen running
The listen helper does this by itself: a spoken question that matches these phrases arrives on the `[listen]` watcher already ending in `| screenshot: <path>`. Just read that path; don't take a second one. If listen is in hold-my-hand mode (screen on), every question already has a screenshot.

Screenshots land in the helper's tmpfs folder (`$XDG_RUNTIME_DIR/hold-my-hand/out`) and are pruned after 10 minutes.
