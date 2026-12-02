"""SemanticRescue live demo in the browser (DFW airport questions with real photos).

Run it on the glasses laptop:

  python scripts/demo_web.py                                         # simulation, all on this laptop
  python scripts/demo_web.py --mode real --config config/prototype.yaml   # real Pi / fog / cloud

The page shows a DFW photo and question, sends it to SemanticRescue (and, if ticked, to the
original pipeline without cloud backup), and lets you Crash or Disconnect the edge or the fog:
  Disconnect = the link from the glasses is cut (fault proxy); the tier keeps running.
  Crash      = the tier process dies; Docker's restart policy brings it back by itself
               (in simulation the restart is emulated, after about 3 s).
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import json
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from semrescue.cluster import LocalCluster, RemoteCluster  # noqa: E402
from semrescue.config import TIERS, load_config  # noqa: E402
from semrescue.coordinator.coordinator import Coordinator  # noqa: E402
from semrescue.coordinator.router import GoldRouter  # noqa: E402

PAGE = Path(__file__).with_name("demo_web.html")
DFW = ROOT / "data" / "dfw"
FAULTS = ("normal", "crash", "disconnect")
OUTCOME_TEXT = {"ok": "answered", "not_found": "not found", "timeout": "no reply",
                "error": "no connection", "refused": "refused", "cancelled_slow": "too slow, stopped", "abandoned_down": "DOWN, stopped waiting",
                "skipped_edge_only": "edge-only, not backed up"}


class Fault(BaseModel):
    tier: str
    fault: str


class Ask(BaseModel):
    qid: str
    compare: bool = True


def build_app(cfg: dict, sim: bool, open_url: str | None = None) -> FastAPI:
    data = json.loads((DFW / "scenarios.json").read_text(encoding="utf-8"))
    queries = data["queries"]
    by_id = {q["id"]: q for q in queries}
    for q in queries:
        q["image_b64"] = (base64.b64encode((DFW / "images" / q["image"]).read_bytes()).decode("ascii")
                          if q.get("image") else None)
    state = {"fault": {t: "normal" for t in TIERS}, "events": [], "busy": False}
    lock = asyncio.Lock()
    holder: dict = {}

    def log(msg: str) -> None:
        state["events"].append({"t": time.strftime("%H:%M:%S"), "msg": msg})
        del state["events"][:-40]

    async def watch_health():
        last = {}
        while True:
            for t, h in holder["rescue"].status().items():
                if t in last and last[t] != h["status"]:
                    if h["status"] == "UP" and state["fault"][t] == "crash":
                        state["fault"][t] = "normal"
                        log(f"{t.capitalize()} was restarted automatically (container restart policy) and is back.")
                    else:
                        log(f"Health monitor: {t} is {'back up' if h['status'] == 'UP' else 'DOWN (missed heartbeats)'}")
                last[t] = h["status"]
            await asyncio.sleep(0.25)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        print("Connecting to edge, fog and cloud ..." if not sim else "Starting edge, fog and cloud ...", flush=True)
        cluster = LocalCluster(cfg, auto_restart=True, restart_delay_s=3.0) if sim else RemoteCluster(cfg)
        await cluster.start()
        base = Coordinator(cfg, GoldRouter(), fault_tolerant=False)
        rescue = Coordinator(cfg, GoldRouter(), fault_tolerant=True)
        await base.start()
        await rescue.start()
        holder.update(cluster=cluster, base=base, rescue=rescue)
        watcher = asyncio.create_task(watch_health())
        log("Edge, fog and cloud are running." + (" (simulation)" if sim else " (real devices)"))
        print("Demo ready.", flush=True)
        if open_url:
            webbrowser.open(open_url)
        yield
        watcher.cancel()
        for t in TIERS:  # leave every link working
            with contextlib.suppress(Exception):
                await cluster.heal(t)
        await base.stop()
        await rescue.stop()
        await cluster.stop()
        cluster.cleanup()

    app = FastAPI(title="SemanticRescue demo", lifespan=lifespan)

    @app.get("/", response_class=HTMLResponse)
    async def page():
        return PAGE.read_text(encoding="utf-8")

    @app.get("/api/questions")
    async def questions():
        return {"mode": "simulation" if sim else "real devices",
                "questions": [{"id": q["id"], "query": q["query"], "type": q["type"], "photo": bool(q.get("image"))}
                              for q in queries]}

    @app.get("/api/photo/{qid}")
    async def photo(qid: str):
        q = by_id.get(qid)
        if not q or not q.get("image"):
            raise HTTPException(404, "no photo")
        return FileResponse(DFW / "images" / q["image"], media_type="image/jpeg")

    @app.get("/api/status")
    async def status():
        snap = holder["rescue"].status() if "rescue" in holder else {}
        return {"tiers": {t: {**snap.get(t, {}), "fault": state["fault"][t]} for t in TIERS},
                "events": state["events"][-12:], "busy": state["busy"]}

    async def apply(tier: str, fault: str) -> None:
        cl, cur = holder["cluster"], state["fault"][tier]
        if cur == fault:
            return
        if cur == "disconnect":
            await cl.heal(tier)
        elif cur == "crash":  # restarted by the restart policy; just wait for it
            await cl.wait_healthy(tier)
        if fault == "normal":  # wait until the glasses trust the tier again (heartbeat UP, breaker closed)
            for _ in range(80):
                h = holder["rescue"].status()[tier]
                if h["status"] == "UP" and h["breaker"] == "CLOSED":
                    break
                await asyncio.sleep(0.1)
        if fault == "crash":
            await cl.crash(tier)
        elif fault == "disconnect":
            await cl.partition(tier)
        state["fault"][tier] = fault
        log({"normal": f"{tier.capitalize()} is back to normal.",
             "crash": f"{tier.capitalize()} crashed. The restart policy will start it again.",
             "disconnect": f"{tier.capitalize()} disconnected (still running, link from the glasses cut)."}[fault])

    @app.post("/api/fault")
    async def fault(f: Fault):
        if f.tier not in TIERS or f.fault not in FAULTS:
            raise HTTPException(422, "unknown tier or fault")
        async with lock:
            state["busy"] = True
            try:
                await apply(f.tier, f.fault)
            finally:
                state["busy"] = False
        return await status()

    @app.post("/api/reset")
    async def reset():
        async with lock:
            state["busy"] = True
            try:
                for t in TIERS:
                    await apply(t, "normal")
            finally:
                state["busy"] = False
        return await status()

    def simplify(r: dict) -> dict:
        return {"status": r["status"], "text": r["text"], "ms": round(r["latency_s"] * 1000),
                "parts": [{"text": p["text"], "op": p["op"], "tier": p["tier"], "status": p["status"],
                           "backup": bool(p.get("fallback")), "hedged": bool(p.get("hedged")),
                           "attempts": [{"tier": a["tier"], "outcome": a["outcome"],
                                         "label": OUTCOME_TEXT.get(a["outcome"], a["outcome"]),
                                         "ms": None if a["latency_s"] is None else round(a["latency_s"] * 1000)}
                                        for a in p.get("attempts", [])]}
                          for p in r["parts"]]}

    @app.post("/api/ask")
    async def ask(a: Ask):
        q = by_id.get(a.qid)
        if not q:
            raise HTTPException(404, "unknown question")
        scene = q.get("sim_scene") if sim else None

        def run(co):
            return co.ask(q["query"], scene, parts=[dict(p) for p in q["parts"]], image_b64=q["image_b64"])
        if a.compare:
            base, rescue = await asyncio.gather(run(holder["base"]), run(holder["rescue"]))
        else:
            base, rescue = None, await run(holder["rescue"])
        log(f"Asked: “{q['query']}”: SemanticRescue {rescue['status']}"
            + (f", without it {base['status']}." if base else "."))
        return {"query": q["query"], "baseline": simplify(base) if base else None, "rescue": simplify(rescue)}

    return app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["sim", "real"], default="sim")
    ap.add_argument("--config", default=None)
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    cfg = load_config(args.config)
    url = f"http://127.0.0.1:{args.port}"
    app = build_app(cfg, args.mode == "sim", None if args.no_browser else url)
    print(f"Open {url} in your browser (Ctrl+C to stop).", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
