"""Everything that differs between Linux, macOS and Windows, in one place.

Linux (KDE/Plasma) is the tested platform. macOS is supported; Windows is best-effort and untested.
Standard library only, except psutil on macOS/Windows (imported only when needed).
"""
import getpass, os, shutil, signal, subprocess, sys, tempfile

MAC = sys.platform == "darwin"
WIN = os.name == "nt"
LINUX = not MAC and not WIN


def venv_python(here):
    """The skill's own venv interpreter."""
    if WIN:
        return os.path.join(here, ".venv", "Scripts", "python.exe")
    return os.path.join(here, ".venv", "bin", "python")


def run_dir():
    """A private per-user folder for state, screenshots and queues (tmpfs on Linux)."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base:
        return base
    d = os.path.join(tempfile.gettempdir(), f"hold-my-hand-{getpass.getuser()}")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


# ------------------------------------------------------------------ processes

def processes():
    """Yield (pid, name, argv, env) for this user's processes. env may be {} where the OS won't say."""
    me = os.getpid()
    if LINUX:
        uid = os.getuid()
        for d in os.listdir("/proc"):
            if not d.isdigit() or int(d) == me:
                continue
            try:
                if os.stat(f"/proc/{d}").st_uid != uid:
                    continue
                name = open(f"/proc/{d}/comm").read().strip()
                argv = [a.decode(errors="ignore") for a in open(f"/proc/{d}/cmdline", "rb").read().split(b"\0") if a]
            except OSError:
                continue
            yield int(d), name, argv, _LazyEnv(f"/proc/{d}/environ")
        return
    import psutil
    user = getpass.getuser()
    for p in psutil.process_iter(["pid", "name", "username"]):
        try:
            if p.info["pid"] == me or not (p.info["username"] or "").endswith(user):
                continue
            yield p.info["pid"], p.info["name"] or "", p.cmdline(), _PsEnv(p)
        except Exception:
            continue


class _LazyEnv:
    """Reads /proc/<pid>/environ only if someone asks."""
    def __init__(self, path): self.path = path; self._d = None
    def get(self, k, default=None):
        if self._d is None:
            try:
                raw = open(self.path, "rb").read().split(b"\0")
                self._d = dict(x.decode(errors="ignore").split("=", 1) for x in raw if b"=" in x)
            except OSError:
                self._d = {}
        return self._d.get(k, default)


class _PsEnv:
    def __init__(self, p): self.p = p; self._d = None
    def get(self, k, default=None):
        if self._d is None:
            try:
                self._d = self.p.environ()
            except Exception:
                self._d = {}
        return self._d.get(k, default)


def alive(pid):
    if WIN:
        import psutil
        return psutil.pid_exists(pid)
    try:
        os.kill(pid, 0); return True
    except OSError:
        return False


def terminate(pid, hard=False):
    try:
        if WIN:
            import psutil
            p = psutil.Process(pid)
            p.kill() if hard else p.terminate()
        else:
            os.kill(pid, signal.SIGKILL if hard else signal.SIGTERM)
    except Exception:
        pass


def terminate_group(proc):
    """Stop a child started with detached() and everything it started."""
    try:
        if WIN:
            import psutil
            p = psutil.Process(proc.pid)
            for c in p.children(recursive=True):
                c.terminate()
            p.terminate()
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except Exception:
        pass


def detached():
    """Popen keyword arguments for a child that outlives this process / gets its own process group."""
    if WIN:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "DETACHED_PROCESS", 0)}
    return {"start_new_session": True}


# ------------------------------------------------------------------ screenshots

def screenshot(path, every_monitor=False):
    """Save a screenshot to path (PNG). Linux: the monitor under the mouse (or all). macOS: the main
    display (or all, side by side). Windows: the primary screen (or all). Returns True on success."""
    try:
        if LINUX:
            subprocess.run(["spectacle", "-b", "-n", "-f" if every_monitor else "-m", "-o", path],
                           timeout=20, capture_output=True)
        elif MAC:
            if not every_monitor:
                fmt = "jpg" if path.lower().endswith((".jpg", ".jpeg")) else "png"
                subprocess.run(["screencapture", "-x", "-m", "-t", fmt, path], timeout=20, capture_output=True)
            else:
                _mac_all_displays(path)
        else:
            from PIL import ImageGrab
            im = ImageGrab.grab(all_screens=every_monitor)
            (im.convert("RGB").save(path, "JPEG", quality=90) if path.lower().endswith((".jpg", ".jpeg")) else im.save(path, "PNG"))
    except Exception:
        return False
    return os.path.exists(path) and os.path.getsize(path) > 0


def _mac_all_displays(path):
    """screencapture writes one file per display when given several names; stitch them side by side."""
    from PIL import Image
    base = path[:-4]
    names = [f"{base}-d{i}.png" for i in range(6)]
    subprocess.run(["screencapture", "-x", "-t", "png", *names], timeout=20, capture_output=True)
    shots = [Image.open(n) for n in names if os.path.exists(n) and os.path.getsize(n) > 0]
    if not shots:
        return
    out = Image.new("RGB", (sum(s.width for s in shots), max(s.height for s in shots)), "black")
    x = 0
    for s in shots:
        out.paste(s, (x, 0)); x += s.width
    out.save(path)
    for n in names:
        try: os.remove(n)
        except OSError: pass


# ------------------------------------------------------------------ audio

# Programs that play a sound file and exit; used to spot Claude voices playing (so the mic ignores them).
PLAYERS = {"afplay"} if MAC else set() if WIN else {"pw-play", "pw-cat", "paplay", "aplay", "ffplay"}


def play(path, wait=True):
    """Play a WAV file."""
    try:
        if WIN:
            import winsound
            winsound.PlaySound(path, winsound.SND_FILENAME | (0 if wait else winsound.SND_ASYNC))
            return
        cmd = ["afplay", path] if MAC else next(
            ([c, *a, path] for c, *a in (["pw-play"], ["paplay"], ["aplay", "-q"]) if shutil.which(c)), None)
        if cmd:
            (subprocess.run(cmd, timeout=30, capture_output=True) if wait else
             subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    except Exception:
        pass


def speak_fallback(text):
    """The OS's own voice, for machines without the tldr (Kokoro) skill. Returns a Popen (or None)."""
    if MAC:
        cmd = ["say", text]
    elif WIN:
        ps = ("Add-Type -AssemblyName System.Speech; "
              "(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak([Console]::In.ReadToEnd())")
        p = subprocess.Popen(["powershell", "-NoProfile", "-Command", ps], stdin=subprocess.PIPE, text=True)
        p.stdin.write(text); p.stdin.close()
        return p
    else:
        cmd = next(([c, text] for c in ("spd-say", "espeak-ng", "espeak") if shutil.which(c)), None)
        if cmd and cmd[0] == "spd-say":
            cmd = ["spd-say", "-w", text]
    return subprocess.Popen(cmd) if cmd else None


def open_url(url):
    if WIN:
        os.startfile(url)
    else:
        subprocess.Popen(["open" if MAC else "xdg-open", url])
