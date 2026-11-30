# HPC_Eagles_7

## Project Idea 
SemanticRescue is a fault-tolerant semantic routing system that detects Edge or Fog failures and reroutes affected queries to the Cloud to maintain service through graceful degradation.

## Team Members
- Aliyeh Haghollahi — Developer
- Tapajit Chandra Paul — Developer
## Trello Board
Trello Board: https://trello.com/b/PzmFPhiB/hpceagles7-%F0%9F%9A%80

## Version 2 (cloud = backup only) and the real prototype
Edge (Raspberry Pi 5) and fog (lab PC/laptop) are the primary tiers. The cloud (a Chameleon VM) is used **only** when one of them fails. The cloud's copy of personal data is encrypted, and edge-only facts never leave the Pi.

- Design: [docs/DESIGN.md](docs/DESIGN.md)
- Prototype plan, setup steps, experiments, simulation results: [docs/PROTOTYPE.md](docs/PROTOTYPE.md)

```
pip install -r requirements.txt
python -m pytest -q                                                    # 19 tests
python scripts/run_dfw.py --mode sim --experiment scenarios --reps 3   # DFW airport scenarios (simulation)
python scripts/run_dfw.py --mode sim --experiment recovery             # crash + restart (simulation)
python scripts/demo_web.py                                             # live demo in the browser (add --mode real --config config/prototype.yaml for the devices)
```
