"""Self-adjusting test loop for bench.py.

Runs the benchmark, reads the results, and decides on its own whether the
numbers can be trusted or need another run with different settings:

  * a test is noisy (run-to-run variation > 5%)  -> re-run with more repeats
  * the sustained test shows a big drop (> 10%)  -> re-run with a longer
    sustained window to confirm it is real throttling, not a blip
  * more repeats did not shrink the noise   -> stop and mark the test
    unreliable on this machine (the noise is the machine, e.g. a shared VM)
  * the machine changed since the last run with the same label (BIOS,
    firmware, driver or memory-module fingerprint differs) -> flag it, so a
    performance change is not blamed on the wrong cause

Two planners pick the next settings:
  --planner rules   fixed rules above (default, no network, no API key)
  --planner claude  Claude reads the results and proposes the next settings
                    through the Anthropic API (needs ANTHROPIC_API_KEY)
  --planner claude-code
                    same, but through the local Claude Code CLI (`claude -p`)
                    with a JSON schema - no API key, uses the Claude Code login
  Claude's answer is always checked and clamped to safe limits before anything runs

Every round, the settings, the results summary and the reason for the next
decision are written to results/<label>-agent-log.json.

Usage:
    python agent.py --label my-laptop
    python agent.py --label win-high-perf --planner claude --max-rounds 4
"""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

CV_LIMIT = 5.0          # % run-to-run variation we accept
DROP_LIMIT = 10.0       # % sustained-load drop that needs confirming
LIMITS = {"repeats": (3, 15), "sustain": (30, 300)}
MODEL = "claude-opus-5-5"


# ---------------------------------------------------------------- results
def summarize(record):
    """Compact view of one bench.py result file - what a planner looks at."""
    res = record["results"]
    cvs = {f"cpu_x{k}": v["cv_pct"] for k, v in res["cpu_scaling"].items()}
    cvs["memory"] = res["memory_gb_s"]["cv_pct"]
    if "write_mb_s" in res["disk"]:          # read is served from cache, so only write is judged
        cvs["disk_write"] = res["disk"]["write_mb_s"]["cv_pct"]
    return {
        "repeats": record["repeats"],
        "sustain_s": len(res["sustained"]["hashes_per_s"]) * res["sustained"]["window_s"],
        "cv_pct": cvs,
        "worst_cv": max(cvs.values()),
        "noisy_tests": sorted(k for k, v in cvs.items() if v > CV_LIMIT),
        "sustained_drop_pct": res["sustained"]["drop_pct"],
        "fingerprint": record["system"].get("fingerprint"),
    }


def clamp(name, value):
    lo, hi = LIMITS[name]
    return max(lo, min(hi, int(value)))


# ---------------------------------------------------------------- planners
def plan_rules(history):
    s, prev = history[-1]["summary"], history[-1]["settings"]
    nxt, why = dict(prev), []
    # learn from the last round: if adding repeats did not shrink the noise,
    # the noise comes from the machine (e.g. a shared cloud VM), not from too
    # few samples - more repeats would only waste time
    if len(history) > 1 and s["noisy_tests"]:
        before = history[-2]["summary"]
        same = [t for t in s["noisy_tests"] if t in before["noisy_tests"]]
        if same and prev["repeats"] > history[-2]["settings"]["repeats"]:
            stuck = [t for t in same if s["cv_pct"][t] > 0.8 * before["cv_pct"][t]]
            if stuck:
                return {"stop": True, "unreliable": stuck,
                        "reason": f"{', '.join(stuck)} still varies "
                                  f"{', '.join(str(s['cv_pct'][t]) + '%' for t in stuck)} after going from "
                                  f"{history[-2]['settings']['repeats']} to {prev['repeats']} repeats: the noise "
                                  "comes from this machine, not from too few samples; marked unreliable here"}
    if s["noisy_tests"] and prev["repeats"] < LIMITS["repeats"][1]:
        nxt["repeats"] = clamp("repeats", prev["repeats"] + 5)
        why.append(f"{', '.join(s['noisy_tests'])} varied more than {CV_LIMIT}% "
                   f"(worst {s['worst_cv']}%): more repeats")
    drop = s["sustained_drop_pct"] or 0
    already_extended = any(h["settings"]["sustain"] < prev["sustain"] for h in history[:-1])
    if drop > DROP_LIMIT and prev["sustain"] < LIMITS["sustain"][1] and not already_extended:
        nxt["sustain"] = clamp("sustain", prev["sustain"] * 2)
        why.append(f"sustained load dropped {drop}%: longer window to confirm throttling")
    if not why:
        return {"stop": True, "reason": "all tests within limits; results accepted"}
    return {"stop": False, **nxt, "reason": "; ".join(why)}


PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "stop": {"type": "boolean"},
        "repeats": {"type": "integer"},
        "sustain": {"type": "integer"},
        "reason": {"type": "string"},
    },
    "required": ["stop", "repeats", "sustain", "reason"],
    "additionalProperties": False,
}

SYSTEM = (
    "You plan the next run of a PC performance benchmark. You get the settings and a results "
    "summary for every round so far. Decide whether the results are trustworthy or whether one "
    "more run with different settings would make them trustworthy. Settings: 'repeats' (runs per "
    f"test, {LIMITS['repeats'][0]}-{LIMITS['repeats'][1]}) and 'sustain' (seconds of sustained "
    f"all-core load, {LIMITS['sustain'][0]}-{LIMITS['sustain'][1]}). A test with cv_pct above "
    f"{CV_LIMIT} is noisy; a sustained_drop_pct above {DROP_LIMIT} may be thermal or power "
    "throttling and is worth confirming with a longer window. If the fingerprint changed between "
    "rounds, the hardware, firmware or drivers changed - say so in the reason. Stop as soon as "
    "the results are trustworthy or another run would not help. Keep 'reason' to one sentence."
)


def plan_claude(history):
    import anthropic  # only needed for this planner

    client = anthropic.Anthropic()
    rounds = [{"round": h["round"], "settings": h["settings"], "summary": h["summary"]} for h in history]
    try:
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": PLAN_SCHEMA}},
            system=SYSTEM,
            messages=[{"role": "user", "content": json.dumps(rounds, indent=1)}],
        )
    except anthropic.AuthenticationError:
        raise SystemExit("No valid Anthropic credentials: set ANTHROPIC_API_KEY or use --planner rules")
    except anthropic.APIConnectionError:
        print("  claude planner: network error, falling back to the rules planner")
        return {**plan_rules(history), "planner": "rules (fallback)"}
    except anthropic.APIStatusError as e:
        print(f"  claude planner: API error {e.status_code}, falling back to the rules planner")
        return {**plan_rules(history), "planner": "rules (fallback)"}
    if resp.stop_reason != "end_turn":
        print(f"  claude planner stopped with {resp.stop_reason}, falling back to the rules planner")
        return {**plan_rules(history), "planner": "rules (fallback)"}
    text = next(b.text for b in resp.content if b.type == "text")
    plan = json.loads(text)
    # never trust the model's numbers blindly: clamp to the safe range
    plan["repeats"] = clamp("repeats", plan["repeats"])
    plan["sustain"] = clamp("sustain", plan["sustain"])
    plan["planner"] = f"claude ({resp.model})"
    return plan


