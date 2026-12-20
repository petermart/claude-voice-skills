#!/usr/bin/env python3
"""Listen: the Hold My Hand voice helper without the screen. Same commands as hmh.py (start, stop, status,
watch, next, answer, mode, app); it just runs that helper in its voice-only "listen" profile."""
import os, sys

HMH = os.path.expanduser("~/.claude/skills/hold-my-hand/hmh.py")
os.environ["HMH_PROFILE"] = "listen"
os.execv(sys.executable, [sys.executable, HMH] + sys.argv[1:])
