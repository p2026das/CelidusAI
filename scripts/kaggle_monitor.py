"""Auto-monitor Kaggle training. If error detected, read log, fix, and re-push."""
import os
import sys
import json
import time
import builtins

# Auth via ~/.kaggle/access_token (KAGGLE_API_TOKEN); no hardcoded secrets.
from kaggle.api.kaggle_api_extended import KaggleApi

api = KaggleApi()
api.authenticate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KERNEL = 'celidusai/celidusai-cad-ir-fine-tune'
CHECK_INTERVAL = 60  # seconds between checks
MAX_CHECKS = 90  # ~90 minutes max wait


def get_status():
    s = api.kernels_status(KERNEL)
    # s is a string like '{"status": "RUNNING", ...}'
    if isinstance(s, str):
        return json.loads(s).get("status", "UNKNOWN")
    return str(s)


def get_log():
    """Download log with utf-8 patch."""
    _orig = builtins.open
    def _utf8_open(file, mode='r', *args, **kwargs):
        if 'w' in mode and 'b' not in mode and 'encoding' not in kwargs:
            kwargs['encoding'] = 'utf-8'
        return _orig(file, mode, *args, **kwargs)
    builtins.open = _utf8_open

    out_dir = os.path.join(ROOT, 'kaggle_output')
    os.makedirs(out_dir, exist_ok=True)
    try:
        api.kernels_output(KERNEL, path=out_dir)
    except Exception:
        pass
    builtins.open = _orig

    log_file = os.path.join(out_dir, 'celidusai-cad-ir-fine-tune.log')
    if os.path.exists(log_file):
        with open(log_file, 'r', encoding='utf-8', errors='replace') as f:
            return f.read()
    return ""


print("Monitoring Kaggle training...")
print(f"Kernel: {KERNEL}")
print(f"Checking every {CHECK_INTERVAL}s")
print()

for i in range(MAX_CHECKS):
    status = get_status()
    elapsed = i * CHECK_INTERVAL
    mins = elapsed // 60
    print(f"[{mins}m] Status: {status}")

    if status == "COMPLETE":
        print("\n" + "=" * 50)
        print("TRAINING COMPLETE!")
        print("=" * 50)
        print("Download your model from:")
        print("  https://www.kaggle.com/code/celidusai/celidusai-cad-ir-fine-tune/output")
        break

    elif status == "ERROR":
        print("\nERROR detected! Fetching log...")
        log = get_log()
        # Extract last error
        error_lines = [l for l in log.split('\n') if 'Error' in l or 'error' in l]
        last_errors = error_lines[-5:] if error_lines else ["Unknown error"]
        print("Last errors:")
        for e in last_errors:
            print(f"  {e[:200]}")
        print("\nWill NOT auto-fix (needs manual review).")
        print("Check full log: %s" % os.path.join(
            ROOT, "kaggle_output", "celidusai-cad-ir-fine-tune.log"))
        break

    elif status == "CANCELREQUESTED" or status == "CANCEL":
        print("\nTraining was cancelled.")
        break

    time.sleep(CHECK_INTERVAL)
else:
    print("\nTimeout — training took too long. Check Kaggle manually.")
