#!/usr/bin/env python3
"""Hold My Hand: a voice-driven helper that can see your screen.

While it is on, it screenshots the monitor under your mouse every few seconds into a small temp folder
that prunes itself, and listens to the mic. Each spoken question (plus the newest screenshot) goes to:
  mode chat    the agent in the chat that started it (Claude Code, OpenCode, Orca: cloud or local model), so you
               see the conversation there; that agent speaks its reply with `hmh.py answer`
  mode claude  a hidden headless Claude session          mode local  a hidden local Qwen4 on Gufo
Answers are spoken in your TL;DR voice (Kokoro). Saying "stop holding my hand" turns everything off and deletes
the screenshots. Say "use Claude", "use the local model" or "use the chat" to switch modes.

    hmh.py start | stop | status        control the background helper
    hmh.py mode [chat|claude|local]     show or change who answers
    hmh.py watch                        (chat agent, under a monitor tool) one line per spoken question
    hmh.py next [--wait S]              (chat agent, shell only) wait for the next spoken question
    hmh.py answer TEXT                  (chat agent) speak the reply, with the mic muted meanwhile
    hmh.py run                          the helper itself, in the foreground (start runs this detached)
    hmh.py frames N [--span S]          last N screenshots; 3+ become one low-res contact sheet
    hmh.py zoom X Y W H                 full-res crop of the latest shot, fractions 0-1
    hmh.py desktop                      fresh shot of every monitor, downscaled
    hmh.py ui [port]                    the speech-model switcher page (default http://127.0.0.1:4120)
    hmh.py app                          start the switcher if needed and open it in the browser
    hmh.py say TEXT                     speak TEXT in the helper's voice
"""
import tempfile
import base64, glob, importlib.util, io, json, os, queue, random, re, shutil, signal, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
VENV_PY = os.path.join(HERE, ".venv", "bin", "python")
if os.path.realpath(sys.executable) != os.path.realpath(VENV_PY) and os.path.exists(VENV_PY):
    os.execv(VENV_PY, [VENV_PY, os.path.abspath(__file__)] + sys.argv[1:])   # always run inside the skill's venv

PROFILE = "listen" if os.environ.get("HMH_PROFILE") == "listen" else "hand"
LISTEN = PROFILE == "listen"                 # "listen": voice only, no screenshots ("listen" / "stop listening")
_RUN = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/hold-my-hand-{os.getuid()}"
STATE = os.path.join(_RUN, "listen" if LISTEN else "hold-my-hand")
OTHER_PIDFILE = os.path.join(_RUN, "hold-my-hand" if LISTEN else "listen", "daemon.pid")
LISTEN_CONTROL = os.path.join(_RUN, "listen", "control")     # "eyes on" / "eyes off", written by hmh.py start/stop
TAG = "[listen]" if LISTEN else "[hold-my-hand]"
PHRASE = {   # what it says, per profile
    "hello": "I'm listening." if LISTEN else "I've got your hand. Ask me anything about your screen.",
    "bye": "Okay, I'll stop listening." if LISTEN else "Okay, letting go.",
    "here": "I'm listening." if LISTEN else "I'm here.",
    "watchdog": "I've been listening for a while, so I'm stopping now." if LISTEN
                else "I've been holding your hand for a while, so I'm letting go now.",
    "already": "already listening" if LISTEN else "already holding your hand",
}
SHOTS = os.path.join(STATE, "shots")
OUT = os.path.join(STATE, "out")            # crops/contact sheets made for Claude
PIDFILE = os.path.join(STATE, "daemon.pid")
STATUS = os.path.join(STATE, "status.json")
LOG = os.path.join(STATE, "log.txt")
CONFIG = os.path.join(HERE, "config.json")
TLDR_DIR = os.path.expanduser("~/.claude/skills/tldr")

DEFAULTS = {
    "stt_model": "parakeet-tdt-0.6b-v2",
    "stt_http_url": "", "stt_http_model": "", "stt_http_key": "",
    "interval_seconds": 5,           # screenshot cadence
    "retention_seconds": 300,        # screenshots older than this are deleted (temp folder clears itself)
    "dispatch": "chat",              # "chat": questions go to the chat of the agent that started it (you see them there)
                                     # "headless": answered out of sight by answer_backend
    "answer_backend": "claude",      # headless only: "claude" (claude -p) or "gufo" (local Qwen4 via llama-swap)
    "answer_model": "sonnet",        # model for the helper's Claude session
    "gufo_url": "http://127.0.0.1:8090/v1/chat/completions",
    "gufo_model": "qwen4",
    "gufo_key_file": "~/.config/opencode/llama-swap-key",
    "max_session_minutes": 180,      # watchdog: switch off by itself after this long (0 = never)
    "listen_max_session_minutes": 180,   # the same for the listen profile (0 = listen until told to stop)
    "answer_timeout_seconds": 120,
    "turns_per_session": 20,         # start a fresh Claude session after this many questions (keeps context cost down)
    "wake_words": [],                # empty: every utterance is a question. e.g. ["hey hand"] to require a prefix
    "min_words": 2,
    "full_px": 1568,                 # long edge for 1-2 frames (Claude downsizes past this anyway)
    "proxy_px": 512,                 # long edge per tile once 3+ frames are combined
    "max_frames": 12,
    "vad_aggressiveness": 2,
    "silence_ms": 900,
    "barge_in_rms": 3000,            # while it's talking, the mic only counts sound louder than this (int16 RMS);
                                     # its own voice through the speakers stays below. Peaks are logged to tune it.
}

LOOK_RE = re.compile(r"\b(can|could|do|did) you (see|look at|read) (this|that|it|these|my screen|what)\b|\blook(ing)? at (this|that|my screen|the screen|these)\b"
                     r"|\b(see|check) (this|that) (out|here)\b|\bwhat am i looking at\b|\bwhat'?s on my screen\b|\btake a look\b")
