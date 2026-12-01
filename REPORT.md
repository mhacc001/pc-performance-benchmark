# Benchmark report

5 configurations, 5 repeats per test.

## Systems tested

| config | CPU | cores | RAM GB | OS | BIOS / platform | power setting |
|---|---|---|---|---|---|---|
| linux-ubuntu | AMD EPYC 9V74 80-Core Processor | 2C/4T | 16.8 | Linux 7.0.0-1020-azure | Hyper-V UEFI Release v4.1 / Virtual Machine | - |
| macos-intel-i7-6820hq | Intel(R) Core(TM) i7-6820HQ CPU @ 2.70GHz | 4C/8T | 17.2 | Darwin 21.6.0 | MacBookPro13,3 | - |
| windows-balanced | AMD EPYC 9V45 96-Core Processor | 2C/4T | 17.2 | Windows 2025Server | Microsoft Corporation Hyper-V UEFI Release v4.1 (04/22/2026 00:00:00) / Virtual Machine | Balanced |
| windows-cinebench-host | AMD EPYC 9V45 96-Core Processor | 2C/4T | 17.2 | Windows 2025Server | Microsoft Corporation Hyper-V UEFI Release v4.1 (04/22/2026 00:00:00) / Virtual Machine | High performance |
| windows-high-performance | AMD EPYC 9V45 96-Core Processor | 2C/4T | 17.2 | Windows 2025Server | Microsoft Corporation Hyper-V UEFI Release v4.1 (04/22/2026 00:00:00) / Virtual Machine | High performance |

## Results

| config | 1-core hashes/s | all-core hashes/s | speedup | efficiency | memory GB/s | disk write MB/s | sustained change | worst CV |
|---|---|---|---|---|---|---|---|---|
| linux-ubuntu | 3,419,265 | 6,882,185 | 2.01x | 50.3% | 3.83 | 184 | 0.0% | 1.09% |
| macos-intel-i7-6820hq | 856,131 | 2,790,592 | 3.26x | 40.7% | 3.13 | 1,061 | 36.6% | 7.86% |
| windows-balanced | 2,771,002 | 5,904,351 | 2.13x | 53.3% | 17.29 | 137 | 0.3% | 2.4% |
| windows-cinebench-host | 2,998,490 | 5,814,597 | 1.94x | 48.5% | 19.26 | 149 | -0.9% | 3.14% |
| windows-high-performance | 2,809,948 | 5,629,120 | 2.0x | 50.1% | 17.21 | 128 | -1.3% | 2.54% |

## Findings

- **Fastest single core:** linux-ubuntu at 3,419,265 hashes/s.
- **linux-ubuntu:** all-core speedup 2.01x on 2C/4T (50.3% scaling efficiency); sustained-load change 0.0%; worst run-to-run variation 1.09%.
- **macos-intel-i7-6820hq:** all-core speedup 3.26x on 4C/8T (40.7% scaling efficiency); sustained-load change 36.6%; worst run-to-run variation 7.86%.
- **windows-balanced:** all-core speedup 2.13x on 2C/4T (53.3% scaling efficiency); sustained-load change 0.3%; worst run-to-run variation 2.4%.
- **windows-cinebench-host:** all-core speedup 1.94x on 2C/4T (48.5% scaling efficiency); sustained-load change -0.9%; worst run-to-run variation 3.14%.
- **windows-high-performance:** all-core speedup 2.0x on 2C/4T (50.1% scaling efficiency); sustained-load change -1.3%; worst run-to-run variation 2.54%.
- **Hyper-threading on linux-ubuntu:** going from 2 to 4 workers added 0% throughput, so the extra threads share physical cores.
- **Hyper-threading on macos-intel-i7-6820hq:** going from 4 to 8 workers added 10% throughput, so the extra threads share physical cores.
- **Hyper-threading on windows-balanced:** going from 2 to 4 workers added 7% throughput, so the extra threads share physical cores.
- **Hyper-threading on windows-cinebench-host:** going from 2 to 4 workers added 7% throughput, so the extra threads share physical cores.
- **Hyper-threading on windows-high-performance:** going from 2 to 4 workers added 9% throughput, so the extra threads share physical cores.
- **Noisy configs (variation over 5%):** macos-intel-i7-6820hq. Results there need more repeats or a quieter system before comparing.

## Charts

![scaling](charts/scaling.png)

![throughput](charts/throughput.png)

![sustained](charts/sustained.png)

![telemetry](charts/telemetry.png)
