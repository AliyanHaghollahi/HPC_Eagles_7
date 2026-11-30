# SemanticRescue v2: from simulation to a real prototype

## 1. What changed (professor's feedback)

| Situation | Who answers |
|---|---|
| Edge and fog both work | Edge (personal) and fog (map, camera). **Cloud not used.** |
| Edge fails | Cloud takes the edge's parts. Fog continues as normal. |
| Fog fails | Cloud takes the fog's parts. (The edge is no longer a backup for the fog.) |
| Both fail | Cloud answers everything it can. Edge-only facts are reported as unavailable (partial answer). |

Privacy when the cloud steps in:
- Personal facts are stored in the cloud **encrypted**. The key exists only on the edge (Pi) and the glasses (laptop). The cloud returns ciphertext, and the glasses decrypt it.
- Facts marked `"backup": false` (example: the emergency contact) never leave the Pi.
- A camera photo goes to the cloud only while the fog is down. Photos are 1024 px, have no EXIF/GPS metadata, and are not stored on the cloud.
- The cloud tier is our own Chameleon VM running an open model, so no data goes to a third-party AI company.

## 2. Course concept: containers with a restart policy (self-healing)

Course slides: Docker containers vs VMs, and container orchestration. Each tier runs as a Docker container with `restart: unless-stopped` and a `HEALTHCHECK` (`docker/Dockerfile`, `docker/compose.yaml`).

- **Why it fits:** SemanticRescue *hides* a failure by moving work to the cloud. The container restart policy *repairs* the failure by bringing the tier back, so the cloud is needed only for a short time.
- **What we measure:** time to recovery (MTTR). We crash the edge on purpose with `POST /admin/crash`, then record when the cloud starts answering, when Docker has restarted the edge, and when the edge answers again. We run it with and without the restart policy.
- Chameleon is itself an OpenStack cloud (also in the slides), and the cloud VM runs the same container image.
- Not chosen, and why: Kubernetes is too heavy for three devices; live VM migration doesn't apply to a Raspberry Pi. Serverless (FaaS) would be a reasonable alternative for the cloud backup (pay only when it is used), but cold starts would add seconds to exactly the moment the user needs help.

## 3. Hardware, models, tools (recommendation)

| Role | Device | Runs | Model | Why |
|---|---|---|---|---|
| Glasses / coordinator | Your laptop | `scripts/run_dfw.py` (router, failover, fusion, fault proxies) | none | Stands in for the glasses; the photos come from the DFW set |
| Edge | Raspberry Pi 5, 8 GB | edge container | none (template sentence) | Personal answers are a lookup, and a template is instant and private. An LLM on a Pi adds 1–5 s and no accuracy |
| Fog | Lab PC or second laptop | fog tier + Ollama | `qwen2.5vl:3b` (good at reading signs). Backups: `gemma3:4b`, `moondream` (faster, weaker at text) | Local network, no cost, no internet needed |
| Cloud (backup) | Chameleon **KVM@TACC** VM (Austin, TX), standard CPU flavor, ≥ 8 vCPU / 16 GB, Ubuntu 22.04 | cloud container + Ollama | same `qwen2.5vl:3b` | Free for our project, close to UNT, a non-GPU lease can last up to 6 months. Optional: a GPU flavor (7-day lease max) for a fast-cloud comparison run |

| Choice | Picked | Alternatives considered |
|---|---|---|
| Protocol | HTTP + JSON (FastAPI), image as base64 JPEG | gRPC (faster, more setup), MQTT (good for streams, not request/answer) |
| Network between devices | **Tailscale** (free; encrypted; no ports opened; works across UNT Wi-Fi and Chameleon) | Opening port 8003 in a Chameleon security group (exposes the VM), SSH tunnels (break when the laptop sleeps) |
| Model runtime | **Ollama** (one command to install, has vision models, same API on every machine) | llama.cpp (more manual), vLLM (needs a GPU) |
| Cloud model | Open model on our own VM | Hosted API (e.g. any OpenAI-compatible service): faster to set up, but costs money and the photo leaves our control. Supported by `type: openai_compat` if needed |

