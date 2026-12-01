"""Turns results/*.json into comparison charts and REPORT.md with findings.

Usage: python analyze.py [results_dir]
"""
import glob
import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

RES = sys.argv[1] if len(sys.argv) > 1 else "results"
CHARTS = "charts"
os.makedirs(CHARTS, exist_ok=True)

runs = [json.load(open(p)) for p in sorted(glob.glob(os.path.join(RES, "*.json")))]
if not runs:
    sys.exit("no results found")
plt.rcParams.update({"figure.dpi": 130, "axes.grid": True, "grid.alpha": 0.3,
                     "axes.spines.top": False, "axes.spines.right": False})


def fmt(x, d=0):
    return f"{x:,.{d}f}"


# ---------------------------------------------------------------- tables
rows = []
for r in runs:
    s, res = r["system"], r["results"]
    sc = res["cpu_scaling"]
    top = sc[max(sc, key=int)]
    rows.append({
        "config": r["label"],
        "cpu": s["cpu_model"],
        "cores": f'{s["cores_physical"]}C/{s["cores_logical"]}T',
        "ram_gb": s["ram_gb"],
        "single_core": sc["1"]["mean"],
        "all_core": top["mean"],
        "speedup": top["speedup"],
        "efficiency_pct": top["efficiency_pct"],
        "mem_gb_s": res["memory_gb_s"]["mean"],
        "disk_write": res["disk"]["write_mb_s"]["mean"],
        "sustained_drop_pct": res["sustained"]["drop_pct"],
        "worst_cv_pct": max(v["cv_pct"] for v in sc.values()),
    })
df = pd.DataFrame(rows)
df.to_csv(os.path.join(CHARTS, "summary.csv"), index=False)

# ---------------------------------------------------------------- charts
# 1. multi-core scaling
fig, ax = plt.subplots(figsize=(7, 4))
for r in runs:
    sc = r["results"]["cpu_scaling"]
    ks = sorted(sc, key=int)
    ax.plot([int(k) for k in ks], [sc[k]["speedup"] for k in ks], marker="o", label=r["label"])
mx = max(int(k) for r in runs for k in r["results"]["cpu_scaling"])
ax.plot([1, mx], [1, mx], "--", color="grey", lw=1, label="perfect scaling")
ax.set(xlabel="worker processes", ylabel="speedup vs 1 core", title="Multi-core scaling")
ax.legend(fontsize=8)
fig.tight_layout(); fig.savefig(f"{CHARTS}/scaling.png"); plt.close(fig)

# 2. sustained load over time (throttling)
fig, ax = plt.subplots(figsize=(7, 4))
for r in runs:
    s = r["results"]["sustained"]
    base = s["hashes_per_s"][0] or 1
    xs = [(i + 1) * s["window_s"] for i in range(len(s["hashes_per_s"]))]
    ax.plot(xs, [100 * v / base for v in s["hashes_per_s"]], marker=".", label=r["label"])
ax.set(xlabel="seconds under full load", ylabel="% of starting throughput",
       title="Sustained all-core load (throttling check)")
ax.legend(fontsize=8)
fig.tight_layout(); fig.savefig(f"{CHARTS}/sustained.png"); plt.close(fig)

# 3. single vs all-core throughput
fig, ax = plt.subplots(figsize=(7, 4))
x = range(len(df))
ax.bar([i - 0.2 for i in x], df["single_core"] / 1e6, 0.4, label="1 core")
ax.bar([i + 0.2 for i in x], df["all_core"] / 1e6, 0.4, label="all cores")
ax.set_xticks(list(x), df["config"], rotation=15, fontsize=8)
ax.set(ylabel="million SHA-256 hashes / s", title="CPU throughput by configuration")
ax.legend()
fig.tight_layout(); fig.savefig(f"{CHARTS}/throughput.png"); plt.close(fig)

# 4. telemetry timeline (CPU load + clock) for each run
fig, axes = plt.subplots(len(runs), 1, figsize=(7, 2.2 * len(runs)), sharex=False, squeeze=False)
for ax, r in zip(axes[:, 0], runs):
    t = pd.DataFrame(r["telemetry"])
    t["t"] -= t["t"].min()
    ax.plot(t["t"], t["cpu_pct"], lw=1, label="CPU load %")
    ax.set_ylim(0, 105)
    ax.set_title(r["label"], fontsize=9)
    if t["freq_mhz"].notna().any() and t["freq_mhz"].nunique() > 1:
        ax2 = ax.twinx()
        ax2.plot(t["t"], t["freq_mhz"], lw=1, color="tab:red", label="clock MHz")
        ax2.set_ylabel("MHz", fontsize=8)
    ax.set_ylabel("load %", fontsize=8)
