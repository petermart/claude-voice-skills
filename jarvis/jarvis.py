#!/usr/bin/env python3
"""Jarvis: the Hold My Hand voice helper in its wake-word profile. Everything is transcribed locally, but only the
sentences around the word "Jarvis" reach an agent. Same commands as hmh.py (start, stop, status, watch, next,
answer, mode, app)."""
import os, sys

HMH = os.path.expanduser("~/.claude/skills/hold-my-hand/hmh.py")
os.environ["HMH_PROFILE"] = "jarvis"
os.execv(sys.executable, [sys.executable, HMH] + sys.argv[1:])