## 4. Setup steps

The same `config/prototype.yaml` goes on every device: copy `config/prototype.example.yaml` and fill in the Tailscale IPs (`tailscale ip -4`).

**All devices:** install Tailscale and log in with the same account. Clone the repo.

**Cloud (Chameleon):**
1. KVM@TACC → Reservations → Leases → create a lease with a standard flavor (no GPU) for the weeks you need.
2. Launch an instance from the lease: Ubuntu 22.04 image, your key pair, a security group allowing **SSH only**. Associate a floating IP and run `ssh cc@<floating-ip>`.
3. On the VM: install Tailscale, Docker (`curl -fsSL https://get.docker.com | sh`) and Ollama (`curl -fsSL https://ollama.com/install.sh | sh`), then run `ollama pull qwen2.5vl:3b`.
4. `CONFIG=config/prototype.yaml docker compose -f docker/compose.yaml up -d --build cloud`
5. **Never copy `secrets/` to this machine.**

**Edge (Pi 5, 64-bit Raspberry Pi OS):** install Docker the same way, then run
`CONFIG=config/prototype.yaml docker compose -f docker/compose.yaml up -d --build edge`.
On first start the Pi creates `secrets/user.key`. Copy that file to the laptop only (`scp`).

**Fog (lab PC/laptop):** install Ollama, run `ollama pull qwen2.5vl:3b`, then start the fog tier:
- Linux: `CONFIG=config/prototype.yaml docker compose -f docker/compose.yaml up -d --build fog`
- Windows: `python -m semrescue.tier_service --role fog --config config/prototype.yaml --host 0.0.0.0`

**Check:** `docker ps` on each Linux machine shows `(healthy)`. From the laptop, `curl http://<pi-ip>:8001/health` should answer.

## 5. Experiments (run on the laptop)

```
python scripts/run_dfw.py --mode real --config config/prototype.yaml --experiment scenarios --reps 3
python scripts/run_dfw.py --mode real --config config/prototype.yaml --experiment recovery
```

To get the no-restart-policy comparison on real hardware, change `restart:` to `"no"` in the compose file for the edge.

**Queries:** 10 DFW queries (`data/dfw/scenarios.json`) built from the team's photos at DFW Terminal E. They cover navigation ("Which way to my gate?" = gate from the Pi + sign direction from the fog), environment ("Where are the toilets?", "What is in front of me?"), personal facts ("What is my flight?"), and one query with an edge-only fact (D09) to show graceful degradation.

**Scenarios:** S0 normal, S1 edge down, S2 fog down, S3 both down. Every scenario uses the same 10 queries and photos, and each runs as baseline (no cloud recovery) and as SemanticRescue. "Down" means the link from the glasses is cut by the fault proxy. In the recovery experiment, the edge process is crashed instead.

| Metric | How it is measured | File / column |
|---|---|---|
| End-to-end latency | ask → final answer, p50/p95 | `latency_ms`, `p50_ms`, `p95_ms` |
| Failure detection time | fault injected → health monitor marks the tier DOWN | `detection_s`, `edge_marked_down` |
| Cloud recovery latency | fault injected → first answer served by the cloud | `first_answer_from_cloud` |
| Time to repair (course concept) | crash → edge answers again | `first_answer_from_edge_again` |
| Completion | complete / partial / failed answers | `complete_pct`, `partial_pct`, `failed_pct` |
| Correctness | personal parts: exact value. Scene parts: keyword groups (e.g. "E22" and "left") | `parts_correct_pct` |
| Network overhead | bytes the glasses sent to the cloud per query | `bytes_to_cloud_per_query` |
| Cloud utilization | share of sub-query parts answered by the cloud | `cloud_parts_pct` |

## 5b. Live demo (for the class)

