"""Car LLM benchmark: the on-device brain (local_ai/car_llm.py) on English commands, as Sarvam's translate mode
delivers them (data/command_llm/test_en.jsonl: test sentences never seen in training, translated to English).

  python -m bhashadrive.evaluation.eval_car_llm [--model models/llm/X.gguf] [--limit N]

Reports exact match and command-type match (same scoring as eval_command_llm), latency per request
(the goal is under 2 s end to end) and writes reports/car_llm_eval_<model>.json.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import random
import statistics
from pathlib import Path

from ..config import CarLLMConfig, _abs
from ..local_ai.car_llm import CarLLM
from ..nlu.cockpit_commands import canonical
from .eval_command_llm import ROOT, score


def _norm(cmds: list[dict]) -> list[dict]:
    """Place names compare without case or a leading "the": "the office" and "Office" are the same trip."""
    def n(v):
        return v.lower().removeprefix("the ").strip() if isinstance(v, str) else v
    return [{k: (n(v) if k in ("destination", "contact", "trigger") else v) for k, v in c.items()} for c in cmds]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", type=Path)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--port", type=int, default=8092)
    args = ap.parse_args(argv)
    rows = [json.loads(l) for l in (ROOT / "data" / "command_llm" / "test_en.jsonl").read_text(encoding="utf-8").splitlines()]
    if args.limit:
        rows = random.Random(0).sample(rows, min(args.limit, len(rows)))
    cfg = CarLLMConfig(port=args.port)
    if args.model:
        cfg = dataclasses.replace(cfg, model_path=_abs(str(args.model)))
    llm = CarLLM(cfg)
    answers, lat = [], []
    try:
        for r in rows:
            cmds, _, s = llm.interpret(r["text"])
            answers.append(_norm(cmds))
            r["intents"] = _norm(r["intents"])
            lat.append(s)
        qs = ["who invented the car?", "what is the capital of Australia?", "tell me a joke"]
        replies = [(q, *llm.interpret(q)) for q in qs]
    finally:
        llm.close()
    report = {
        "model": llm.name, "n": len(rows),
        "latency_s": {"median": round(statistics.median(lat), 3), "p95": round(sorted(lat)[int(len(lat) * 0.95)], 3),
                      "max": round(max(lat), 3)},
        "llm": score(rows, answers),
        "replies": [{"q": q, "commands": c, "reply": a, "s": round(s, 3)} for q, c, a, s in replies],
        "errors": [{"text": r["text"], "gold": r["intents"], "got": a} for r, a in zip(rows, answers)
                   if a != [canonical(c) for c in r["intents"]]][:80],
    }
    out = ROOT / "reports" / f"car_llm_eval_{llm.name}.json"
    out.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("model", "n", "latency_s", "llm", "replies")}, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