HAND_STOP_RE = re.compile(r"\b(stop|quit|end|done)\b.{0,12}\bhold(ing)?\s+my\s+hand\b|\blet go of my hand\b|\bstop hand ?holding\b")
HAND_START_RE = re.compile(r"^\W*(ok(ay)?\W+)?(hey\W+)?(please\W+)?(now\W+)?hold my hand( again)?\W*$")
if LISTEN:   # inside listen, "hold my hand" turns the screen on and "stop holding my hand" turns it off again
    STOP_RE = re.compile(r"\b(stop|quit|end|done)\b.{0,8}\blisten(ing)?\b")
    START_RE = re.compile(r"^\W*(ok(ay)?\W+)?(hey\W+)?(please\W+)?(start\W+)?listen(ing)?\W*$")
else:
    STOP_RE, START_RE = HAND_STOP_RE, HAND_START_RE
# short spoken commands that switch who answers (only matched on utterances of 12 words or fewer)
TO_CLAUDE_RE = re.compile(r"\b(use|switch( back)? to|go back to|send (it|this|them) (back )?to|answer with)\b.{0,25}\b(claude|claud|clawed|clawd|claude's|clod|clyde|cloud|cloudy|the cloud)\b")
TO_LOCAL_RE = re.compile(r"\b(use|switch( back)? to|go back to|answer with)\b.{0,25}\b(local|locally|qwen|quinn|quin|gwen|gufo|goofo|goofy|gofo)\b")
TO_CHAT_RE = re.compile(r"\b(use|switch( back)? to|send (it|this|them) to|answer in)\b.{0,25}\b(the )?(chat|chad|chap|channel|terminal|session|conversation)\b")
INBOX = os.path.join(STATE, "inbox.jsonl")      # questions for the chat agent (dispatch "chat")
OUTBOX = os.path.join(STATE, "outbox.jsonl")    # answers the chat agent wants spoken
CURSOR = os.path.join(STATE, "inbox.cursor")    # id of the last question handed to the chat agent
PROMPT = """You are "Hold My Hand", a voice helper looking over the user's shoulder at their Linux (KDE Plasma) desktop.
Each question arrives as speech-to-text (expect small transcription errors) with the newest screenshot of the monitor
under their mouse. Your reply is read aloud by a text-to-speech voice, so:
- Answer in one to three short spoken sentences. Plain words only: no markdown, lists, code blocks, URLs or a TL;DR line.
- Point at things by where they are and what they look like ("the blue Save button, bottom right").

How to look, cheapest first (the user pays per image, so stop as soon as you can answer):
1. The attached newest screenshot. Usually enough.
2. Small text or detail: `{zoom} X Y W H` (fractions 0-1 of the newest shot) gives a sharp crop, then Read the path it prints.
3. Something that just changed or scrolled away: `{frames} 2` (two recent shots) or `{frames} N --span SECONDS` for N
   shots spread over the last SECONDS; 3 or more come back as ONE low-resolution contact sheet labelled by age. Read it.
4. Not on this monitor: `{desktop}` captures every monitor now, downscaled. Read it.
Never ask for more than you need. You only look; you never click, type or change anything on the computer.
If the screen does not show enough to answer, say what you would need them to show you."""


# ---------------------------------------------------------------- helpers

def cfg():
    c = dict(DEFAULTS)
    try:
        c.update(json.load(open(CONFIG)))
    except Exception:
        pass
    return c


def log(msg):
    os.makedirs(STATE, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(time.strftime("%H:%M:%S ") + msg + "\n")


def set_status(**kw):
    try:
        s = json.load(open(STATUS))
    except Exception:
        s = {}
    s.update(kw, updated=time.time())
    tmp = STATUS + ".tmp"
    json.dump(s, open(tmp, "w")); os.replace(tmp, STATUS)


def helper_pids(profile=None):
    """Every running `hmh.py run` daemon of this user, found from /proc rather than the pid file (a pid file
    overwritten by a second start once left an old helper running for half an hour, answering the same mic)."""
    profile = profile or PROFILE
    me = os.path.abspath(__file__); found = []
    for d in os.listdir("/proc"):
        if not d.isdigit() or int(d) == os.getpid():
            continue
        try:
            if os.stat(f"/proc/{d}").st_uid != os.getuid():
                continue
            argv = open(f"/proc/{d}/cmdline", "rb").read().split(b"\0")
            if me.encode() not in argv or b"run" not in argv:
                continue
            env = open(f"/proc/{d}/environ", "rb").read().split(b"\0")
            prof = "listen" if b"HMH_PROFILE=listen" in env else "hand"
            if prof == profile:
                found.append(int(d))
        except OSError:
            continue
    return found


def kill_helpers(pids, wait=10):
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    end = time.time() + wait
    while time.time() < end and any(_alive(p) for p in pids):
        time.sleep(0.3)
    for pid in pids:
        if _alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def _alive(pid):
    try:
        os.kill(pid, 0); return True
    except OSError:
        return False


def _pid_alive(pidfile):
    try:
        os.kill(int(open(pidfile).read()), 0); return True
    except Exception:
        return False


def running_pid():
    try:
        pid = int(open(PIDFILE).read())
        os.kill(pid, 0)
        return pid
    except Exception:
        pids = helper_pids()
        return pids[0] if pids else None


def shots():
    return sorted(glob.glob(os.path.join(SHOTS, "*.jpg")))


def shot_time(path):
    return int(os.path.basename(path).split(".")[0]) / 1000.0


def resized(path, px, quality=80):
    from PIL import Image
    im = Image.open(path).convert("RGB")
    im.thumbnail((px, px))
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=quality)
    return buf.getvalue(), im.size


def out_path(name):
    os.makedirs(OUT, exist_ok=True)
    for f in glob.glob(os.path.join(OUT, "*")):          # keep the helper's own output folder small too
        if time.time() - os.path.getmtime(f) > 600:
            os.remove(f)
    return os.path.join(OUT, f"{int(time.time()*1000)}-{name}.jpg")


# ---------------------------------------------------------------- tools the helper's Claude calls

