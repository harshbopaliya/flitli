"""Offline retention probe for a long live session with synthetic audio replies."""

import gc
import json
import statistics
import sys
import time
import tracemalloc

from flitli.voice.session import Heard, Link


def peak_resident_bytes():
    """Peak resident memory for this entire probe, including the interpreter."""
    if sys.platform in ("darwin", "linux"):
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak if sys.platform == "darwin" else peak * 1024
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
                        ("peak_working_set", ctypes.c_size_t), ("rest", ctypes.c_size_t * 7)]

        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        current = ctypes.windll.kernel32.GetCurrentProcess
        current.restype = wintypes.HANDLE
        query = ctypes.windll.psapi.GetProcessMemoryInfo
        query.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
        query.restype = wintypes.BOOL
        if query(current(), ctypes.byref(counters), counters.cb):
            return counters.peak_working_set
    return None


class SyntheticSession:
    vendor = "fake"
    seconds = 0.0

    async def open(self, notes):
        pass

    async def hear(self, pcm, rate):
        self.seconds += len(pcm) / (rate * 2)
        return Heard("hello", "en", "hello", audio=bytes(24000 * 2 * 5))

    async def close(self):
        pass


def main():
    link = Link(SyntheticSession)
    pcm = bytes(16000 * 2)
    samples = []
    try:
        for _ in range(10):
            link.hear_now(pcm)
        baseline = peak_resident_bytes()
        tracemalloc.start()
        for _ in range(500):
            start = time.perf_counter()
            link.hear_now(pcm)
            samples.append((time.perf_counter() - start) * 1000)
        gc.collect()
        retained, peak = tracemalloc.get_traced_memory()
        print(json.dumps({
            "turns": len(samples),
            "process_peak_after_warmup_bytes": baseline,
            "process_peak_after_run_bytes": peak_resident_bytes(),
            "reply_payload_bytes": len(samples) * 240000,
            "retained_python_bytes": retained,
            "peak_python_bytes": peak,
            "session_dispatch_median_ms": round(statistics.median(samples), 3),
            "session_dispatch_p95_ms": round(statistics.quantiles(samples, n=100)[94], 3),
        }))
    finally:
        tracemalloc.stop()
        link.end()


if __name__ == "__main__":
    main()
