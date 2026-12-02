"""PC performance benchmark harness.

Runs repeatable CPU, memory and storage benchmarks, samples system telemetry
(CPU load, clock speed, memory, temperatures when the OS exposes them) while
each test runs, and saves everything to one JSON file per run so different
machines and configurations can be compared side by side.

Usage:
    python bench.py --label my-laptop
    python bench.py --label win-high-perf --repeats 5 --sustain 60
"""
import argparse
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from multiprocessing import Pool, Process, Queue

import psutil

HASHES_PER_JOB = 1_000_000     # CPU work unit (SHA-256 chain)
CHUNK = 20_000                # work unit reported during the sustained test
MEM_BLOCK_MB = 256
DISK_FILE_MB = 512


# ---------------------------------------------------------------- workloads
def cpu_job(n=HASHES_PER_JOB):
    h = b"benchmark"
    for _ in range(n):
        h = hashlib.sha256(h).digest()
    return h[0]


def sustain_worker(deadline, q):
    while time.perf_counter() < deadline:
        cpu_job(CHUNK)
        q.put(time.time())
    q.put(None)


# ---------------------------------------------------------------- telemetry
class Sampler(threading.Thread):
    """Samples CPU load, clock, memory and temperature every `interval` s."""

    def __init__(self, interval=0.5):
        super().__init__(daemon=True)
        self.interval, self.samples, self.test = interval, [], "idle"
        self._halt = threading.Event()
        psutil.cpu_percent(None)

    def run(self):
        while not self._halt.is_set():
            freq = psutil.cpu_freq()
            temp = None
            if hasattr(psutil, "sensors_temperatures"):
                try:
                    temps = psutil.sensors_temperatures() or {}
                    vals = [t.current for v in temps.values() for t in v if t.current]
                    temp = max(vals) if vals else None
                except Exception:
                    temp = None
            self.samples.append({
                "t": time.time(), "test": self.test,
                "cpu_pct": psutil.cpu_percent(None),
                "freq_mhz": round(freq.current, 1) if freq else None,
                "mem_pct": psutil.virtual_memory().percent,
                "temp_c": temp,
            })
            self._halt.wait(self.interval)

    def stop(self):
        self._halt.set()


# ---------------------------------------------------------------- tests
def summarize(values):
    mean = statistics.mean(values)
    sd = statistics.stdev(values) if len(values) > 1 else 0.0
    return {"runs": [round(v, 3) for v in values], "mean": round(mean, 3),
            "stdev": round(sd, 3), "cv_pct": round(100 * sd / mean, 2) if mean else None}


def test_cpu_scaling(repeats, sampler):
    """Throughput (hashes/s) at 1, 2, 4 ... N worker processes."""
    logical = psutil.cpu_count(logical=True)
    counts = sorted({1, 2, 4, 8, 16, psutil.cpu_count(logical=False) or 1, logical})
    counts = [c for c in counts if c <= logical]
    out = {}
    for k in counts:
        sampler.test = f"cpu_{k}"
        vals = []
        with Pool(k) as pool:
            pool.map(cpu_job, [1000] * k)            # warm up the workers
            for _ in range(repeats):
                t0 = time.perf_counter()
                pool.map(cpu_job, [HASHES_PER_JOB] * k)
                vals.append(k * HASHES_PER_JOB / (time.perf_counter() - t0))
        out[str(k)] = summarize(vals)
        print(f"  cpu x{k:<3} {out[str(k)]['mean']:>14,.0f} hashes/s  cv {out[str(k)]['cv_pct']}%")
    base = out["1"]["mean"]
    for k, r in out.items():
        r["speedup"] = round(r["mean"] / base, 2)
        r["efficiency_pct"] = round(100 * r["mean"] / (base * int(k)), 1)
    return out


def test_memory(repeats, sampler):
    """Large block copy bandwidth in GB/s."""
    sampler.test = "memory"
    src = bytearray(os.urandom(1024 * 1024)) * MEM_BLOCK_MB
    vals = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        dst = bytes(src)
        vals.append(2 * len(src) / (time.perf_counter() - t0) / 1e9)  # read + write
        del dst
    r = summarize(vals)
    print(f"  memory   {r['mean']:.2f} GB/s  cv {r['cv_pct']}%")
    return r


def test_disk(repeats, sampler):
    """Sequential write (flushed to disk) and read, in MB/s."""
    sampler.test = "disk"
    block = os.urandom(4 * 1024 * 1024)
    n = DISK_FILE_MB // 4
    w, rd = [], []
    for _ in range(repeats):
        fd, path = tempfile.mkstemp()
        os.close(fd)
        try:
            t0 = time.perf_counter()
            with open(path, "wb") as f:
                for _ in range(n):
                    f.write(block)
                f.flush()
                os.fsync(f.fileno())
            w.append(DISK_FILE_MB / (time.perf_counter() - t0))
            t0 = time.perf_counter()
            with open(path, "rb") as f:
                while f.read(4 * 1024 * 1024):
                    pass
            rd.append(DISK_FILE_MB / (time.perf_counter() - t0))
        finally:
            os.remove(path)
    r = {"write_mb_s": summarize(w), "read_mb_s_cached": summarize(rd)}
    print(f"  disk     write {r['write_mb_s']['mean']:.0f} MB/s  read {r['read_mb_s_cached']['mean']:.0f} MB/s")
    return r