def cmd_frames(args):
    c = cfg()
    n = max(1, min(int(args[0]) if args else 2, c["max_frames"]))
    span = float(args[args.index("--span") + 1]) if "--span" in args else None
    all_ = shots()
    if not all_:
        print("no screenshots yet"); return
    if span:
        newest = shot_time(all_[-1])
        pool = [p for p in all_ if newest - shot_time(p) <= span]
        idx = sorted({round(i * (len(pool) - 1) / max(1, n - 1)) for i in range(n)}) if len(pool) > n else range(len(pool))
        pick = [pool[i] for i in idx]
    else:
        pick = all_[-n:]
    now = time.time()
    if len(pick) <= 2:                      # one or two frames: full readable size
        for p in pick:
            data, _ = resized(p, c["full_px"])
            o = out_path(f"frame-{int(now - shot_time(p))}s-ago"); open(o, "wb").write(data)
            print(o)
        return
    from PIL import Image, ImageDraw            # three or more: one proxy-resolution contact sheet
    tiles = []
    for p in pick:
        im = Image.open(p).convert("RGB"); im.thumbnail((c["proxy_px"], c["proxy_px"]))
        ImageDraw.Draw(im).rectangle([0, 0, 120, 22], fill=(0, 0, 0))
        ImageDraw.Draw(im).text((6, 5), f"-{int(now - shot_time(p))}s", fill=(255, 255, 0))
        tiles.append(im)
    cols = min(3, len(tiles)); rows = (len(tiles) + cols - 1) // cols
    w = max(t.width for t in tiles); h = max(t.height for t in tiles)
    sheet = Image.new("RGB", (cols * w + (cols - 1) * 4, rows * h + (rows - 1) * 4), (40, 40, 40))
    for i, t in enumerate(tiles):
        sheet.paste(t, ((i % cols) * (w + 4), (i // cols) * (h + 4)))
    o = out_path(f"sheet-{len(tiles)}"); sheet.save(o, "JPEG", quality=75)
    print(o); print(f"{len(tiles)} frames, oldest first, labelled with seconds ago")


def cmd_zoom(args):
    from PIL import Image
    x, y, w, h = (float(a) for a in args[:4])
    all_ = shots()
    if not all_:
        print("no screenshots yet"); return
    im = Image.open(all_[-1]).convert("RGB")
    W, H = im.size
    # Models mix coordinate systems (Qwen-VL uses 0-1000, some send pixels), sometimes within one call, so convert
    # each value on its own: <=1 fraction, <=1000 Qwen's 0-1000 scale, larger = pixels of the 1568 px image they saw.
    s = cfg()["full_px"] / max(W, H) if max(W, H) > cfg()["full_px"] else 1.0
    def frac(v, side):
        return v if v <= 1 else v / 1000 if v <= 1000 else v / (side * s)
    x, w, y, h = frac(x, W), frac(w, W), frac(y, H), frac(h, H)
    x, y = min(max(0.0, x), 0.98), min(max(0.0, y), 0.98)
    w, h = max(0.02, w), max(0.02, h)
    box = (int(x * W), int(y * H), int(min(1, x + w) * W), int(min(1, y + h) * H))
    crop = im.crop(box); crop.thumbnail((cfg()["full_px"],) * 2)
    o = out_path("zoom"); crop.save(o, "JPEG", quality=85); print(o)


def snap_monitor(px=None):
    """One fresh screenshot of the monitor under the mouse, resized; returns the saved path (or None)."""
    o = out_path("look")
    raw = o.replace(".jpg", "-raw.png")
    try:
        subprocess.run(["spectacle", "-b", "-n", "-m", "-o", raw], timeout=20, capture_output=True)
        data, _ = resized(raw, px or cfg()["full_px"]); open(o, "wb").write(data); os.remove(raw)
        return o
    except Exception as e:
        log(f"look screenshot failed: {e!r}")
        return None


def cmd_look(args):
    """One screenshot of the monitor under the mouse, on demand (no helper needed). Prints the path."""
    o = snap_monitor()
    print(o or "screenshot failed")


def cmd_desktop(args):
    o = out_path("desktop")
    raw = o.replace(".jpg", "-raw.png")
    subprocess.run(["spectacle", "-b", "-n", "-f", "-o", raw], timeout=20, capture_output=True)
    data, size = resized(raw, cfg()["full_px"]); open(o, "wb").write(data); os.remove(raw)
    print(o); print(f"all monitors side by side, {size[0]}x{size[1]}")


# ---------------------------------------------------------------- voice out (the TL;DR Kokoro voice)

_speaker = None


def speaker():
    global _speaker
    if _speaker is None:
        spec = importlib.util.spec_from_file_location("speak_tldr", os.path.join(TLDR_DIR, "speak-tldr.py"))
        _speaker = importlib.util.module_from_spec(spec); spec.loader.exec_module(_speaker)
        _speaker.load_config()
    return _speaker


def say(text, wait=True):
    text = re.sub(r"(?im)^\W*TL;?DR\W*", "", text).replace("*", "").replace("`", "").strip()
    if not text:
        return
    try:
        p = speaker().speak(text)
        if wait:
            p.wait(timeout=180)
    except Exception as e:
        log(f"say failed: {e!r}")


def _norm_words(text):
    return re.sub(r"[^a-z' ]", " ", text.lower()).replace("okay", "ok").split()


def _ack_phrases():
    """The TL;DR roger list ('Ok', 'On it', ...), so the mic never takes our own acknowledgement as a question."""
    try:
        src = open(os.path.join(TLDR_DIR, "roger-that.py")).read()
        found = re.findall(r'"([^"]{2,40}?)"', src.split("PHRASES", 1)[1].split("]]", 1)[0])
    except Exception:
        found = ["Ok.", "On it.", "Got it.", "Working on it.", "Coming right up."]
    return [" ".join(_norm_words(p)) for p in found]


ACK_PHRASES = None


def is_own_ack(norm):
    """True for one ack phrase, two run together ('got it on it'), or a short fragment of them."""
    global ACK_PHRASES
    if ACK_PHRASES is None:
        ACK_PHRASES = _ack_phrases()
    words = _norm_words(norm)
    if not words or len(words) > 6:
        return False
    heard = " ".join(words)
    if heard in ACK_PHRASES:
        return True
    pairs = (f"{x} {y}" for x in ACK_PHRASES for y in ACK_PHRASES)
    tail = " ".join(words[1:])
    return any(heard == p or (len(words) <= 3 and f" {heard} " in f" {p} ")
               or (2 <= len(words) <= 4 and len(tail.split()) >= 2 and f" {tail} " in f" {p} ") for p in pairs)


def ack_sound():
    """Play one pre-rendered 'Ok / On it' phrase from the TL;DR roger cache (instant, same voice)."""
    dirs = sorted(glob.glob(os.path.join(TLDR_DIR, "roger-cache", "*")), key=os.path.getmtime)
    wavs = glob.glob(os.path.join(dirs[-1], "*.wav")) if dirs else []
    if wavs:
        subprocess.run(["pw-play", random.choice(wavs)], timeout=10, capture_output=True)


# ---------------------------------------------------------------- the helper's Claude session

class Claude:
    def __init__(self, c):
        self.c = c; self.proc = None; self.turns = 0; self.lines = queue.Queue(); self.spent = 0.0

    def _spawn(self):
        self.close()
        me = f"{VENV_PY} {os.path.abspath(__file__)}"
        tools = ["Read", f"Bash({me} frames:*)", f"Bash({me} zoom:*)", f"Bash({me} desktop:*)"]
        system = PROMPT.format(frames=f"{me} frames", zoom=f"{me} zoom", desktop=f"{me} desktop") + (
            f"\nYou are Claude ({self.c['answer_model']}), running in the cloud. Any model name shown on the screen "
            "belongs to some other app, not to you.")
        cmd = ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--model", self.c["answer_model"], "--settings", json.dumps({"disableAllHooks": True}),
               "--system-prompt", system, "--tools", "Read,Bash", "--strict-mcp-config", "--disable-slash-commands",
               "--setting-sources", "", "--add-dir", STATE, "--allowedTools", *tools]
        self.proc = subprocess.Popen(cmd, cwd=STATE, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=open(os.path.join(STATE, "claude.err"), "a"), text=True, bufsize=1,
                                     start_new_session=True)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, args=(self.proc, self.lines), daemon=True).start()
        self.turns = 0; self.spent = 0.0
        log("claude session started")

    @staticmethod
    def _read(proc, q):
        for line in proc.stdout:
            q.put(line)
        q.put(None)

    def ask(self, question, image_jpeg):
        if not self.proc or self.proc.poll() is not None or self.turns >= self.c["turns_per_session"]:
            self._spawn()
        content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                "data": base64.b64encode(image_jpeg).decode()}}] if image_jpeg else []
        content.append({"type": "text", "text": f"(spoken question) {question}"})
        self.proc.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n")
        self.proc.stdin.flush()
        self.turns += 1
        deadline = time.time() + self.c["answer_timeout_seconds"]
        while time.time() < deadline:
            try:
                line = self.lines.get(timeout=1)
            except queue.Empty:
                continue
            if line is None:
                return "Sorry, my helper session crashed. Ask me again."
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if ev.get("type") == "assistant":
                for b in ev.get("message", {}).get("content", []):
                    if b.get("type") == "tool_use":
                        log(f"tool: {json.dumps(b.get('input'))[:200]}")
            if ev.get("type") == "result":
                total = ev.get("total_cost_usd") or 0          # cumulative per session
                log(f"answer cost ${total - self.spent:.4f} (session ${total:.4f}), {ev.get('duration_ms')} ms")
                self.spent = total
                return ev.get("result") or "I didn't get an answer that time."
        self.close()
        return "That took too long, so I gave up. Try asking again."

    def close(self):
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except Exception:
                pass
        self.proc = None


