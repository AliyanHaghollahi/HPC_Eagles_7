"""Backup-tier policy: which tier answers a sub-query when its primary tier fails.

The order is decided by WHO HOLDS THE DATA first and by distance second:

  operation        primary   backups (in order)   why
  ---------------  --------  -------------------  ------------------------------------------
  personal_lookup  edge      cloud                personal facts live on the edge; the cloud
  position         edge      cloud                keeps a synced backup. The fog is closer but
                                                  never holds personal data (privacy rule), so
                                                  it cannot answer, however fast it is.
  map_lookup       fog       cloud                the cloud keeps a copy of the floor map
  scene_read       fog       cloud                needs a vision model
  scene_describe   fog       cloud

Version 2 (professor's feedback): the cloud is the ONLY backup tier. The edge is no
longer a backup for the fog, and the cloud is not used while edge and fog are healthy.

Privacy: the cloud keeps only an encrypted copy of personal facts (see privacy.py) and
facts marked edge-only are never sent to it, so their chain is just ["edge"].

Writes follow the same idea: personal writes go to edge, else cloud (encrypted; the edge
pulls them back when it recovers); map updates go to fog, else cloud.
"""
from __future__ import annotations

FALLBACK_CHAINS: dict[str, list[str]] = {
    "personal_lookup": ["edge", "cloud"],
    "position": ["edge", "cloud"],
    "map_lookup": ["fog", "cloud"],
    "scene_read": ["fog", "cloud"],
    "scene_describe": ["fog", "cloud"],
}

WRITE_CHAINS: dict[str, list[str]] = {
    "personal": ["edge", "cloud"],
    "map": ["fog", "cloud"],
}

PERSONAL_OPS = {"personal_lookup", "position"}

# Hard rules, checked by tests: personal data is never sent to the fog, and the cloud
# is the only backup tier.
for _op, _chain in FALLBACK_CHAINS.items():
    assert _chain[1:] == ["cloud"], _op
for _op in PERSONAL_OPS:
    assert "fog" not in FALLBACK_CHAINS[_op]
assert "fog" not in WRITE_CHAINS["personal"]


def primary_tier(op: str) -> str:
    return FALLBACK_CHAINS[op][0]


def chain_for(op: str, fault_tolerant: bool, edge_only: bool = False) -> list[str]:
    """Baseline (no fault tolerance) only ever uses the primary tier. Edge-only personal
    facts are never sent to the cloud, so they have no backup."""
    chain = FALLBACK_CHAINS[op]
    if not fault_tolerant or edge_only:
        return chain[:1]
    return list(chain)


def write_chain_for(ns: str, fault_tolerant: bool) -> list[str]:
    chain = WRITE_CHAINS[ns]
    return list(chain) if fault_tolerant else chain[:1]
