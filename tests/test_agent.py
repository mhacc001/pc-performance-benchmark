"""Offline tests for the self-adjusting loop (no benchmark run, no API calls)."""
import json
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import agent  # noqa: E402
import bench  # noqa: E402


def round_(cv=1.0, drop=2.0, repeats=5, sustain=60, fp="abc"):
    return {"round": 1, "settings": {"repeats": repeats, "sustain": sustain},
            "summary": {"cv_pct": {"cpu_x1": cv}, "worst_cv": cv,
                        "noisy_tests": ["cpu_x1"] if cv > agent.CV_LIMIT else [],
                        "sustained_drop_pct": drop, "fingerprint": fp}}


def test_clean_results_stop():
    assert agent.plan_rules([round_()])["stop"] is True


def test_noisy_test_gets_more_repeats():
    p = agent.plan_rules([round_(cv=9.3)])
    assert not p["stop"] and p["repeats"] == 10 and "cpu_x1" in p["reason"]


def test_big_drop_gets_longer_window_once():
    p = agent.plan_rules([round_(drop=36.6)])
    assert not p["stop"] and p["sustain"] == 120
    # already confirmed with a longer window -> accept instead of looping
    h = [round_(drop=36.6), round_(drop=35.0, sustain=120)]
    assert agent.plan_rules(h)["stop"] is True


def test_limits_are_enforced():
    assert agent.clamp("repeats", 100) == 15 and agent.clamp("sustain", 5) == 30
    p = agent.plan_rules([round_(cv=9.0, repeats=15)])
    assert p["stop"] is True  # cannot add repeats past the cap


def test_fingerprint_changes_when_memory_or_bios_changes():
    base = {"cpu_model": "x", "bios": "1.0", "drivers": [{"device": "gpu", "version": "1"}],
            "memory_modules": [{"slot": "A1", "size": "8 GB"}]}
    fp = bench.fingerprint(base)
    assert fp == bench.fingerprint(dict(base))
    assert fp != bench.fingerprint({**base, "memory_modules": [{"slot": "A1", "size": "16 GB"}]})
    assert fp != bench.fingerprint({**base, "bios": "1.1"})
    assert fp != bench.fingerprint({**base, "drivers": [{"device": "gpu", "version": "2"}]})


def test_claude_plan_is_clamped(monkeypatch):
    reply = {"stop": False, "repeats": 50, "sustain": 1000, "reason": "confirm throttling"}

    class FakeMessages:
        def create(self, **kw):
            assert kw["output_config"]["format"]["type"] == "json_schema"
            return SimpleNamespace(stop_reason="end_turn", model=kw["model"],
                                   content=[SimpleNamespace(type="text", text=json.dumps(reply))])

    fake = SimpleNamespace(beta=SimpleNamespace(messages=FakeMessages()))
    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", lambda: fake)
    p = agent.plan_claude([round_(drop=40)])
    assert p["repeats"] == 15 and p["sustain"] == 300 and p["planner"].startswith("claude")


def test_stops_when_more_repeats_do_not_help():
    r1 = round_(cv=13.9, repeats=3)
    r2 = round_(cv=12.8, repeats=8)
    p = agent.plan_rules([r1, r2])
    assert p["stop"] is True and p["unreliable"] == ["cpu_x1"]


def test_keeps_going_when_repeats_help():
    r1 = round_(cv=15.5, repeats=3)
    r2 = round_(cv=6.0, repeats=8)   # still noisy but clearly improving
    p = agent.plan_rules([r1, r2])
    assert not p["stop"] and p["repeats"] == 13


def test_claude_code_plan_is_clamped(monkeypatch):
    out = {"is_error": False, "modelUsage": {"claude-opus-5-5": {}},
           "structured_output": {"stop": False, "repeats": 10, "sustain": 2, "reason": "re-run"}}
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/claude")
    monkeypatch.setattr(agent.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(stdout=json.dumps(out), returncode=0))
    p = agent.plan_claude_code([round_(cv=13.9, repeats=3)])
    assert p["repeats"] == 10 and p["sustain"] == 30 and p["clamped_from"]["sustain"] == 2
