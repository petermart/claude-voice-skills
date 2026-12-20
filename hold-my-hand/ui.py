"""Speech-model switcher for Hold My Hand: http://127.0.0.1:4120 (localhost only).

Pick the active model, download others, and A/B them on the same 5-second recording of your voice.
"""
import http.server, json, os, threading, time

import numpy as np

import hmh
from stt import CATALOG, DEFAULT, STT, downloaded

_loaded, _lock, _jobs = {}, threading.Lock(), {}
_last_clip = {"pcm": None}


def get_model(mid):
    with _lock:
        if mid not in _loaded:
            _jobs[mid] = "loading"
            try:
                _loaded[mid] = STT(mid, hmh.cfg())
            except Exception as e:
                _jobs[mid] = f"failed: {e!r}"[:200]
                raise
            _jobs.pop(mid, None)
        return _loaded[mid]


def state():
    c = hmh.cfg()
    s = json.load(open(hmh.STATUS)) if os.path.exists(hmh.STATUS) else {}
    return {"active": c["stt_model"], "backend": hmh.mode_name(c), "http_url": c.get("stt_http_url", ""), "http_model": c.get("stt_http_model", ""),
            "running": bool(hmh.running_pid()), "daemon": s.get("state", "off"), "last_heard": s.get("last_heard", ""),
            "has_clip": _last_clip["pcm"] is not None,
            "models": [{"id": k, "note": v[3], "downloaded": k == "http" or downloaded(k), "busy": _jobs.get(k, "")}
                       for k, v in CATALOG.items()]}


def save_cfg(**kw):
    try:
        c = json.load(open(hmh.CONFIG))
    except Exception:
        c = {}
    c.update(kw)
    json.dump(c, open(hmh.CONFIG, "w"), indent=1)


def record(seconds):
    import sounddevice as sd
    pcm = sd.rec(int(seconds * 16000), samplerate=16000, channels=1, dtype="int16")
    sd.wait()
    _last_clip["pcm"] = pcm[:, 0].copy()


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def do_GET(self):
        if self.path == "/":
            return self.send(200, open(os.path.join(hmh.HERE, "ui.html"), "rb").read(), "text/html; charset=utf-8")
        if self.path == "/api/state":
            return self.send(200, state())
        self.send(404, {"error": "not found"})

    def do_POST(self):
        if self.headers.get("Origin") not in (None, f"http://127.0.0.1:{self.server.server_port}",
                                              f"http://localhost:{self.server.server_port}"):
            return self.send(403, {"error": "origin"})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        try:
            if self.path == "/api/select":
                mid = body["model"] if body.get("model") in CATALOG else DEFAULT
                kw = {"stt_model": mid}
                if mid == "http":
                    kw.update(stt_http_url=body.get("http_url", ""), stt_http_model=body.get("http_model", ""))
                save_cfg(**kw)
                return self.send(200, state())
            if self.path == "/api/backend":
                hmh.set_mode(body.get("backend") if body.get("backend") in ("chat", "claude", "local") else "chat")
                return self.send(200, state())
            if self.path == "/api/download":
                mid = body["model"]
                threading.Thread(target=lambda: get_model(mid), daemon=True).start()
                return self.send(200, state())
            if self.path == "/api/record":
                record(float(body.get("seconds", 5)))
                return self.send(200, {"ok": True})
            if self.path == "/api/test":
                if _last_clip["pcm"] is None:
                    return self.send(400, {"error": "record a clip first"})
                t = time.time(); m = get_model(body["model"]); load = time.time() - t
                t = time.time(); text = m.transcribe(_last_clip["pcm"]); took = time.time() - t
                return self.send(200, {"model": body["model"], "text": text, "seconds": round(took, 2),
                                       "load_seconds": round(load, 1)})
        except Exception as e:
            return self.send(500, {"error": repr(e)})
        self.send(404, {"error": "not found"})


def serve(port=4120):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
    print(f"Hold My Hand speech models: http://127.0.0.1:{port}")
    srv.serve_forever()