def plan_claude_code(history):
    """Same planner through the Claude Code CLI in headless mode (no API key)."""
    import shutil

    exe = shutil.which("claude")
    if not exe:
        print("  claude-code planner: `claude` CLI not found, falling back to the rules planner")
        return {**plan_rules(history), "planner": "rules (fallback)"}
    rounds = [{"round": h["round"], "settings": h["settings"], "summary": h["summary"]} for h in history]
    prompt = SYSTEM + "\n\nRounds so far:\n" + json.dumps(rounds, indent=1)
    cmd = [exe, "-p", prompt, "--output-format", "json", "--json-schema", json.dumps(PLAN_SCHEMA),
           "--disallowedTools", "Bash,Edit,Write,Read,NotebookEdit,WebFetch,WebSearch,Glob,Grep"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        data = json.loads(out.stdout)
        plan = data["structured_output"]
        if data.get("is_error") or not isinstance(plan, dict):
            raise ValueError("no structured output")
    except (subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as e:
        print(f"  claude-code planner failed ({e}), falling back to the rules planner")
        return {**plan_rules(history), "planner": "rules (fallback)"}
    asked = {"repeats": plan["repeats"], "sustain": plan["sustain"]}
    plan["repeats"] = clamp("repeats", plan["repeats"])
    plan["sustain"] = clamp("sustain", plan["sustain"])
    if asked != {"repeats": plan["repeats"], "sustain": plan["sustain"]}:
        plan["clamped_from"] = asked
    models = ", ".join(data.get("modelUsage", {}).keys()) or "claude"
    plan["planner"] = f"claude-code ({models})"
    return plan


# ---------------------------------------------------------------- loop
def previous_fingerprint(out, label):
    """Fingerprint from the last finished agent run with this label, if any."""
    path = os.path.join(out, f"{label}-agent-log.json")
    try:
        with open(path) as f:
            return json.load(f).get("final_fingerprint")
    except (OSError, ValueError):
        return None


def run_bench(label, settings, out):
    cmd = [sys.executable, "bench.py", "--label", label, "--repeats", str(settings["repeats"]),
           "--sustain", str(settings["sustain"]), "--out", out]
    subprocess.run(cmd, check=True)
    with open(os.path.join(out, f"{label}.json")) as f:
        return json.load(f)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", required=True)
    ap.add_argument("--planner", choices=["rules", "claude", "claude-code"], default="rules")
    ap.add_argument("--max-rounds", type=int, default=3)
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--sustain", type=int, default=60)
    ap.add_argument("--out", default="results")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    before = previous_fingerprint(a.out, a.label)
    settings = {"repeats": clamp("repeats", a.repeats), "sustain": clamp("sustain", a.sustain)}
    history, plan = [], None
    for rnd in range(1, a.max_rounds + 1):
        print(f"\n=== round {rnd}: repeats={settings['repeats']} sustain={settings['sustain']}s ===")
        record = run_bench(f"{a.label}-r{rnd}", settings, a.out)
        summary = summarize(record)
        history.append({"round": rnd, "settings": dict(settings), "summary": summary})
        if rnd == 1 and before and before != summary["fingerprint"]:
            msg = (f"machine changed since the last run (fingerprint {before} -> {summary['fingerprint']}): "
                   "BIOS, firmware, driver or memory modules differ")
            print("  ! " + msg)
            history[-1]["machine_changed"] = msg
        if a.planner == "claude":
            plan = plan_claude(history)
        elif a.planner == "claude-code":
            plan = plan_claude_code(history)
        else:
            plan = {**plan_rules(history), "planner": "rules"}
        if plan.get("clamped_from"):
            print(f"  (Claude asked for {plan['clamped_from']}, clamped to repeats={plan['repeats']} sustain={plan['sustain']})")
        history[-1]["decision"] = plan
        print(f"  [{plan['planner']}] {'STOP' if plan['stop'] else 'RE-RUN'}: {plan['reason']}")
        if plan["stop"]:
            break
        settings = {"repeats": plan["repeats"], "sustain": plan["sustain"]}

    log = {"label": a.label, "planner": a.planner,
           "finished": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           # accepted only if the planner stopped AND the last round was actually clean
           "rounds": history, "accepted": bool(plan and plan["stop"] and not plan.get("unreliable")
                                               and not history[-1]["summary"]["noisy_tests"]),
           "unreliable_tests": (plan or {}).get("unreliable", []),
           "final_fingerprint": history[-1]["summary"]["fingerprint"]}
    path = os.path.join(a.out, f"{a.label}-agent-log.json")
    with open(path, "w") as f:
        json.dump(log, f, indent=1)
    noisy = history[-1]["summary"]["noisy_tests"]
    status = ("results accepted" if log["accepted"] else
              f"unreliable on this machine: {', '.join(log['unreliable_tests'])}" if log["unreliable_tests"]
              else f"stopped, still noisy: {', '.join(noisy)}" if plan and plan["stop"]
              else "stopped at max rounds")
    print(f"\nsaved {path}: {len(history)} round(s), {status}")


if __name__ == "__main__":
    sys.exit(main())
