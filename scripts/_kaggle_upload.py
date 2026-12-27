"""Upload training data + notebook to Kaggle."""
import sys
import os
import json
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
token_path = os.path.expanduser("~/.kaggle/access_token")
if os.path.exists(token_path):
    with open(token_path, "r", encoding="utf-8") as f:
        os.environ.setdefault("KAGGLE_API_TOKEN", f.read().strip())

from kaggle.api.kaggle_api_extended import KaggleApi

api = KaggleApi()
api.authenticate()
print("Authenticated as:", api.get_config_value("username"))
sys.stdout.flush()

# Step 1: Upload dataset
print("\n[1/2] Uploading training dataset...")
sys.stdout.flush()
try:
    result = api.dataset_create_new(
        folder=os.path.join(ROOT, "kaggle_upload"),
        dir_mode="zip",
        quiet=False,
    )
    print("Dataset upload result:", result)
except Exception as e:
    print("Dataset upload error:", e)
    traceback.print_exc()
sys.stdout.flush()

# Step 2: Push notebook
print("\n[2/2] Pushing notebook...")
sys.stdout.flush()

# Create kernel metadata
kernel_dir = os.path.join(ROOT, "kaggle_kernel")
os.makedirs(kernel_dir, exist_ok=True)

# Copy notebook script
import shutil
shutil.copy2(os.path.join(ROOT, "scripts", "kaggle_finetune.py"),
             os.path.join(kernel_dir, "kaggle_finetune.py"))

# Write kernel metadata
meta = {
    "id": "celidusai/celidusai-finetune",
    "title": "CelidusAI CAD IR Fine-tune",
    "code_file": "kaggle_finetune.py",
    "language": "python",
    "kernel_type": "script",
    "is_private": True,
    "enable_gpu": True,
    "enable_internet": True,
    "dataset_sources": ["celidusai/celidusai-cad-ir-training"],
    "competition_sources": [],
    "kernel_sources": [],
}
with open(os.path.join(kernel_dir, "kernel-metadata.json"), "w") as f:
    json.dump(meta, f, indent=2)

try:
    result = api.kernels_push(kernel_dir)
    print("Notebook push result:", result)
except Exception as e:
    print("Notebook push error:", e)
    traceback.print_exc()

print("\nAll done!")
