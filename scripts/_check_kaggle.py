import os, sys, json
token_path = os.path.expanduser("~/.kaggle/access_token")
if os.path.exists(token_path):
    with open(token_path, "r", encoding="utf-8") as f:
        os.environ.setdefault("KAGGLE_API_TOKEN", f.read().strip())

from kaggle.api.kaggle_api_extended import KaggleApi
api = KaggleApi()
api.authenticate()

# Get status
status = api.kernels_status('celidusai/celidusai-cad-ir-fine-tune')
print("Status:", status)

# Monkey-patch open to force utf-8
import builtins
_orig_open = builtins.open
def _utf8_open(file, mode='r', *args, **kwargs):
    if 'w' in mode and 'b' not in mode and 'encoding' not in kwargs:
        kwargs['encoding'] = 'utf-8'
    return _orig_open(file, mode, *args, **kwargs)
builtins.open = _utf8_open

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
out_dir = os.path.join(ROOT, 'kaggle_output')
os.makedirs(out_dir, exist_ok=True)

try:
    api.kernels_output('celidusai/celidusai-cad-ir-fine-tune', path=out_dir)
    print("Log downloaded!")
except Exception as e:
    print("Download error:", e)

builtins.open = _orig_open

# Read and print
log_file = os.path.join(out_dir, 'celidusai-cad-ir-fine-tune.log')
if os.path.exists(log_file):
    with open(log_file, 'r', encoding='utf-8', errors='replace') as f:
        log = f.read()
    print("\nLast 2000 chars of log:")
    print(log[-2000:])
else:
    print("No log file found")