axes[-1, 0].set_xlabel("seconds")
fig.suptitle("Telemetry during the run", fontsize=10)
fig.tight_layout(); fig.savefig(f"{CHARTS}/telemetry.png"); plt.close(fig)

# ---------------------------------------------------------------- findings
find = []
best = df.loc[df["single_core"].idxmax()]
find.append(f"**Fastest single core:** {best['config']} at {fmt(best['single_core'])} hashes/s.")
for _, r in df.iterrows():
    find.append(f"**{r['config']}:** all-core speedup {r['speedup']}x on {r['cores']} "
                f"({r['efficiency_pct']}% scaling efficiency); sustained-load change {r['sustained_drop_pct']}%; "
                f"worst run-to-run variation {r['worst_cv_pct']}%.")
for _, r in df.iterrows():
    phys, logi = (int(v) for v in r["cores"].rstrip("T").split("C/"))
    if logi > phys:
        sc = next(x for x in runs if x["label"] == r["config"])["results"]["cpu_scaling"]
        if str(phys) in sc and str(logi) in sc:
            gain = 100 * (sc[str(logi)]["mean"] / sc[str(phys)]["mean"] - 1)
            find.append(f"**Hyper-threading on {r['config']}:** going from {phys} to {logi} workers "
                        f"added {abs(gain) if abs(gain)<0.5 else gain:.0f}% throughput, so the extra threads share physical cores.")
win = df[df["config"].str.startswith("windows-")]
if len(win) == 2:
    b = win[win["config"].str.contains("balanced")].iloc[0]
    h = win[win["config"].str.contains("high")].iloc[0]
    d1 = 100 * (h["single_core"] / b["single_core"] - 1)
    dn = 100 * (h["all_core"] / b["all_core"] - 1)
    find.append(f"**Windows power plan:** High performance vs Balanced changed single-core by {d1:+.1f}% "
                f"and all-core by {dn:+.1f}%.")
noisy = df[df["worst_cv_pct"] > 5]
if len(noisy):
    find.append("**Noisy configs (variation over 5%):** " + ", ".join(noisy["config"]) +
                ". Results there need more repeats or a quieter system before comparing.")

lines = ["# Benchmark report", "",
         f"{len(runs)} configurations, {runs[0]['repeats']} repeats per test.", "",
         "## Systems tested", "",
         "| config | CPU | cores | RAM GB | OS | BIOS / platform | power setting |",
         "|---|---|---|---|---|---|---|"]
for r in runs:
    s = r["system"]
    power = s.get("power_plan", "").split("(")[-1].rstrip(")") or s.get("cpu_governor", "") or "-"
    plat = s.get("bios") or s.get("model") or "-"
    if s.get("virtualized"):
        plat += f" / {s['virtualized']}"
    lines.append(f"| {r['label']} | {s['cpu_model']} | {s['cores_physical']}C/{s['cores_logical']}T | "
                 f"{s['ram_gb']} | {s['os']} | {plat} | {power} |")
lines += ["", "## Results", "",
          "| config | 1-core hashes/s | all-core hashes/s | speedup | efficiency | memory GB/s | disk write MB/s | sustained change | worst CV |",
          "|---|---|---|---|---|---|---|---|---|"]
for _, r in df.iterrows():
    lines.append(f"| {r['config']} | {fmt(r['single_core'])} | {fmt(r['all_core'])} | {r['speedup']}x | "
                 f"{r['efficiency_pct']}% | {r['mem_gb_s']:.2f} | {fmt(r['disk_write'])} | "
                 f"{r['sustained_drop_pct']}% | {r['worst_cv_pct']}% |")
lines += ["", "## Findings", ""] + [f"- {f}" for f in find]
lines += ["", "## Charts", "", "![scaling](charts/scaling.png)", "",
          "![throughput](charts/throughput.png)", "", "![sustained](charts/sustained.png)", "",
          "![telemetry](charts/telemetry.png)", ""]
open("REPORT.md", "w").write("\n".join(lines))
print("\n".join(find))
print(f"\nwrote REPORT.md and {len(os.listdir(CHARTS))} files in {CHARTS}/")