# ---------------------------------------------------------------- local answers: Qwen4 on Gufo (llama-swap)

GUFO_TOOLS = [
    {"type": "function", "function": {"name": "zoom", "description": "Sharp full-resolution crop of the newest screenshot, for small text. x, y, w, h as fractions 0-1 of the image (0-1000 also accepted).",
     "parameters": {"type": "object", "properties": {k: {"type": "number"} for k in "xywh"}, "required": list("xywh")}}},
    {"type": "function", "function": {"name": "frames", "description": "Recent screenshots, for things that changed or scrolled away. n<=2 returns full-size frames; n>=3 returns one low-res contact sheet labelled by age. span: spread them over the last span seconds.",
     "parameters": {"type": "object", "properties": {"n": {"type": "integer"}, "span": {"type": "number"}}, "required": ["n"]}}},
    {"type": "function", "function": {"name": "desktop", "description": "Fresh low-res capture of every monitor, when the answer is not on the current monitor.",
     "parameters": {"type": "object", "properties": {}}}},
]


class Gufo:
    """Same interface as Claude (ask/close), answered by a local vision model through llama-swap."""

    def __init__(self, c):
        self.c = c; self.history = []
        threading.Thread(target=self._warm, daemon=True).start()   # load the model while the user is still talking

    def _post(self, body, timeout):
        import urllib.request
        key = open(os.path.expanduser(self.c["gufo_key_file"])).read().strip()
        req = urllib.request.Request(self.c["gufo_url"], json.dumps(body).encode(),
                                     {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)

    def _warm(self):
        try:
            self._post({"model": self.c["gufo_model"], "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}]}, 400)
            log(f"gufo {self.c['gufo_model']} warm")
        except Exception as e:
            log(f"gufo warmup failed: {e!r}")

    @staticmethod
    def _img(jpeg_bytes):
        return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg_bytes).decode()}}

    def _run_tool(self, name, args):
        import contextlib
        buf = io.StringIO()
        argv = {"zoom": lambda: [str(args.get(k, d)) for k, d in zip("xywh", (0, 0, 1, 1))],
                "frames": lambda: [str(args.get("n", 2))] + (["--span", str(args["span"])] if args.get("span") else []),
                "desktop": lambda: []}[name]()
        with contextlib.redirect_stdout(buf):
            {"zoom": cmd_zoom, "frames": cmd_frames, "desktop": cmd_desktop}[name](argv)
        out = buf.getvalue()
        paths = [l for l in out.splitlines() if l.startswith("/") and l.endswith(".jpg")]
        return out, [open(p, "rb").read() for p in paths]

    def ask(self, question, image_jpeg):
        system = PROMPT.split("How to look")[0] + (
            "Tools, cheapest first (stop as soon as you can answer): zoom (x, y, w, h as FRACTIONS 0-1 of the screenshot) "
            "for small text, frames for recent changes, desktop for other monitors. You only look; you never change anything.\n"
            f"You are {self.c['gufo_model']}, a local model running on this computer through Gufo, not Claude. Any model "
            "name shown on the screen belongs to some other app, not to you. If the user wants Claude instead, tell them "
            "to say \"use Claude\".")
        user = ([self._img(image_jpeg)] if image_jpeg else []) + [{"type": "text", "text": f"(spoken question) {question}"}]
        msgs = [{"role": "system", "content": system}] + self.history[-8:] + [{"role": "user", "content": user}]
        t = time.time()
        try:
            reply = None
            for rnd in range(5):
                last = rnd == 4                       # final round: no tools, so the model has to answer
                body = {"model": self.c["gufo_model"], "max_tokens": 400, "messages": msgs}
                if not last:
                    body["tools"] = GUFO_TOOLS
                else:
                    msgs.append({"role": "user", "content": "Answer now from what you have seen, in one to three spoken sentences."})
                d = self._post(body, self.c["answer_timeout_seconds"])
                m = d["choices"][0]["message"]
                calls = m.get("tool_calls") or []
                if not calls or last:
                    reply = (m.get("content") or "").strip()
                    break
                msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
                imgs = []
                for call in calls:
                    name = call["function"]["name"]
                    try:                                # a bad tool call goes back to the model, it never ends the answer
                        args = json.loads(call["function"].get("arguments") or "{}")
                        log(f"tool: {name} {args}")
                        out, got = self._run_tool(name, args)
                    except Exception as e:
                        log(f"tool {name} failed: {e!r}")
                        out, got = f"tool error: {e}. Remember zoom takes fractions 0-1.", []
                    imgs += got
                    msgs.append({"role": "tool", "tool_call_id": call["id"], "content": out or "done"})
                if imgs:
                    msgs.append({"role": "user", "content": [self._img(b) for b in imgs] + [{"type": "text", "text": "(tool images)"}]})
            reply = reply or "I couldn't work that out from the screen."
        except OSError as e:
            log(f"gufo unreachable: {e!r}")
            return "I can't reach the local model. Check that Gufo is running, or say use Claude."
        except Exception as e:
            log(f"gufo failed: {e!r}")
            return "The local model hit an error on that one. Try asking again, or say use Claude."
        log(f"gufo answer {time.time() - t:.1f}s (local, no usage cost)")
        self.history += [{"role": "user", "content": question}, {"role": "assistant", "content": reply}]
        return reply

    def close(self):
        self.history = []