def test_sustained(seconds, sampler, window=5):
    """All cores loaded for `seconds`; throughput per window shows throttling."""
    sampler.test = "sustained"
    k = psutil.cpu_count(logical=True)
    q = Queue()
    start = time.time()
    deadline = time.perf_counter() + seconds
    procs = [Process(target=sustain_worker, args=(deadline, q)) for _ in range(k)]
    for p in procs:
        p.start()
    stamps, done = [], 0
    while done < k:
        v = q.get()
        if v is None:
            done += 1
        else:
            stamps.append(v - start)
    for p in procs:
        p.join()
    bins = int(seconds // window)
    series = [sum(1 for s in stamps if i * window <= s < (i + 1) * window) * CHUNK / window
              for i in range(bins)]
    first, last = statistics.mean(series[:2]), statistics.mean(series[-2:])
    drop = round(100 * (first - last) / first, 1) if first else None
    print(f"  sustained {seconds}s: start {first:,.0f} -> end {last:,.0f} hashes/s ({drop}% drop)")
    return {"window_s": window, "hashes_per_s": [round(x) for x in series], "drop_pct": drop}


# ---------------------------------------------------------------- system info
def run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30, shell=isinstance(cmd, str)).stdout.strip()
    except Exception:
        return ""


def system_info():
    info = {
        "os": f"{platform.system()} {platform.release()}",
        "machine": platform.machine(),
        "python": platform.python_version(),
        "cores_physical": psutil.cpu_count(logical=False),
        "cores_logical": psutil.cpu_count(logical=True),
        "ram_gb": round(psutil.virtual_memory().total / 1e9, 1),
        "cpu_model": platform.processor(),
    }
    f = psutil.cpu_freq()
    if f:
        info["cpu_max_mhz"] = f.max or f.current
    sysname = platform.system()
    if sysname == "Windows":
        ps = lambda c: run(["powershell", "-NoProfile", "-Command", c])
        info["cpu_model"] = ps("(Get-CimInstance Win32_Processor).Name") or info["cpu_model"]
        info["bios"] = ps("$b=Get-CimInstance Win32_BIOS; \"$($b.Manufacturer) $($b.SMBIOSBIOSVersion) ($($b.ReleaseDate))\"")
        info["power_plan"] = run("powercfg /getactivescheme")
        info["virtualized"] = ps("(Get-CimInstance Win32_ComputerSystem).Model")
    elif sysname == "Linux":
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"):
                info["cpu_model"] = line.split(":", 1)[1].strip()
                break
        for k, p in {"bios": "/sys/class/dmi/id/bios_version", "virtualized": "/sys/class/dmi/id/product_name"}.items():
            try:
                info[k] = open(p).read().strip()
            except OSError:
                pass
        info["cpu_governor"] = run("cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
    elif sysname == "Darwin":
        info["cpu_model"] = run(["sysctl", "-n", "machdep.cpu.brand_string"]) or info["cpu_model"]
        info["model"] = run(["sysctl", "-n", "hw.model"])
        info["firmware"] = run("system_profiler SPHardwareDataType | awk -F': ' '/Boot ROM|System Firmware/ {print $2; exit}'")
    info["drivers"] = driver_inventory(sysname)
    info["memory_modules"] = memory_inventory(sysname)
    info["fingerprint"] = fingerprint(info)
    return info


def _json(text):
    try:
        data = json.loads(text) if text else []
    except ValueError:
        return []
    return data if isinstance(data, list) else [data]


def driver_inventory(sysname):
    """Driver name/version for the device classes that affect performance."""
    if sysname == "Windows":
        cmd = ("Get-CimInstance Win32_PnPSignedDriver | Where-Object { $_.DeviceClass -in "
               "'DISPLAY','NET','SCSIADAPTER','HDC','PROCESSOR' -and $_.DriverVersion } | "
               "Select-Object DeviceClass,DeviceName,DriverVersion,"
               "@{n='DriverDate';e={if($_.DriverDate){$_.DriverDate.ToString('yyyy-MM-dd')}}} | "
               "Sort-Object DeviceClass,DeviceName | ConvertTo-Json -Compress")
        rows = _json(run(["powershell", "-NoProfile", "-Command", cmd]))
        return [{"class": r.get("DeviceClass"), "device": r.get("DeviceName"),
                 "version": r.get("DriverVersion"), "date": r.get("DriverDate")} for r in rows]
    if sysname == "Linux":
        out = [{"class": "KERNEL", "device": "linux", "version": platform.release(), "date": None}]
        for kind, base in (("NET", "/sys/class/net"), ("STORAGE", "/sys/block")):
            try:
                names = sorted(os.listdir(base))
            except OSError:
                continue
            for n in names:
                link = os.path.join(base, n, "device", "driver")
                if os.path.islink(link):
                    drv = os.path.basename(os.readlink(link))
                    ver = run(f"modinfo -F version {drv} 2>/dev/null") or platform.release()
                    out.append({"class": kind, "device": n, "version": f"{drv} {ver}", "date": None})
        return out
    if sysname == "Darwin":
        return [{"class": "OS", "device": "macOS", "version": run(["sw_vers", "-productVersion"]) + " "
                 + run(["sw_vers", "-buildVersion"]), "date": None}]
    return []


def memory_inventory(sysname):
    """Installed memory modules (slot, size, speed, part) so a RAM change shows up."""
    if sysname == "Windows":
        cmd = ("Get-CimInstance Win32_PhysicalMemory | Select-Object DeviceLocator,Capacity,Speed,"
               "ConfiguredClockSpeed,Manufacturer,PartNumber | ConvertTo-Json -Compress")
        rows = _json(run(["powershell", "-NoProfile", "-Command", cmd]))
        return [{"slot": r.get("DeviceLocator"), "gb": round(int(r.get("Capacity") or 0) / 2**30, 1),
                 "mhz": r.get("ConfiguredClockSpeed") or r.get("Speed"),
                 "part": (r.get("PartNumber") or "").strip(), "maker": r.get("Manufacturer")} for r in rows]
    if sysname == "Linux":
        txt = run("sudo -n dmidecode -t memory 2>/dev/null")
        mods, cur = [], None
        for line in txt.splitlines():
            line = line.strip()
            if line == "Memory Device":
                cur = {}
                mods.append(cur)
            elif cur is not None and ":" in line:
                k, v = (x.strip() for x in line.split(":", 1))
                key = {"Locator": "slot", "Size": "size", "Configured Memory Speed": "mhz",
                       "Part Number": "part", "Manufacturer": "maker"}.get(k)
                if key:
                    cur[key] = v
        return [m for m in mods if m.get("size") and "No Module" not in m["size"]]
    if sysname == "Darwin":
        txt = run("system_profiler SPMemoryDataType -json")
        try:
            items = json.loads(txt)["SPMemoryDataType"]
        except (ValueError, KeyError):
            return []
        out = []
        for bank in items:
            for m in bank.get("_items", [bank]):
                out.append({"slot": m.get("_name"), "size": m.get("dimm_size") or bank.get("SPMemoryDataType"),
                            "mhz": m.get("dimm_speed"), "part": m.get("dimm_part_number"),
                            "maker": m.get("dimm_manufacturer")})
        return out
    return []


def fingerprint(info):
    """Short hash of everything that should stay fixed between comparable runs:
    CPU, BIOS/firmware, power plan, drivers and memory modules."""
    keys = ("cpu_model", "cores_logical", "ram_gb", "bios", "firmware", "power_plan",
            "cpu_governor", "drivers", "memory_modules")
    blob = json.dumps({k: info.get(k) for k in keys}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", required=True, help="name for this machine/configuration")
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--sustain", type=int, default=60, help="seconds of sustained all-core load")
    ap.add_argument("--out", default="results")
    a = ap.parse_args()

    os.makedirs(a.out, exist_ok=True)
    info = system_info()
    print(f"[{a.label}] {info['cpu_model']} | {info['cores_physical']}C/{info['cores_logical']}T | {info['ram_gb']} GB | {info['os']}")
    print(f"  bios/firmware: {info.get('bios') or info.get('firmware') or '-'} | {len(info['drivers'])} drivers | "
          f"{len(info['memory_modules'])} memory modules | fingerprint {info['fingerprint']}")
    sampler = Sampler()
    sampler.start()
    t0 = time.time()
    results = {
        "cpu_scaling": test_cpu_scaling(a.repeats, sampler),
        "memory_gb_s": test_memory(a.repeats, sampler),
        "disk": test_disk(a.repeats, sampler),
        "sustained": test_sustained(a.sustain, sampler),
    }
    sampler.stop()
    sampler.join()
    record = {"label": a.label, "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "duration_s": round(time.time() - t0, 1), "repeats": a.repeats,
              "system": info, "results": results, "telemetry": sampler.samples}
    path = os.path.join(a.out, f"{a.label}.json")
    with open(path, "w") as f:
        json.dump(record, f, indent=1)
    print(f"saved {path} ({len(sampler.samples)} telemetry samples, {record['duration_s']} s)")


if __name__ == "__main__":
    sys.exit(main())
