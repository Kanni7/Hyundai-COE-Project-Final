"""The car's speaking voice: Kokoro-82M (Apache-2.0), the same local neural voice the MYRA car app uses.

MYRA renders its fixed lines to clips on the PC (myra-car-apk/android-car/tools/make_voice.py). The cockpit's
replies are built at run time (LLM answers, driver names, fatigue prompts), so here the same model renders each
reply on this computer the first time it is spoken and keeps the clip on disk (`cache_dir`), so the car's fixed
lines play at once, like MYRA's clips. backend/scripts/prerender_voice.py renders all of them ahead of time.

English replies: MYRA's voice (af_heart). Hindi and Hinglish replies (Devanagari, or the cockpit's romanised
Hindi): Kokoro's Hindi voice with Hindi G2P, the Hindi words in Devanagari (hinglish.py); English car words in a
Hindi reply ("AC", "fan speed") stay English.
"""
from __future__ import annotations

import hashlib
import io
import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np
import soundfile as sf

from .hinglish import is_hindi, to_devanagari

VOICE = "af_heart"      # Kokoro's most natural English voice (MYRA's voice)
SPEED = 1.05            # a touch brisk, like a car's assistant
HINDI_VOICE = "hf_alpha"  # Kokoro's Hindi female voice, closest to af_heart
HINDI_SPEED = 1.0
RATE = 24000
# Names the English G2P gets wrong, as Kokoro inline phonemes ("par-VAYSH"), as in make_voice.py.
PRONOUNCE = {"Parvesh": "[Parvesh](/pɑɹvˈAʃ/)"}
CACHE_SIZE = 256


class CarVoice:
    def __init__(self, cache_dir: Path | None = None):
        from kokoro import KPipeline  # imports torch: load in a background thread

        self.pipe = KPipeline(lang_code="a", repo_id="hexgrad/Kokoro-82M")  # American English G2P
        # Same model weights, Hindi G2P (espeak-ng).
        self.hindi = KPipeline(lang_code="h", repo_id="hexgrad/Kokoro-82M", model=self.pipe.model)
        self.name = f"kokoro-82m:{VOICE}+{HINDI_VOICE}"
        self.cache_dir = cache_dir
        if cache_dir:
            cache_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()  # one synthesis at a time on the CPU
        self._cache: OrderedDict[str, bytes] = OrderedDict()

    def say(self, text: str, lang: str | None = None) -> bytes:
        """Reply text -> 24 kHz mono WAV bytes. `lang`: the cockpit's reply language ("hi", "en"), when known."""
        text = " ".join(text.split())
        hindi = is_hindi(text, lang)
        voice = HINDI_VOICE if hindi else VOICE
        key = hashlib.sha1(f"{voice}|{text}".encode("utf-8")).hexdigest()
        file = self.cache_dir / f"{key}.wav" if self.cache_dir else None
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            if file and file.is_file():
                wav = file.read_bytes()
            else:
                wav = self._render(text, hindi)
                if file:
                    file.write_bytes(wav)
            self._cache[key] = wav
            if len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
            return wav

    def _render(self, text: str, hindi: bool) -> bytes:
        if hindi:
            parts = self.hindi(to_devanagari(text), voice=HINDI_VOICE, speed=HINDI_SPEED)
        else:
            for word, phonemes in PRONOUNCE.items():
                text = text.replace(word, phonemes)
            parts = self.pipe(text, voice=VOICE, speed=SPEED)
        chunks = [a for _, _, a in parts if a is not None]
        audio = np.concatenate(chunks) if chunks else np.zeros(RATE // 10, dtype=np.float32)
        buf = io.BytesIO()
        sf.write(buf, audio, RATE, format="WAV", subtype="PCM_16")
        return buf.getvalue()