Set everything up at home first and check it works. At the university, turn on the hotspot and power the Pi, fog and cloud; Tailscale reconnects by itself. Then run this on the glasses laptop:

```
python scripts/demo_web.py --mode real --config config/prototype.yaml
```
(Without the devices, `python scripts/demo_web.py` runs the same page in simulation, which is a useful backup.)

A 3-minute demo:
1. **Normal.** Ask "Which way to my gate?" The gate comes from the Pi and the sign reading from the fog. The cloud is not used.
2. **Disconnect Edge** and ask again. The gate now comes from the cloud's encrypted copy, and the fog still reads the sign. The left panel (no backup) waits for the timeout and gives a partial answer.
3. **Also disconnect Fog** and ask "Where is security, and who is my emergency contact?" The cloud reads the sign, and the emergency contact is reported as unavailable because it never leaves the Pi (privacy).
4. **Reset**, then **Crash Edge**. The log shows the cloud covering, then "restarted automatically": Docker's restart policy (the course concept).

Tip: on real devices, untick "Also ask without SemanticRescue" for faster answers, because the fog then reads each photo only once.

## 6. Results so far: SIMULATION ONLY

These numbers come from one machine. The tiers are local processes, the link delays are emulated, and the "vision" answers are hand-written descriptions of each photo (mock), not a real model. They show that the logic works. **They are not prototype measurements.** Command: `python scripts/run_dfw.py --mode sim --experiment scenarios --reps 3` (30 queries per row).

| Scenario | Mode | Complete | Partial | Parts correct | Cloud parts | p50 latency |
|---|---|---|---|---|---|---|
| S0 normal | baseline | 100% | 0% | 100% | 0% | 138 ms |
| S0 normal | SemanticRescue | 100% | 0% | 100% | **0%** | 138 ms |
| S1 edge down | baseline | 40% | 50% | 60% | 0% | 2006 ms (timeouts) |
| S1 edge down | SemanticRescue | 90% | 10% | 93% | 33% | 139 ms |
| S2 fog down | baseline | 10% | 50% | 40% | 0% | 2006 ms |
| S2 fog down | SemanticRescue | 100% | 0% | 100% | 60% | 288 ms |
| S3 both down | baseline | 0% | 0% | 0% | 0% | 2006 ms |
| S3 both down | SemanticRescue | 90% | 10% | 93% | 93% | 289 ms |

- The remaining 10% "partial" in S1/S3 is D09: the emergency contact is edge-only, so it is reported as unavailable (this is intended).
- Failure detection: about 1.2 s (heartbeat every 0.5 s, DOWN after 2 misses).
- Bytes to the cloud: about 90 bytes per personal lookup (S1); about 160 KB per query when the photo must go to the cloud (S2, S3).
- Crash recovery (sim, with the restart policy emulated): the first cloud answer came 0.13–0.53 s after the crash, and the edge answered again after 0.86 s. Without the restart policy the edge stayed down, and the cloud answered for the whole 25 s window (100% of answers complete). On a Pi, a Docker restart will take longer. **This needs the real measurement.**

## 7. What has been tested and what has not

| Item | Status |
|---|---|
| v2 routing, encryption, edge-only facts, cloud-not-used rule | Tested: 19 automated tests + DFW simulation |
| Ollama / OpenAI-compatible requests carry the photo and API key correctly | Tested against **fake** servers only (no model was available here) |
| Real vision model reading the DFW signs | **Not tested yet**: first job on the fog PC |
| Docker image build and restart on crash | Compose file validated. **The image build has not been run** (this sandbox can't download base images). Run it on the Pi first |
| Chameleon VM, Tailscale, Pi 5 | **Not tested here**: you must run the steps in section 4 |

Suggested order: (1) on the fog PC, run Ollama on 2–3 DFW photos by hand to see whether the model reads the signs. (2) Start all three tiers and run `--experiment scenarios --reps 1`. (3) Do the full runs.
