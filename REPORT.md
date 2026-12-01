# Benchmark report

1 configurations, 5 repeats per test.

## Systems tested

| config | CPU | cores | RAM GB | OS | BIOS / platform | power setting |
|---|---|---|---|---|---|---|
| macos-intel-i7-6820hq | Intel(R) Core(TM) i7-6820HQ CPU @ 2.70GHz | 4C/8T | 17.2 | Darwin 21.6.0 | MacBookPro13,3 | - |

## Results

| config | 1-core hashes/s | all-core hashes/s | speedup | efficiency | memory GB/s | disk write MB/s | sustained change | worst CV |
|---|---|---|---|---|---|---|---|---|
| macos-intel-i7-6820hq | 856,131 | 2,790,592 | 3.26x | 40.7% | 3.13 | 1,061 | 36.6% | 7.86% |

## Findings

- **Fastest single core:** macos-intel-i7-6820hq at 856,131 hashes/s.
- **macos-intel-i7-6820hq:** all-core speedup 3.26x on 4C/8T (40.7% scaling efficiency); sustained-load change 36.6%; worst run-to-run variation 7.86%.
- **Hyper-threading on macos-intel-i7-6820hq:** going from 4 to 8 workers added 10% throughput, so the extra threads share physical cores.
- **Noisy configs (variation over 5%):** macos-intel-i7-6820hq. Results there need more repeats or a quieter system before comparing.

## Charts

![scaling](charts/scaling.png)

![throughput](charts/throughput.png)

![sustained](charts/sustained.png)

![telemetry](charts/telemetry.png)