def answerer(c):
    if c.get("dispatch", "chat") == "chat":
        return None                                  # the chat agent answers; nothing to run here
    return Gufo(c) if c.get("answer_backend") == "gufo" else Claude(c)


def mode_name(c):
    if c.get("dispatch", "chat") == "chat":
        return "chat"
    return "local" if c.get("answer_backend") == "gufo" else "claude"


def save_cfg(**kw):
    try:
        c = json.load(open(CONFIG))
    except Exception:
        c = {}
    c.update(kw)
    tmp = CONFIG + ".tmp"
    json.dump(c, open(tmp, "w"), indent=1); os.replace(tmp, CONFIG)


def set_mode(mode):
    """mode: chat (the agent in your chat answers), claude (hidden Claude), local (hidden Qwen4 on Gufo)."""
    save_cfg(**{"chat": {"dispatch": "chat"}, "claude": {"dispatch": "headless", "answer_backend": "claude"},
                "local": {"dispatch": "headless", "answer_backend": "gufo"}}[mode])


def append_jsonl(path, obj):
    with open(path, "a") as f:
        f.write(json.dumps(obj) + "\n")


def read_jsonl(path):
    try:
        return [json.loads(l) for l in open(path) if l.strip()]
    except FileNotFoundError:
        return []


# ---------------------------------------------------------------- the daemon

