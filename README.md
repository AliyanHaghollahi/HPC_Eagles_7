# HPC_Eagles_7

SemanticRescue is a fault-tolerant query router for a smart-glasses system. The
coordinator splits each query into parts and routes them to the edge, fog, or
cloud. If a tier fails or slows down, the coordinator can retry the affected part
on a backup and return a partial answer when some parts are unavailable.

| Query part | Primary tier | Backup tiers in policy order |
| --- | --- | --- |
| Personal information or device position | Edge | Cloud |
| Map lookup or directions | Fog | Edge, then cloud |
| Scene reading or description | Fog | Cloud |

## Run locally

From the repository root, create a Python 3.13 virtual environment and install
the dependencies.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

On Windows PowerShell, use `py -m venv .venv` and `.\.venv\Scripts\Activate.ps1`
for the first two commands.

```sh
python scripts/demo.py
python -m pytest -q
```

The demo starts three local tier services and their fault proxies using
[the default configuration](config/default.yaml), which uses localhost ports
8001–8003 and 9001–9003. It uses sample data and a deterministic mock backend
and prints the baseline and SemanticRescue answers, latencies, and selected
tiers side by side. For example, when the edge crashes,
“Where is my gate?” retrieves the gate number from the cloud and looks up its
location on the fog. Use `python scripts/demo.py --router keyword` to try the
keyword router with the same demo queries.

## Experiments

E1 compares recovery, completeness, correctness, and latency across failure
scenarios. E2 measures how the sync interval affects stale answers and sync traffic
after an edge crash.

```sh
python scripts/run_experiments.py --only e1 --reps 1
python scripts/plot_results.py
```

Run `python scripts/run_experiments.py` without flags to run both experiments
with their default settings. The scripts write CSV summaries, JSONL traces, and
plots to `results/`, overwriting files with the same names. The checked-in results
use emulated link and compute delays.
[E1 summary](results/e1_summary.csv) · [E2 summary](results/e2_summary.csv)

For failure detection, routing, and sync details, see the
[system design](docs/DESIGN.md). To configure a multi-device testbed with Ollama,
start from the [example testbed configuration](config/testbed.example.yaml).

## Team Members

- Aliyeh Haghollahi — Developer
- Tapajit Chandra Paul — Developer

## Trello Board

[HPC Eagles 7 Trello board](https://trello.com/b/PzmFPhiB/hpceagles7-%F0%9F%9A%80)
