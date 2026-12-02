# SemanticRescue · HPC_Eagles_7

**Fault-tolerant semantic routing for smart glasses across edge, fog and cloud.**
Cloud Computing final project · Group 07 · HPC Eagles · HPCC Lab, University of North Texas

A blind traveler asks the smart glasses: *"Which way to my gate?"* Answering needs two devices: the **edge** (a Raspberry Pi 5 the user carries) knows the gate from the boarding pass, and the **fog** (a laptop nearby) reads the airport sign in the camera photo with a vision model. If either fails, the user gets half an answer or silence.

**SemanticRescue keeps the glasses answering.** Edge and fog do the normal work. The **cloud is only the backup**: it steps in when the edge or the fog fails and stays idle otherwise. The cloud keeps an **encrypted** copy of the user's personal facts, so it can hand a fact back but never read it. A crashed tier restarts by itself (Docker restart policy).

![Prototype: four real devices on one Tailscale network](docs/figures/prototype.png)

## Who answers each part of a question

| Situation | Personal fact (gate, flight) | Photo / sign reading | Edge-only fact (emergency contact) |
|---|---|---|---|
| Everything works | Edge | Fog | Edge |
| Edge fails | Cloud (encrypted copy, decrypted on the glasses) | Fog | "Not available right now" |
| Fog fails | Edge | Cloud (same vision model) | Edge |
| Edge and fog fail | Cloud | Cloud | "Not available right now" |

How a failure is handled: the glasses send a heartbeat to every tier each second; two missed heartbeats mark a tier DOWN. The broken part goes to the cloud, and a request already waiting on the dead tier is dropped instead of waited out. The glasses decrypt, fuse all parts and say which part (if any) is missing. A circuit breaker and hedging cover slow and flapping tiers. Details: [docs/DESIGN.md](docs/DESIGN.md).

## The real prototype

| Role | Device | Tailscale IP | Runs |
|---|---|---|---|
| Glasses (coordinator + demo) | Razer Blade Stealth laptop, Windows 10 | 100.81.70.7 | `scripts/demo_web.py`, Python 3.12, holds the key |
| Edge | Raspberry Pi 5, 8 GB, Raspberry Pi OS 64-bit | 100.123.137.79 :8001 | Docker container `sr-edge`, 19 personal facts, template answers |
| Fog | Dell Inspiron 14 5441, 16 GB, Windows 11 | 100.119.213.115 :8002 | Python tier + Ollama `qwen2.5vl:3b` |
| Cloud (backup) | Chameleon KVM@TACC, m1.xlarge (8 vCPU, 16 GB), Ubuntu 22.04 | 100.79.72.53 :8003 | Docker container `sr-cloud` + Ollama `qwen2.5vl:3b` |

All devices join one private Tailscale network, so the addresses stay the same on any Wi-Fi or phone hotspot. Full setup steps for every device: [docs/PROTOTYPE.md](docs/PROTOTYPE.md).

## Quick start (one machine, simulation)

```
pip install -r requirements.txt
python -m pytest -q                      # 20 tests (Python 3.9 to 3.12, Windows and Linux)
python scripts/demo_web.py               # live demo in the browser, all tiers on this machine
```

## Run on the real devices

```
# Pi (edge) and cloud VM: one container each, restarts by itself after a crash
CONFIG=config/prototype.yaml docker compose -f docker/compose.yaml up -d --build edge     # on the Pi
CONFIG=config/prototype.yaml docker compose -f docker/compose.yaml up -d --build cloud    # on the VM
docker logs -f sr-edge                   # live log: one line per request

# Dell (fog)
python -m semrescue.tier_service --role fog --config config/prototype.yaml --host 0.0.0.0

# Razer (glasses): demo page with Crash / Disconnect buttons per tier
py -3.12 scripts/demo_web.py --mode real --config config/prototype.yaml
```

Each tier prints one line per request, so you can watch which device does the work:
```
15:49:59  EDGE   personal_lookup  'trip.gate'  -> answered: "Your departure gate is E27."  [60 ms]
15:50:01  CLOUD  [BACKUP] personal_lookup  'trip.flight'  -> sent the ENCRYPTED value (the cloud cannot read it; the glasses decrypt it)
```

## Experiments

```
python scripts/run_dfw.py --mode sim  --experiment scenarios --reps 3     # 10 DFW questions x 4 failure cases x baseline/SemanticRescue
python scripts/run_dfw.py --mode real --config config/prototype.yaml --experiment recovery   # crash the Pi edge, time the recovery
python scripts/test_vision.py --model qwen2.5vl:3b                         # score a vision model on the DFW sign photos
```
The questions use 10 photos the team took at DFW Terminal E (`data/dfw/`).

## Results

**Real devices (Dec 2 2026; single runs except the edge crash, 3 runs):**

| Measurement | Result |
|---|---|
| Cloud requests while edge and fog are healthy | 0 |
| Failure detection by heartbeats | 2–3 s |
| Personal fact answered by the cloud backup (edge down) | 40 ms |
| Photo question with the fog down (cloud reads it) | 44.7 s (dead fog attempt dropped after 268 ms) |
| Photo question, fog healthy (Dell, CPU only) | 80.3 s |
| Edge crash on the Pi until it answers again | 1.8–1.9 s over 3 runs (Docker restart policy); the cloud answered in between, 100% complete |
| Cloud container crash until healthy again | 6 s |
| Personal facts copied to the cloud | 18 of 19 (emergency contact stays on the Pi) |

**Simulation (same code on one machine, hand-written sign text instead of the model; 10 questions x 3 rounds per case):**

| Case | Complete answers, without SemanticRescue | Complete answers, with SemanticRescue | Cloud share of the work |
|---|---|---|---|
| Normal | 100% | 100% | 0% |
| Edge down | 40% | 90% | 33% |
| Fog down | 10% | 100% | 60% |
| Edge and fog down | 0% | 90% | 93% |

The missing 10% is the emergency contact, which never leaves the Pi and is reported as not available (by design).

## Repository layout

```
semrescue/            tier service, coordinator (router, health, failover, fusion), sync, encryption, model backends
scripts/              demo_web.py (demo), run_dfw.py (experiments), test_vision.py, older experiment scripts
docker/               Dockerfile and compose.yaml (restart: unless-stopped, healthcheck)
config/               default.yaml (simulation), prototype.yaml (our devices), prototype.example.yaml
data/                 personal facts, floor map, DFW photos and questions
docs/                 DESIGN.md, PROTOTYPE.md, figures/
tests/                unit and end-to-end tests
```
`secrets/user.key` (the encryption key) is created on the Pi and copied only to the glasses laptop. It is git-ignored and must never be copied to the fog or the cloud.

## Limitations

No GPU on our devices, so a photo answer takes 40–80 s. The real-device numbers are single runs. The Dell fog runs without Docker, so it does not restart itself. A laptop stands in for the glasses.

## Team

- Aliyeh Haghollahi
- Tapajit Chandra Paul

Trello board: https://trello.com/b/PzmFPhiB/hpceagles7-%F0%9F%9A%80