class Daemon:
    def __init__(self):
        self.c = cfg()
        self.stop = threading.Event()
        self.mute_until = 0.0          # ignore the mic while we are talking (no echo questions)
        self.mute_peak = 0.0           # loudest frame heard while talking, logged to tune barge_in_rms
        self.eyes = not LISTEN         # screenshots on? listen starts without them; "hold my hand" turns them on
        self.busy = threading.Lock()
        self.utterances = queue.Queue()
        self.cfg_mtime = os.path.getmtime(CONFIG) if os.path.exists(CONFIG) else 0
        self.claude = answerer(self.c)
        self.stt = None
        self.qid = 0

    def speak(self, text):
        self.mute_until = time.time() + 600
        try:
            say(text)
        finally:
            self.mute_until = time.time() + 1.0

    def ack(self):
        self.mute_until = time.time() + 600          # muted until the "Ok / On it" has finished playing
        try:
            ack_sound()
        finally:
            self.mute_until = time.time() + 1.0

    def load_stt(self):
        from stt import STT
        set_status(state="loading speech model", stt_model=self.c["stt_model"])
        self.stt = STT(self.c["stt_model"], self.c)
        log(f"speech model {self.stt.model_id} ready")

    # screenshots ------------------------------------------------
    def screenshot_loop(self):
        while not self.stop.is_set():
            if not self.eyes:
                self.stop.wait(0.5); continue
            os.makedirs(SHOTS, exist_ok=True)
            t = time.time()
            path = os.path.join(SHOTS, f"{int(t*1000)}.jpg")
            tmp = os.path.join(SHOTS, f".part-{int(t*1000)}.jpg")      # hidden from shots() until complete
            try:
                subprocess.run(["spectacle", "-b", "-n", "-m", "-o", tmp], timeout=15, capture_output=True)
                if os.path.exists(tmp):
                    os.replace(tmp, path)
            except Exception as e:
                log(f"screenshot failed: {e!r}")
            for p in shots():                                   # the temp folder clears itself
                if t - shot_time(p) > self.c["retention_seconds"]:
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            self.stop.wait(max(0.5, self.c["interval_seconds"] - (time.time() - t)))

    # mic -> utterances ------------------------------------------
    def audio_loop(self):
        import numpy as np, sounddevice as sd, webrtcvad
        vad = webrtcvad.Vad(self.c["vad_aggressiveness"])
        rate, frame = 16000, 480                                # 30 ms frames
        pre, voiced, cur, silent = [], 0, None, 0
        need_silence = self.c["silence_ms"] // 30
        frames_q = queue.Queue()
        with sd.InputStream(samplerate=rate, channels=1, dtype="int16", blocksize=frame,
                            callback=lambda d, *_: frames_q.put((time.time(), bytes(d)))):
            while not self.stop.is_set():
                try:
                    ts, f = frames_q.get(timeout=0.5)
                except queue.Empty:
                    continue
                speech = vad.is_speech(f, rate)
                if ts < self.mute_until or time.time() < self.mute_until:   # captured while we were talking
                    rms = float(np.sqrt(np.mean(np.frombuffer(f, dtype=np.int16).astype(np.float32) ** 2)))
                    self.mute_peak = max(self.mute_peak, rms)
                    if rms < self.c["barge_in_rms"]:                       # quiet: our own voice / room echo
                        if cur is None:
                            pre = []
                            continue
                        speech = False                                     # mid-sentence: counts as a pause
                elif self.mute_peak:
                    log(f"loudest mic level while talking: {self.mute_peak:.0f} (barge_in_rms {self.c['barge_in_rms']})")
                    self.mute_peak = 0.0
                if cur is None:
                    pre = (pre + [(f, speech)])[-20:]           # keep 600 ms so the first word isn't clipped
                    if sum(s for _, s in pre[-10:]) >= 6:       # ~180 ms of speech in the last 300 ms
                        cur = [x for x, _ in pre]; silent = 0
                else:
                    cur.append(f)
                    silent = 0 if speech else silent + 1
                    if silent >= need_silence or len(cur) > 1000:   # end of sentence, or 30 s cap
                        if len(cur) - silent > 12:
                            self.utterances.put(np.frombuffer(b"".join(cur), dtype=np.int16))
                        cur, pre = None, []

    # questions --------------------------------------------------
    def answer(self, question):
        try:
            set_status(state="thinking", last_question=question)
            self.ack()
            if not self.eyes:
                question = "(Voice only: there is no screenshot this time; answer from the words alone.) " + question
            latest = shots()
            img = None
            for cand in reversed(latest[-3:]):
                try:
                    img = resized(cand, self.c["full_px"])[0]; break
                except Exception as e:
                    log(f"skipped unreadable screenshot {cand}: {e!r}")
            reply = self.claude.ask(question, img)
            log(f"A: {reply}")
            if not self.stop.is_set():
                set_status(state="speaking", last_answer=reply)
                self.speak(reply)
        finally:
            set_status(state="listening")
            self.busy.release()

    def to_chat(self, text):
        """dispatch "chat": hand the question to the agent whose chat started us (it reads it with watch/next)."""
        self.ack()
        self.qid += 1
        latest = shots() if self.eyes else []
        img = None
        norm = re.sub(r"[^a-z' ]", " ", text.lower())
        if not latest and LOOK_RE.search(norm):           # "can you see this?": one fresh look, no continuous capture
            img = snap_monitor(self.c["full_px"])
            log(f"look: one screenshot for this question ({img})")
        if latest:
            img = os.path.join(OUT, f"q{self.qid}.jpg"); os.makedirs(OUT, exist_ok=True)
            for cand in reversed(latest[-3:]):
                try:
                    data = resized(cand, self.c["full_px"])[0]
                    break
                except Exception as e:
                    log(f"skipped unreadable screenshot {cand}: {e!r}")
            else:
                data = None
            if data:
                open(img, "wb").write(data)
            else:
                img = None
        append_jsonl(INBOX, {"id": self.qid, "t": time.time(), "text": text, "screenshot": img})
        set_status(state="waiting for the chat agent", last_question=text)

    def outbox_loop(self):
        """Speak whatever the chat agent sends with `hmh.py answer`."""
        done = len(read_jsonl(OUTBOX))
        while not self.stop.wait(0.3):
            items = read_jsonl(OUTBOX)
            for it in items[done:]:
                log(f"A (chat): {it['text']}")
                set_status(state="speaking", last_answer=it["text"])
                self.speak(it["text"])
                set_status(state="listening")
            done = len(items)

    def watch_other_speech(self):
        """Mute the mic while any Claude voice is playing: the TL;DR Stop hook, its 'Ok / On it' acks,
        the attention cue, or the same from other sessions and subagents. They all play files from
        <tmp>/claude-tldr or ~/.claude/skills through pw-play / paplay / aplay / ffplay, so scan /proc for
        those players instead of trusting one pid file (several can play at once, and attention writes none)."""
        players = {"pw-play", "pw-cat", "paplay", "aplay", "ffplay"}
        marks = ("claude-tldr", "/.claude/skills/")
        while not self.stop.wait(0.15):
            playing = False
            for pid in os.listdir("/proc"):
                if not pid.isdigit():
                    continue
                try:
                    if open(f"/proc/{pid}/comm").read().strip() not in players:
                        continue
                    cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="ignore")
                except OSError:
                    continue
                if any(m in cmd for m in marks):
                    playing = True
                    break
            if playing:
                self.mute_until = max(self.mute_until, time.time() + 1.0)

    def set_eyes(self, on):
        if on == self.eyes:
            return False
        self.eyes = on
        if not on:
            time.sleep(0.6); shutil.rmtree(SHOTS, ignore_errors=True)
        set_status(eyes=on); log("screen " + ("on (hold my hand)" if on else "off (back to listening)"))
        return True

    def watch_control(self):
        """listen only: `hmh.py start` / `stop` typed in a chat turn the screen on or off here instead."""
        while not self.stop.wait(0.5):
            try:
                cmd = open(LISTEN_CONTROL).read().strip(); os.remove(LISTEN_CONTROL)
            except OSError:
                continue
            if cmd == "eyes on" and self.set_eyes(True):
                self.speak("I've got your hand. I can see your screen now.")
            elif cmd == "eyes off" and self.set_eyes(False):
                self.speak("Okay, letting go. I'm still listening.")

    def watch_config(self):
        while not self.stop.wait(2):
            m = os.path.getmtime(CONFIG) if os.path.exists(CONFIG) else 0
            if m != self.cfg_mtime:
                self.cfg_mtime = m
                new = cfg(); old = self.c
                if new["stt_model"] != self.c["stt_model"]:
                    self.c = new
                    try:
                        self.load_stt(); self.speak("Switched speech model.")
                    except Exception as e:
                        log(f"model switch failed: {e!r}")
                if mode_name(new) != mode_name(old):
                    if self.claude:
                        self.claude.close()
                    self.claude = answerer(new)
                    log(f"answer mode -> {mode_name(new)}")
                    self.speak({"chat": "Okay, your questions go to the chat now.",
                                "claude": "Okay, Claude will answer from now on.",
                                "local": "Okay, the local model will answer from now on."}[mode_name(new)])
                self.c = new
                if self.claude:
                    self.claude.c = new
                set_status(state="listening", mode=mode_name(new))
            limit = self.c["listen_max_session_minutes" if LISTEN else "max_session_minutes"]
            if limit and time.time() - self.started > limit * 60:
                log("watchdog: max session length reached")
                self.speak(PHRASE["watchdog"])
                self.stop.set()

    def run(self):
        os.makedirs(STATE, exist_ok=True)
        open(PIDFILE, "w").write(str(os.getpid()))
        signal.signal(signal.SIGTERM, lambda *_: self.stop.set())
        self.started = time.time()
        set_status(state="starting", started=self.started, pid=os.getpid(), mode=mode_name(self.c), eyes=self.eyes)
        for f in (INBOX, OUTBOX, CURSOR):                 # a fresh session starts with empty queues
            try:
                os.remove(f)
            except OSError:
                pass
        self.load_stt()
        for fn in (self.audio_loop, self.watch_config, self.outbox_loop, self.watch_other_speech,
                   self.screenshot_loop) + ((self.watch_control,) if LISTEN else ()):
            threading.Thread(target=fn, daemon=True).start()
        self.speak(PHRASE["hello"])
        set_status(state="listening")
        wake = [w.lower() for w in self.c["wake_words"]]
        while not self.stop.is_set():
            try:
                pcm = self.utterances.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                t = time.time(); text = self.stt.transcribe(pcm)
            except Exception as e:
                log(f"stt failed: {e!r}"); continue
            norm = re.sub(r"[^a-z' ]", " ", text.lower()).strip()
            if not norm:
                continue
            log(f"heard ({time.time()-t:.2f}s): {text}")
            set_status(last_heard=text)
            if is_own_ack(norm):
                log("ignored: our own acknowledgement"); continue
            if STOP_RE.search(norm):
                if self.claude:
                    self.claude.close()
                self.speak(PHRASE["bye"])
                break
            if LISTEN and HAND_STOP_RE.search(norm):           # back to plain listening
                if self.set_eyes(False):
                    self.speak("Okay, letting go. I'm still listening.")
                else:
                    self.speak("I'm not looking at your screen. Say stop listening to switch me off.")
                continue
            if LISTEN and HAND_START_RE.match(norm):          # look at the screen too
                if self.set_eyes(True):
                    self.speak("I've got your hand. I can see your screen now.")
                else:
                    self.speak("I'm here.")
                continue
            if START_RE.match(norm):
                self.speak(PHRASE["here"]); continue
            if len(norm.split()) <= 12:                     # "use Claude" / "use the local model" / "use the chat"
                want = "claude" if TO_CLAUDE_RE.search(norm) else "local" if TO_LOCAL_RE.search(norm) \
                    else "chat" if TO_CHAT_RE.search(norm) else None
                if want:
                    log(f"voice command: mode {want}")
                    if want == mode_name(self.c):
                        self.speak("I'm already doing that.")
                    else:
                        set_mode(want)                      # watch_config switches and announces it
                    continue
            if wake:
                hit = next((w for w in wake if norm.startswith(w)), None)
                if not hit:
                    continue
                text = text[len(hit):].lstrip(" ,.!?")
            if len(norm.split()) < self.c["min_words"]:
                continue
            if self.c.get("dispatch", "chat") == "chat":
                log(f"Q -> chat: {text}")
                self.to_chat(text)
                continue
            if not self.busy.acquire(blocking=False):
                log("busy; ignored"); continue
            log(f"Q: {text}")
            threading.Thread(target=self.answer, args=(text,), daemon=True).start()
        self.shutdown()

    def shutdown(self):
        self.stop.set()
        if self.claude:
            self.claude.close()
        shutil.rmtree(SHOTS, ignore_errors=True); shutil.rmtree(OUT, ignore_errors=True)
        for f in (INBOX, OUTBOX, CURSOR):
            try:
                os.remove(f)
            except OSError:
                pass
        set_status(state="off")
        try:
            os.remove(PIDFILE)
        except OSError:
            pass
        log("stopped; screenshots deleted")


