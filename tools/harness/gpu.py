"""Samples GPU utilization with nvidia-smi while a job runs."""
import subprocess
import threading
import time

QUERY = ['nvidia-smi', '--query-gpu=utilization.gpu',
         '--format=csv,noheader,nounits']
# Below this a sample counts as idle; nvidia-smi reports a few percent of
# noise on an otherwise idle device.
BUSY_PCT = 5


def query_util():
    """Current GPU utilisation percent, or None if nvidia-smi is unavailable."""
    try:
        out = subprocess.run(QUERY, capture_output=True, text=True,
                             timeout=10).stdout
        return int(out.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


class GpuSampler:

    def __init__(self, interval=2.0, out_path=None):
        self.interval = interval
        self.out_path = out_path
        self.samples = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._t0 = None
    def start(self):
        self._t0 = time.time()
        if self.out_path:
            with open(self.out_path, 'w') as f:
                f.write('t_s,util_pct\n')
        self._thread.start()

    def _loop(self):
        while not self._stop.is_set():
            self._sample()
            self._stop.wait(self.interval)

    def _sample(self):
        pct = query_util()
        if pct is None:
            return
        t = time.time() - self._t0
        self.samples.append(pct)
        if self.out_path:
            with open(self.out_path, 'a') as f:
                f.write(f'{t:.1f},{pct}\n')

    def stop(self):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=self.interval + 10)
        return self.summary()

    def summary(self):
        n = len(self.samples)
        if not n:
            return {'gpu_samples': 0, 'gpu_busy_frac': None,
                    'gpu_peak_pct': None}
        busy = sum(1 for p in self.samples if p >= BUSY_PCT)
        return {'gpu_samples': n, 'gpu_busy_frac': round(busy / n, 3),
                'gpu_peak_pct': max(self.samples)}
