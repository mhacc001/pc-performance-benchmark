# PC Performance Benchmark Harness

A Python tool that benchmarks a computer the way a performance lab does: it runs repeatable CPU, memory and storage tests, records system telemetry while every test runs, and turns the results into charts and a findings report. Running the same harness on different machines or settings, such as a Windows power plan, gives a side-by-side comparison.

![console run](screenshots/mac-run-console.png)

## What it measures

| Test | What it shows |
|---|---|
| **CPU scaling** (1, 2, 4 ... all threads) | Single-core speed, multi-core speedup, scaling efficiency and how much hyper-threading adds |
| **Memory bandwidth** | Large block copy speed in GB/s |
| **Storage** | Sequential write (flushed to disk) and read speed in MB/s |
| **Sustained load** (all cores, 60–90 s) | Whether performance drops over time, i.e. thermal or power throttling |
| **Telemetry** (every 0.5 s) | CPU load, clock speed, memory use, and temperature where the OS exposes it |
| **System info** | CPU model, cores/threads, RAM, OS; on Windows also BIOS version and active power plan (PowerShell/WMI); on Linux the CPU governor |

Every test is repeated (5 times by default). The report gives the mean, the standard deviation and the coefficient of variation, and flags any configuration whose run-to-run variation is over 5%, because a difference is only worth reporting when it is bigger than the noise.

## How it works

```
bench.py     runs the tests + telemetry sampler, saves results/<label>.json
analyze.py   reads every results/*.json, writes charts/ and REPORT.md
.github/workflows/benchmark.yml
             runs the harness on GitHub's Windows and Linux machines:
             Windows is run twice, Balanced vs High performance power plan
```

```bash
pip install -r requirements.txt
python bench.py --label my-laptop --repeats 5 --sustain 90
python analyze.py
```

## Results across 4 configurations

| Config | CPU | 1-core hashes/s | All-core hashes/s | Memory GB/s | Disk write MB/s | Sustained change |
|---|---|---|---|---|---|---|
| MacBook Pro (laptop) | Intel Core i7-6820HQ, 4C/8T | 856,131 | 2,790,592 | 3.13 | 1,061 | **−36.6%** |
| Windows Server, Balanced | AMD EPYC 9V45 VM, 2C/4T | 2,771,002 | 5,904,351 | 17.29 | 137 | +0.3% |
| Windows Server, High performance | AMD EPYC 9V45 VM, 2C/4T | 2,809,948 | 5,629,120 | 17.21 | 128 | −1.3% |
| Ubuntu Linux | AMD EPYC 9V74 VM, 2C/4T | 3,419,265 | 6,882,185 | 3.83 | 184 | 0.0% |

**Cross-machine findings**

- **The laptop throttles and the servers do not.** The servers held flat throughput for the full 90 seconds, while the laptop lost 36.6%. Data-center cooling and power delivery are built for constant full load; a thin laptop is built for short bursts.
- **The Windows power plan made no real difference here.** High performance vs Balanced: +1.4% single-core, −4.7% all-core, about the size of the run-to-run noise. On a virtual machine the host controls clock speed and power, so the guest's power plan has little effect. On a physical laptop the same test would be expected to show a real gap, and the harness is built to measure that.
- **A 2016 laptop SSD beats cloud VM disks on raw write speed** (1,061 vs 128–184 MB/s), because cloud disks are network-attached and throttled, while the VMs win on CPU and Windows memory bandwidth.
- **Virtual threads add little.** Going from 2 to 4 threads added 7–9% on Windows and nothing on Linux, because each pair of threads shares one physical core.

![throughput](charts/throughput.png)

## First results: MacBook Pro, Intel Core i7-6820HQ (4 cores / 8 threads)

| Metric | Result |
|---|---|
| Single core | 856,131 hashes/s (0.76% variation) |
| All 8 threads | 2,790,592 hashes/s |
| Multi-core speedup | 3.26x |
| 4 → 8 threads (hyper-threading) | +10% |
| Memory copy | 3.13 GB/s |
| Disk write | 1,061 MB/s |
| Sustained 90 s full load | **−36.6%** from start to end |

**Findings**

- **Throttling under sustained load.** The laptop held 100% of its starting throughput for about 40 seconds, then fell and oscillated between 60% and 85%, ending 36.6% lower. That fits a turbo budget running out, after which the chip drops to clock speeds its cooling and power limits can hold. A short benchmark would miss this completely, which is why the sustained test exists.
- **Hyper-threading adds little to this workload.** Going from 4 to 8 threads added only 10%, because the extra threads share the same 4 physical cores and this hashing workload already keeps each core busy.
- **The 8-thread result is the noisiest** (7.9% variation vs under 1% for 1 and 4 cores). When every thread is loaded, background tasks compete for the CPU. That result needs more repeats before it can be compared.

![sustained load](charts/sustained.png)

![scaling](charts/scaling.png)

![telemetry](charts/telemetry.png)

The full generated report, with every configuration including the Windows power plan runs, is in [REPORT.md](REPORT.md).

## Built with

Python, psutil, pandas, matplotlib, PowerShell/WMI and GitHub Actions. Built with AI-assisted coding (Claude Code).