# ---------------------------------------------------------------- control

def cmd_start(_):
    if running_pid():
        print(PHRASE["already"] + " (pid %d)" % running_pid()); return
    if not LISTEN and _pid_alive(OTHER_PIDFILE):       # listen is on: give it eyes instead of replacing it
        open(LISTEN_CONTROL, "w").write("eyes on")
        lst = os.path.expanduser("~/.claude/skills/listen/listen.py")
        print("listen is already running, so it now looks at the screen too (no second helper).\n"
              f"Questions keep arriving on the listen watcher (`{lst} watch`), now with a screenshot path.\n"
              f"Use `{lst} answer|zoom|frames|desktop` for this session. `hmh.py stop` or \"stop holding my hand\" "
              "turns the screen off and it keeps listening; \"stop listening\" ends it.")
        return
    others = helper_pids("hand" if LISTEN else "listen")  # the other profile would hear the same mic: stop it
    if others:
        kill_helpers(others); print("stopped the other voice helper first")
    os.makedirs(STATE, exist_ok=True)
    set_status(state="starting", last_question="", last_answer="", last_heard="")
    subprocess.Popen([VENV_PY, os.path.abspath(__file__), "run"], cwd=HERE, start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=open(LOG, "a"), stderr=subprocess.STDOUT)
    for _ in range(90):
        time.sleep(1)
        s = json.load(open(STATUS)) if os.path.exists(STATUS) else {}
        if s.get("state") == "listening":
            c = cfg(); me = os.path.abspath(__file__)
            shots_note = "no screenshots" if LISTEN else f"screenshots every {c['interval_seconds']}s"
            print(f"on: listening with {s.get('stt_model')}, {shots_note}, mode {mode_name(c)}")
            if mode_name(c) == "chat":
                print("Spoken questions now come to THIS chat. Pick one way to receive them:\n"
                      f"  - background monitor tool available: run `{me} watch` under it (one line per question)\n"
                      f"  - shell only: loop `{me} next --wait 100` (prints one question, or 'no new question yet')\n"
                      f"Answer each in the chat, and speak it with `{me} answer \"<one to three short sentences>\"`.")
            else:
                print(f"Answers come from the hidden {mode_name(c)} session and are spoken; nothing to do in this chat.")
            return
    print("still starting; check: hmh.py status   (log: %s)" % LOG)


