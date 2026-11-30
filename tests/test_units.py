"""Fast unit tests (no network)."""
import asyncio

from semrescue.coordinator.fusion import fuse
from semrescue.coordinator.health import CLOSED, HALF_OPEN, OPEN, CircuitBreaker
from semrescue.coordinator.policy import FALLBACK_CHAINS, PERSONAL_OPS, WRITE_CHAINS, chain_for
from semrescue.coordinator.router import KeywordRouter
from semrescue.store import Store


def test_personal_data_never_routed_to_fog():
    for op in PERSONAL_OPS:
        assert "fog" not in FALLBACK_CHAINS[op]
    assert "fog" not in WRITE_CHAINS["personal"]


def test_baseline_uses_primary_only():
    assert chain_for("personal_lookup", False) == ["edge"]
    assert chain_for("map_lookup", True) == ["fog", "cloud"]      # v2: cloud is the only backup
    assert chain_for("scene_read", True) == ["fog", "cloud"]
    assert chain_for("personal_lookup", True) == ["edge", "cloud"]
    assert chain_for("personal_lookup", True, edge_only=True) == ["edge"]  # never to the cloud


def test_vault_round_trip(tmp_path):
    from semrescue.privacy import Vault
    v = Vault(tmp_path / "k.key")
    token = v.encrypt("E27")
    assert "E27" not in token and v.decrypt(token) == "E27"
    other = Vault(tmp_path / "other.key")
    import pytest
    with pytest.raises(ValueError):
        other.decrypt(token)


def test_store_last_writer_wins_and_changes():
    s = Store()
    assert s.put("personal", "k", "old", origin="edge", updated_at=1.0)
    assert not s.put("personal", "k", "older", origin="cloud", updated_at=0.5)
    assert s.put("personal", "k", "new", origin="cloud", updated_at=2.0)
    assert s.get("personal", "k")["value"] == "new"
    recs, seq = s.changes_since("personal", 0)
    assert len(recs) == 1 and seq == 2
    assert s.changes_since("personal", 0, exclude_origin="cloud")[0] == []


def test_circuit_breaker_cycle():
    now = [0.0]
    b = CircuitBreaker(failures_to_open=2, open_s=5.0, clock=lambda: now[0])
    b.record_failure()
    assert b.state == CLOSED and b.allow()
    b.record_failure()
    assert b.state == OPEN and not b.allow()
    now[0] = 6.0
    assert b.allow() and b.state == HALF_OPEN
    b.record_failure()
    assert b.state == OPEN
    now[0] = 12.0
    assert b.allow()
    b.record_success()
    assert b.state == CLOSED


def _part(pid, op, status, answer=None, staleness=None):
    return {"id": pid, "op": op, "text": "x", "status": status, "answer": answer, "staleness_s": staleness}


def test_fusion_partial_and_stale():
    r = fuse([_part("p1", "scene_read", "ok", "The text says: Exit."),
              _part("p2", "personal_lookup", "failed")])
    assert r["status"] == "partial" and r["completeness"] == 0.5
    assert "personal information" in r["text"]
    r = fuse([_part("p1", "personal_lookup", "ok", "Your seat is 14C.", staleness=600)])
    assert r["status"] == "complete" and "may be out of date" in r["text"]
    assert fuse([_part("p1", "map_lookup", "failed")])["status"] == "failed"


def test_keyword_router():
    r = KeywordRouter()
    parts = asyncio.run(r.route("Where is my gate?"))
    assert [p["op"] for p in parts] == ["personal_lookup", "map_lookup"]
    assert parts[1]["arg"] == "$p1" and parts[1]["depends_on"] == ["p1"]
    parts = asyncio.run(r.route("What does this sign say and what is my seat number?"))
    assert [p["op"] for p in parts] == ["scene_read", "personal_lookup"]
    assert parts[1]["arg"] == "boarding_pass.seat"


def _fake_client(monkeypatch, handler):
    import httpx
    import semrescue.backend as be
    real = httpx.AsyncClient
    monkeypatch.setattr(be.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


def test_ollama_vision_request_carries_image(monkeypatch):
    import json, httpx
    from semrescue.backend import OllamaBackend
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content)); seen["url"] = str(req.url)
        return httpx.Response(200, json={"response": "Gates E22 to E30 are to the left."})
    _fake_client(monkeypatch, handler)
    out = asyncio.run(OllamaBackend("http://fog:11434", "qwen2.5vl:3b").generate(
        "scene_read", "which way to my gate", "", image_b64="QUJD"))
    assert out.startswith("Gates E22") and seen["images"] == ["QUJD"] and seen["url"].endswith("/api/generate")


def test_openai_compatible_request_carries_image_and_key(monkeypatch):
    import json, httpx
    from semrescue.backend import OpenAICompatBackend
    monkeypatch.setenv("CLOUD_API_KEY", "test-key")
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content); seen["auth"] = req.headers.get("authorization")
        return httpx.Response(200, json={"choices": [{"message": {"content": "Baggage claim E34."}}]})
    _fake_client(monkeypatch, handler)
    out = asyncio.run(OpenAICompatBackend("https://api.example/v1", "some-vlm").generate(
        "scene_read", "is this my carousel", "", image_b64="QUJD"))
    parts = seen["body"]["messages"][0]["content"]
    assert out == "Baggage claim E34." and seen["auth"] == "Bearer test-key"
    assert parts[1]["image_url"]["url"] == "data:image/jpeg;base64,QUJD"
