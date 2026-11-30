"""The car's on-device brain: one instruct LLM on the car computer's GPU (llama.cpp `llama-server`, CUDA).

Same architecture as the MYRA car app: speech is recognised in the cloud (Sarvam, translate mode: any Indian
language -> English) and everything after that runs on the car. Every English transcript goes to this one model,
which answers with the cockpit's commands and, for questions that are not car commands, a short spoken answer.

The answer is constrained by llama.cpp's JSON-schema grammar (the command schema in nlu/cockpit_commands.py),
then checked again with `valid`, so an unknown command or an out-of-range value never reaches the car.
The long system prompt never changes, so llama-server keeps it in its KV cache and each request only
evaluates the driver's sentence.
"""
from __future__ import annotations

import atexit
import json
import subprocess
import threading
import time
from pathlib import Path

import httpx

from ..config import CarLLMConfig
from ..nlu.cockpit_commands import COMMANDS, MAX_COMMANDS, canonical, json_schema, valid


def _field(name: str, s: dict, req: bool) -> str:
    if "enum" in s:
        t = "|".join(json.dumps(v) for v in s["enum"])
    elif s.get("type") in ("integer", "number"):
        t = f"{s['minimum']}..{s['maximum']}"
    else:
        t = s.get("type", "string")
    return f"{name}{'' if req else '?'}={t}"


CATALOG = "\n".join(f"- {n}: {', '.join(_field(*f) for f in fs) or '(no fields)'}" for n, fs in COMMANDS.items())

RULES = """Conventions (always follow them):
- Temperature: "set AC to 22" -> climate.setTemp value 22. "warmer"/"warm up the car"/"heater on" -> climate.adjustTemp delta 2; "cooler" -> delta -2 ("a little"/"slightly": 1/-1). Add feeling only when the driver says how they feel: "I'm hot"/"sweating" -> delta -2 feeling "hot"; "I'm cold"/"freezing" -> delta 2 feeling "cold".
- AC on/off -> climate.power. "Outside air"/"fresh air" -> climate.recirc on false; "recirculate" -> on true.
- Fan/blower: faster/slower -> climate.fan delta 1/-1 ("full"/"a lot"/"max": delta 3/-3). A number -> value.
- Volume: louder/quieter -> media.volume delta 4/-4 ("a little": 2/-2; "very low"/"a lot": 8/-8). A number -> value. Mute -> mute true.
- Music: play/start/resume music -> media.play radio false. Set genre only if the driver names one (lofi, romantic, party, devotional, retro). radio true only for FM/radio, with freq if a frequency is said. Next song/"I don't like this song" -> media.skip dir 1; previous -> dir -1. Pause/stop music -> media.pause.
- Ambient light brighter/dimmer -> ambient.brightness delta 0.2/-0.2. Interior/cabin light on/off -> lights.cabin.
- Seat cooling: "seat is hot"/"sweaty back" -> seat.vent target "driver" delta 1. Seat ventilation off -> level 0.
- Windows: open -> 100, close -> 0, half -> 50. target "driver" unless passenger or both/all is said.
- Wipers: on -> "slow"; raining hard -> "fast"; rain stopped -> "off". Set rain only when the driver says it is raining.
- Engine off -> ignition mode "acc"; start the car -> mode "on".
- Questions about the car or trip are commands, never a reply: fuel left -> query topic "fuel"; time -> "time"; AC temperature -> "temp"; speed -> "speed"; tyre pressure -> "tyres"; what song -> "music"; how long/when will we reach -> "eta"; how far -> "distance"; toll -> "toll"; fuel or petrol cost -> "fuel_cost". Add destination only when a place is named.
- Take me to / navigate to / show the way to X -> nav.start destination X (just the place name, capitalised, without "the").
- Only "hi"/"hello" alone -> greet. Only "thanks" -> thanks. "What can you do" -> help. Never add greet or thanks to other commands.
- Several requests in one sentence -> one command per request, in the order spoken (at most 4). Nothing extra.
- A request the driver negates or cancels ("don't ...", "never mind") -> no command for it.
- Nothing the car can do (general knowledge, chit-chat, autopilot) -> no commands, and "reply" answers it.

"reply": empty "" whenever there are commands (the car speaks its own confirmation). Otherwise answer the
driver in at most two short sentences, plain spoken English. The driver is driving. For live facts you do not
have (news, weather, prices, scores) say you cannot check that. Never claim you changed a car setting.
Car facts come only from the car state given with the request."""

