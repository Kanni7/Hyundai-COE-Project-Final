"""Renders every fixed Hindi/Hinglish line the cockpit speaks into the car voice's clip cache (data/voice/).

The lines are read from the frontend source (string literals that local_ai/hinglish.py calls Hindi and that have no
${...} live value). Lines with live values (temperatures, places) are rendered the first time they are spoken.
Also prints Hindi-looking words that hinglish.HINDI does not map yet, so a new reply template is not missed.

    cd backend && .venv/Scripts/python scripts/prerender_voice.py
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bhashadrive.local_ai.hinglish import HINDI, WORD, is_hindi  # noqa: E402

SRC = ROOT.parent / "frontend" / "src"
FILES = ["state/car.ts", "App.tsx", "lib/shortcuts.ts", "lib/ambient.ts", "lib/useFatigueGuard.ts", "lib/intents.ts",
         "acoustic/collision.ts"]
LIT = re.compile(r"'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"|`((?:[^`\\]|\\.)*)`")


def spoken_text(t: str) -> str:
    """Same as spokenText() in frontend/src/lib/speech.ts, so the clips match what the cockpit sends."""
    t = re.sub(r"°C", " degrees", t, flags=re.I)
    t = re.sub(r"₹\s?([\d,.]+)", r"\1 rupees", t)
    t = re.sub(r"km/h", " kilometers per hour", t, flags=re.I)
    t = re.sub(r"psi", "P S I", t, flags=re.I)
    t = t.replace("ACC", "Accessory mode")
    return " ".join(t.split())


def hindi_lines() -> list[str]:
    out = []
    for f in FILES:
        for m in LIT.finditer((SRC / f).read_text(encoding="utf-8")):
            t = next(g for g in m.groups() if g is not None)
            if any(c in t for c in ("$", "\\", "=", "\n")) or len(WORD.findall(t)) < 2 or not is_hindi(t, "hi"):
                continue
            out.append(spoken_text(t[0].upper() + t[1:]))
    return sorted(set(out))


def main() -> int:
    import misaki

    lines = hindi_lines()
    english = set()
    for name in ("us_gold.json", "us_silver.json"):
        english |= {k.lower() for k in json.loads((Path(misaki.__file__).parent / "data" / name).read_text(encoding="utf-8"))}
    missing = sorted({w.lower() for t in lines for w in WORD.findall(t)} - set(HINDI) - english)
    print(f"{len(lines)} Hindi lines; words not mapped (spoken as English): {' '.join(missing) or 'none'}")

    from bhashadrive.local_ai.car_voice import CarVoice

    voice = CarVoice(ROOT / "data" / "voice")
    t0 = time.perf_counter()
    for i, line in enumerate(lines, 1):
        voice.say(line, "hi")
        print(f"{i}/{len(lines)} {line}")
    print(f"done in {time.perf_counter() - t0:.0f} s -> {voice.cache_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
