import subprocess, sys, time, json, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KERNEL = "celidusai/celidusai-cad-ir-fine-tune"
OUT_DIR = os.path.join(ROOT, "kaggle_output")
STATUS_FILE = os.path.join(OUT_DIR, "watch_status.txt")
INTERVAL = 60
MAX_MINUTES = int(sys.argv[1]) if len(sys.argv) > 1 else 120

os.makedirs(OUT_DIR, exist_ok=True)
sys.stdout.reconfigure(line_buffering=True)


def log(msg):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    with open(STATUS_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def run(args):
    r = subprocess.run(args, capture_output=True, text=True, timeout=300,
                       env={**os.environ, "PYTHONUTF8": "1",
                            "PYTHONIOENCODING": "utf-8"})
    return (r.stdout or "") + (r.stderr or "")


t0 = time.time()
checks = 0
log("watcher started (budget %d min)" % MAX_MINUTES)
while (time.time() - t0) < MAX_MINUTES * 60:
    checks += 1
    out = run(["kaggle", "kernels", "status", KERNEL])
    elapsed = int((time.time() - t0) // 60)
    log("[%dm] %s" % (elapsed, out.strip()))

    if "COMPLETE" in out:
        log("TRAINING COMPLETE - fetching output...")
        log(run(["kaggle", "kernels", "output", KERNEL, "-p", OUT_DIR])
            [:2000])
        log("DONE: COMPLETE")
        sys.exit(0)
    if "ERROR" in out or "CANCEL" in out:
        log("KERNEL STOPPED - fetching log...")
        log(run(["kaggle", "kernels", "output", KERNEL, "-p", OUT_DIR])
            [:2000])
        log("DONE: STOPPED")
        sys.exit(1)
    time.sleep(INTERVAL)

log("DONE: WATCHER TIMEOUT (kernel may still be running)")
sys.exit(2)