def cmd_stop(_):
    pid = running_pid()
    if not pid and not LISTEN and _pid_alive(OTHER_PIDFILE):   # hand-on-listen: back to plain listening
        open(LISTEN_CONTROL, "w").write("eyes off")
        print("screen off; listen keeps listening (say or type \"stop listening\" to end it)"); return
    pids = sorted(set(helper_pids() + ([pid] if pid else [])))
    if not pids:
        print("not running"); shutil.rmtree(SHOTS, ignore_errors=True); return
    if len(pids) > 1:
        print(f"found {len(pids)} helpers running (pids {pids}); stopping all of them")
    kill_helpers(pids)
    shutil.rmtree(SHOTS, ignore_errors=True)
    try:
        os.remove(PIDFILE)
    except OSError:
        pass
    say(PHRASE["bye"], wait=False)
    print("stopped; screenshots deleted")


def _cursor():
    try:
        return int(open(CURSOR).read())
    except Exception:
        return 0


def _fmt(q):
    shot = f" | screenshot: {q['screenshot']}" if q.get("screenshot") else ""
    return f"{TAG} question {q['id']}: {q['text']}{shot}"


def _deliver(max_items=None):
    """Print questions the chat agent hasn't seen yet, and move the cursor past them."""
    cur = _cursor()
    new = [q for q in read_jsonl(INBOX) if q["id"] > cur][:max_items]
    for q in new:
        print(_fmt(q), flush=True)
    if new:
        open(CURSOR, "w").write(str(new[-1]["id"]))
    return len(new)


def cmd_watch(_):
    """For agents with a background-monitor tool: one line per spoken question, until the helper stops."""
    if not running_pid():
        print(f"{TAG} not running"); return
    print(f"{TAG} watching for spoken questions (mode: {mode_name(cfg())})", flush=True)
    while running_pid():
        _deliver()
        time.sleep(0.3)
    print(f"{TAG} stopped: the user let go. Stop watching.", flush=True)


def cmd_next(args):
    """For any agent with only a shell: block until the next question (or --wait seconds), print it, exit."""
    wait = float(args[args.index("--wait") + 1]) if "--wait" in args else 100
    end = time.time() + wait
    while time.time() < end:
        if not running_pid():
            print(f"{TAG} stopped: the user let go. Stop calling next."); return
        if _deliver(1):
            return
        time.sleep(0.3)
    print(f"{TAG} no new question yet (still listening). Call next again.")


def cmd_answer(args):
    """The chat agent's spoken reply. Spoken by the helper (mic muted meanwhile), or directly if it isn't running."""
    text = " ".join(args).strip()
    if not text:
        print("usage: hmh.py answer TEXT"); return
    if running_pid():
        append_jsonl(OUTBOX, {"t": time.time(), "text": text}); print("queued to speak")
    else:
        say(text); print("spoken (helper not running)")


def cmd_mode(args):
    if args and args[0] in ("chat", "claude", "local"):
        set_mode(args[0]); print(f"mode -> {args[0]}" + (" (the running helper switches in ~2 s)" if running_pid() else ""))
    else:
        print(f"mode: {mode_name(cfg())}   (usage: hmh.py mode chat|claude|local)")


def cmd_status(_):
    s = json.load(open(STATUS)) if os.path.exists(STATUS) else {}
    pid = running_pid()
    print(json.dumps({**s, "running": bool(pid), "screenshots": len(shots())}, indent=1))
    if os.path.exists(LOG):
        print("--- log"); print("".join(open(LOG).readlines()[-12:]), end="")


def main():
    args = sys.argv[1:] or ["status"]
    sys.path.insert(0, HERE)
    cmd = args[0]
    if cmd == "run":
        Daemon().run()
    elif cmd == "ui":
        import ui; ui.serve(int(args[1]) if len(args) > 1 else 4120)
    elif cmd == "app":                      # app-menu entry: make sure the switcher is up, then open it
        import urllib.request
        try:
            urllib.request.urlopen("http://127.0.0.1:4120/api/state", timeout=1)
        except Exception:
            subprocess.Popen([VENV_PY, os.path.abspath(__file__), "ui"], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(2)
        subprocess.Popen(["xdg-open", "http://127.0.0.1:4120"])
    elif cmd == "say":
        say(" ".join(args[1:]))
    else:
        {"start": cmd_start, "stop": cmd_stop, "status": cmd_status, "frames": cmd_frames, "zoom": cmd_zoom,
         "desktop": cmd_desktop, "look": cmd_look, "watch": cmd_watch, "next": cmd_next, "answer": cmd_answer,
         "mode": cmd_mode}.get(cmd, lambda _: print(__doc__))(args[1:])


if __name__ == "__main__":
    main()
