"""Swappable local speech-to-text for Hold My Hand.

Every model here runs on this machine. The active one is `stt_model` in config.json, which the
switcher page (hmh.py ui) edits; the daemon reloads it when the file changes.
"""
import io, json, os, time, urllib.request, uuid, wave

import numpy as np

HF_HUB = os.path.expanduser(os.environ.get("HF_HUB_CACHE", "~/.cache/huggingface/hub"))

# id -> (onnx-asr model name, quantization, HF repo folder used to tell whether it is downloaded, note)
CATALOG = {
    "parakeet-tdt-0.6b-v2": ("nemo-parakeet-tdt-0.6b-v2", "int8", "istupakov--parakeet-tdt-0.6b-v2-onnx",
                             "NVIDIA Parakeet TDT v2. English only, the community favourite: top accuracy, very fast on CPU. Default."),
    "parakeet-tdt-0.6b-v3": ("nemo-parakeet-tdt-0.6b-v3", "int8", "istupakov--parakeet-tdt-0.6b-v3-onnx",
                             "Parakeet TDT v3. 25 European languages; English is about as good as v2."),
    "parakeet-rnnt-0.6b": ("nemo-parakeet-rnnt-0.6b", "int8", "istupakov--parakeet-rnnt-0.6b-onnx",
                           "Older English Parakeet (RNN-T). Mostly for comparison."),
    "parakeet-ctc-0.6b": ("nemo-parakeet-ctc-0.6b", "int8", "istupakov--parakeet-ctc-0.6b-onnx",
                          "Older English Parakeet (CTC). Fastest, a little less accurate."),
    "canary-1b-v2": ("nemo-canary-1b-v2", "int8", "istupakov--canary-1b-v2-onnx",
                     "NVIDIA Canary 1B v2. Bigger and slower; strong punctuation."),
    "whisper-base": ("whisper-base", None, "istupakov--whisper-base-onnx",
                     "OpenAI Whisper base. Small and quick, noticeably less accurate."),
    "whisper-large-v3-turbo": ("onnx-community/whisper-large-v3-turbo", None, "onnx-community--whisper-large-v3-turbo",
                               "Whisper large-v3-turbo, the model most Whisper-Flow-style apps default to. Accurate, slower on CPU."),
    "http": (None, None, None,
             "Any OpenAI-compatible /v1/audio/transcriptions server (gufo serve asr, speaches, whisper.cpp server). Set stt_http_url."),
}
DEFAULT = "parakeet-tdt-0.6b-v2"


def downloaded(model_id):
    folder = CATALOG.get(model_id, (None,) * 3)[2]
    return bool(folder) and os.path.isdir(os.path.join(HF_HUB, "models--" + folder))


def wav_bytes(pcm16, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(pcm16.tobytes())
    return buf.getvalue()


class STT:
    def __init__(self, model_id, cfg=None):
        cfg = cfg or {}
        self.model_id = model_id if model_id in CATALOG else DEFAULT
        self.cfg = cfg
        self.model = None
        if self.model_id != "http":
            import onnx_asr
            name, quant, _, _ = CATALOG[self.model_id]
            kw = {"quantization": quant} if quant else {}
            t = time.time()
            self.model = onnx_asr.load_model(name, **kw)
            self.load_seconds = time.time() - t

    def transcribe(self, pcm16, rate=16000):
        """pcm16: int16 numpy mono array. Returns text."""
        if self.model_id == "http":
            return self._http(pcm16, rate)
        audio = pcm16.astype(np.float32) / 32768.0
        out = self.model.recognize(audio, sample_rate=rate, language="en") if "canary" in self.model_id \
            else self.model.recognize(audio, sample_rate=rate)
        return (out if isinstance(out, str) else getattr(out, "text", str(out))).strip()

    def _http(self, pcm16, rate):
        url = self.cfg.get("stt_http_url") or "http://127.0.0.1:8080/v1/audio/transcriptions"
        boundary = uuid.uuid4().hex
        parts = []
        for k, v in (("model", self.cfg.get("stt_http_model", "whisper-1")), ("language", "en"), ("response_format", "json")):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
                     f'Content-Type: audio/wav\r\n\r\n'.encode() + wav_bytes(pcm16, rate) + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        if self.cfg.get("stt_http_key"):
            headers["Authorization"] = "Bearer " + self.cfg["stt_http_key"]
        req = urllib.request.Request(url, data=b"".join(parts), headers=headers)
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read()).get("text", "").strip()