_EXAMPLES = [
    ("Turn off the AC", [{"type": "climate.power", "on": False}]),
    ("play some music", [{"type": "media.play", "radio": False}]),
    ("make it cooler and play some romantic songs", [{"type": "climate.adjustTemp", "delta": -2}, {"type": "media.play", "genre": "romantic", "radio": False}]),
    ("I'm feeling really hot", [{"type": "climate.adjustTemp", "delta": -2, "feeling": "hot"}]),
    ("increase the volume a little and take me to the Juhu beach", [{"type": "media.volume", "delta": 2}, {"type": "nav.start", "destination": "Juhu Beach"}]),
    ("how much petrol is left", [{"type": "query", "topic": "fuel"}]),
    ("how much toll to Pune", [{"type": "query", "topic": "toll", "destination": "Pune"}]),
    ("when will we get there", [{"type": "query", "topic": "eta"}]),
    ("I don't like this song", [{"type": "media.skip", "dir": 1}]),
    ("play FM 98.3", [{"type": "media.play", "radio": True, "freq": 98.3}]),
    ("close the windows and turn on the wipers", [{"type": "window", "target": "both", "open": 0}, {"type": "wipers", "mode": "slow"}]),
    ("hello", [{"type": "greet"}]),
    ("please don't open the sunroof", []),
]
EXAMPLES = "\n".join(f'"{t}" -> {json.dumps({"commands": c, "reply": ""}, separators=(",", ":"))}' for t, c in _EXAMPLES) + \
    '\n"who invented the car?" -> {"commands":[],"reply":"Karl Benz built the first practical petrol car in 1885."}'

SYSTEM = f"""You are MYRA, the voice assistant inside a Hyundai Verna, running on the car's own computer.
You receive what the driver said, usually already translated to English (Hinglish when speech was
recognised on the car itself), plus the car's current state.
Answer with JSON: {{"commands": [...], "reply": "..."}}.

Commands (field?=optional; value ranges and allowed values after =):
{CATALOG}

{RULES}

Examples:
{EXAMPLES}"""

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {"commands": json_schema(), "reply": {"type": "string", "maxLength": 300}},
    "required": ["commands", "reply"],
    "additionalProperties": False,
}


class CarLLMUnavailableError(RuntimeError):
    pass


class CarLLM:
    """Starts llama-server on first construction and talks to it over localhost HTTP."""

    def __init__(self, config: CarLLMConfig | None = None, client: httpx.Client | None = None):
        self.config = c = config or CarLLMConfig()
        if not c.model_path.is_file():
            raise CarLLMUnavailableError(f"Car LLM not found: {c.model_path}. See backend/README (car LLM).")
        self.name = c.model_path.stem
        self.url = f"http://127.0.0.1:{c.port}"
        self.client = client or httpx.Client(timeout=c.timeout_s)
        self._lock = threading.Lock()  # one slot: one sentence at a time keeps the cached prefix hot
        self._proc = None if self._alive() else self._start()

    def _alive(self) -> bool:
        try:
            return self.client.get(f"{self.url}/health", timeout=1.0).status_code == 200
        except httpx.HTTPError:
            return False

    def _start(self) -> subprocess.Popen:
        c = self.config
        if not c.server_path.is_file():
            raise CarLLMUnavailableError(f"llama-server not found: {c.server_path}")
        cmd = [str(c.server_path), "-m", str(c.model_path), "--port", str(c.port), "--host", "127.0.0.1",
               "-ngl", str(c.gpu_layers), "-c", str(c.ctx), "-np", "1", "-fa", "on", "--jinja", "--no-webui"]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        atexit.register(proc.terminate)
        deadline = time.monotonic() + c.start_timeout_s
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise CarLLMUnavailableError(f"llama-server exited with code {proc.returncode}")
            if self._alive():
                self.interpret("hello")  # warm-up: puts the system prompt in the KV cache
                return proc
            time.sleep(0.25)
        proc.terminate()
        raise CarLLMUnavailableError("llama-server did not start in time")

    def interpret(self, text: str, state: dict | None = None) -> tuple[list[dict], str, float]:
        """(commands, reply, seconds). No commands and an empty reply means the model's answer was unreadable."""
        user = " ".join(text.split())[:300]
        if state:
            user += f"\n\nCar state: {json.dumps(state, separators=(',', ':'))[:600]}"
        body = {
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
            "temperature": 0.0, "max_tokens": self.config.max_tokens, "cache_prompt": True,
            "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": ANSWER_SCHEMA}},
            "chat_template_kwargs": {"enable_thinking": False},
        }
        t0 = time.perf_counter()
        with self._lock:
            r = self.client.post(f"{self.url}/v1/chat/completions", json=body)
        r.raise_for_status()
        try:
            out = json.loads(r.json()["choices"][0]["message"]["content"])
        except (json.JSONDecodeError, KeyError, TypeError):  # cut off at max_tokens
            out = {}
        cmds = out.get("commands") if isinstance(out, dict) else None
        cmds = [canonical(c) for c in cmds if valid(c)][:MAX_COMMANDS] if isinstance(cmds, list) else []
        reply = out.get("reply", "") if isinstance(out, dict) and isinstance(out.get("reply"), str) else ""
        return cmds, ("" if cmds else reply.strip()), time.perf_counter() - t0

    def close(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
