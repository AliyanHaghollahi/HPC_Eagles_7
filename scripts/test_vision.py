"""Check a vision model on the DFW sign photos: answer, time, and whether it is correct.

  python scripts/test_vision.py --model moondream
  python scripts/test_vision.py --model qwen2.5vl:3b
  python scripts/test_vision.py --model qwen2.5vl:3b --url http://100.x.y.z:11434   (another machine)
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from semrescue.backend import OllamaBackend  # noqa: E402

DFW = ROOT / "data" / "dfw"


def correct(answer: str, gold) -> bool:
    text = answer.lower()
    return all(any(w in text for w in group) for group in gold)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="moondream")
    ap.add_argument("--url", default="http://127.0.0.1:11434")
    args = ap.parse_args()
    b = OllamaBackend(args.url, args.model, timeout_s=300)
    queries = json.loads((DFW / "scenarios.json").read_text(encoding="utf-8"))["queries"]
    rows = []
    print(f"Model {args.model} at {args.url} (first answer includes loading the model)\n")
    for q in queries:
        if not q.get("image"):
            continue
        img = base64.b64encode((DFW / "images" / q["image"]).read_bytes()).decode("ascii")
        for p in q["parts"]:
            if not p["op"].startswith("scene_"):
                continue
            t = time.time()
            ans = await b.generate(p["op"], p["text"], "", image_b64=img)
            dt = time.time() - t
            ok = correct(ans, q["gold"][p["id"]])
            rows.append((ok, dt))
            print(f"{q['id']} [{'OK ' if ok else 'BAD'}] {dt:5.1f}s  Q: {p['text']}\n     A: {ans}\n")
    times = sorted(dt for _, dt in rows[1:]) or [rows[0][1]]
    print(f"Correct: {sum(ok for ok, _ in rows)}/{len(rows)}   median time (after the first): {times[len(times)//2]:.1f}s")


if __name__ == "__main__":
    asyncio.run(main())
