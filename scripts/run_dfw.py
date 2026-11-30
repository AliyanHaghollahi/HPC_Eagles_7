"""DFW airport experiments for SemanticRescue v2 (cloud is the only backup tier).

Two experiments, each in simulation (all tiers on this machine, mock vision) or on the
real prototype (Pi 5 edge, laptop/lab PC fog, cloud VM; real camera photos and models):

  scenarios  S0 normal, S1 edge down, S2 fog down, S3 edge and fog down,
             baseline (no cloud recovery) vs SemanticRescue, same 10 DFW queries.
  recovery   crash the edge once and follow it: failure detection, first answer from
             the cloud, edge back (container restart policy), first answer from the edge again.

  python scripts/run_dfw.py --mode sim  --experiment scenarios
  python scripts/run_dfw.py --mode sim  --experiment recovery
  python scripts/run_dfw.py --mode real --config config/prototype.yaml --experiment scenarios
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import csv
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from semrescue.cluster import LocalCluster, RemoteCluster  # noqa: E402
from semrescue.config import load_config  # noqa: E402
from semrescue.coordinator.coordinator import Coordinator  # noqa: E402
from semrescue.coordinator.router import GoldRouter  # noqa: E402

DFW = ROOT / "data" / "dfw"


def load_dfw():
    d = json.loads((DFW / "scenarios.json").read_text(encoding="utf-8"))
    for q in d["queries"]:
        q["image_b64"] = None
        if q.get("image"):
            q["image_b64"] = base64.b64encode((DFW / "images" / q["image"]).read_bytes()).decode("ascii")
    return d


def score_part(part: dict, gold) -> bool:
    if part["status"] != "ok":
        return False
    if isinstance(gold, str):  # personal fact: exact value
        return (part.get("value") or "").strip() == gold
    text = (part.get("answer") or "").lower()  # scene answer: every keyword group must match
    return all(any(w in text for w in group) for group in gold)


async def ask(co: Coordinator, q: dict, sim: bool) -> dict:
    return await co.ask(q["query"], scene=q.get("sim_scene") if sim else None,
                        parts=[dict(p) for p in q["parts"]], image_b64=q["image_b64"])


def row_for(r: dict, q: dict, scenario: str, mode: str, rep: int, t_fault: float | None) -> dict:
    parts = r["parts"]
    correct = sum(score_part(p, q["gold"][p["id"]]) for p in parts)
    cloud_parts = sum(p["tier"] == "cloud" for p in parts)
    sent_cloud = sum(a.get("bytes_sent", 0) for p in parts for a in p["attempts"] if a["tier"] == "cloud")
    sent_all = sum(a.get("bytes_sent", 0) for p in parts for a in p["attempts"])
    return {"scenario": scenario, "mode": mode, "rep": rep, "qid": q["id"], "type": q["type"],
            "t_since_fault_s": None if t_fault is None else round(time.time() - t_fault, 3),
            "status": r["status"], "latency_ms": round(r["latency_s"] * 1000, 1),
            "parts": len(parts), "answered": sum(p["status"] == "ok" for p in parts), "correct": correct,
            "cloud_parts": cloud_parts, "bytes_sent": sent_all, "bytes_to_cloud": sent_cloud,
            "tiers": "|".join(p["tier"] or "-" for p in parts), "answer": r["text"]}


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    lat = sorted(r["latency_ms"] for r in rows)
    parts = sum(r["parts"] for r in rows)
    pct = lambda a, b: round(100 * a / b, 1) if b else None
    return {"queries": n,
            "complete_pct": pct(sum(r["status"] == "complete" for r in rows), n),
            "partial_pct": pct(sum(r["status"] == "partial" for r in rows), n),
            "failed_pct": pct(sum(r["status"] == "failed" for r in rows), n),
            "parts_correct_pct": pct(sum(r["correct"] for r in rows), parts),
            "cloud_parts_pct": pct(sum(r["cloud_parts"] for r in rows), parts),
            "p50_ms": lat[n // 2], "p95_ms": lat[min(n - 1, int(0.95 * n))],
            "bytes_to_cloud_per_query": round(sum(r["bytes_to_cloud"] for r in rows) / n)}


def detection_s(co: Coordinator, tiers: list[str], t_fault: float) -> float | None:
    """Time from the injected fault until the health monitor marked the tier(s) DOWN."""
    ts = []
    for t in tiers:
        downs = [ts_ for ts_, st in co.health.tiers[t].events if st == "DOWN" and ts_ >= t_fault]
        if not downs:
            return None
        ts.append(min(downs) - t_fault)
    return round(max(ts), 3)


# ------------------------------------------------------------------ experiment 1: scenarios
async def run_scenarios(cfg, cluster, d, sim: bool, reps: int, out: Path):
    rows, summary = [], []
    for sc in d["scenarios"]:
        for mode in ("baseline", "semantic_rescue"):
            async with Coordinator(cfg, GoldRouter(), fault_tolerant=mode == "semantic_rescue") as co:
                for q in d["queries"][:3]:  # warm-up (also loads models on real devices)
                    await ask(co, q, sim)
                t_fault = time.time()
                for t in sc["down"]:
                    await cluster.partition(t)
                srows = []
                for rep in range(reps):
                    for q in d["queries"]:
                        r = await ask(co, q, sim)
                        srows.append(row_for(r, q, sc["name"], mode, rep, t_fault if sc["down"] else None))
                det = detection_s(co, sc["down"], t_fault) if (sc["down"] and mode == "semantic_rescue") else None
                for t in sc["down"]:
                    await cluster.heal(t)
            await asyncio.sleep(cfg["coordinator"]["health_interval_s"] * 3)  # let everything settle
            s = {"scenario": sc["name"], "mode": mode, **summarize(srows), "detection_s": det}
            summary.append(s)
            rows += srows
            print(f"{sc['name']:18s} {mode:16s} complete={s['complete_pct']:5.1f}% partial={s['partial_pct']:5.1f}% "
                  f"correct={s['parts_correct_pct']:5.1f}% cloud={s['cloud_parts_pct']:5.1f}% "
                  f"p50={s['p50_ms']:7.0f} ms detect={det}", flush=True)
    write_csv(out / "scenarios_raw.csv", rows)
    write_csv(out / "scenarios_summary.csv", summary)


# ------------------------------------------------------------------ experiment 2: crash recovery
async def run_recovery(cfg, cluster, d, sim: bool, out: Path, window_s: float = 25.0):
    q = next(x for x in d["queries"] if x["id"] == "D08")  # personal question: needs the edge
    events, rows = {}, []
    async with Coordinator(cfg, GoldRouter(), fault_tolerant=True) as co:
        for _ in range(3):
            await ask(co, q, sim)
        t0 = time.time()
        await cluster.crash("edge")
        events["crash_injected"] = 0.0
        while time.time() - t0 < window_s:
            r = await ask(co, q, sim)
            t = round(time.time() - t0, 3)
            tier = r["parts"][0]["tier"]
            rows.append({"t_s": t, "status": r["status"], "tier": tier or "-", "latency_ms": round(r["latency_s"] * 1000, 1)})
            if tier == "cloud":
                events.setdefault("first_answer_from_cloud", t)
            if tier == "edge" and "first_answer_from_cloud" in events:
                events.setdefault("first_answer_from_edge_again", t)
            await asyncio.sleep(0.25)
        for ts_, st in co.health.tiers["edge"].events:
            if ts_ >= t0:
                events.setdefault("edge_marked_down" if st == "DOWN" else "edge_marked_up", round(ts_ - t0, 3))
    events["answers_complete_pct"] = round(100 * sum(r["status"] == "complete" for r in rows) / len(rows), 1)
    print(json.dumps(events, indent=2))
    write_csv(out / "recovery_timeline.csv", rows)
    (out / "recovery_events.json").write_text(json.dumps(events, indent=2))


def write_csv(path: Path, rows: list[dict]):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["sim", "real"], default="sim")
    ap.add_argument("--experiment", choices=["scenarios", "recovery"], default="scenarios")
    ap.add_argument("--config", default=None)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--no-restart-policy", action="store_true",
                    help="sim recovery: do not restart a crashed tier (shows the difference the policy makes)")
    args = ap.parse_args()
    cfg = load_config(args.config)
    d = load_dfw()
    sim = args.mode == "sim"
    tag = f"{args.mode}_{args.experiment}" + ("_norestart" if args.no_restart_policy else "")
    out = ROOT / "results" / "dfw" / tag
    out.mkdir(parents=True, exist_ok=True)
    if sim:
        cluster = LocalCluster(cfg, auto_restart=args.experiment == "recovery" and not args.no_restart_policy)
    else:
        cluster = RemoteCluster(cfg)
    async with cluster:
        try:
            if args.experiment == "scenarios":
                await run_scenarios(cfg, cluster, d, sim, args.reps, out)
            else:
                await run_recovery(cfg, cluster, d, sim, out)
        finally:
            cluster.cleanup()
    print("results in", out)


if __name__ == "__main__":
    asyncio.run(main())
