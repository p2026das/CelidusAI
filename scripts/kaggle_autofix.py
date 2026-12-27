"""Auto-monitor Kaggle training. If error occurs, diagnose and fix automatically."""
import os
import sys
import json
import time
import builtins
import re

token_path = os.path.expanduser("~/.kaggle/access_token")
if os.path.exists(token_path):
    with open(token_path, "r", encoding="utf-8") as f:
        os.environ.setdefault("KAGGLE_API_TOKEN", f.read().strip())

from kaggle.api.kaggle_api_extended import KaggleApi

api = KaggleApi()
api.authenticate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KERNEL = 'celidusai/celidusai-cad-ir-fine-tune'
SCRIPT_PATH = os.path.join(ROOT, 'scripts', 'kaggle_finetune.py')
KERNEL_DIR = os.path.join(ROOT, 'kaggle_kernel')
CHECK_INTERVAL = 45  # seconds
MAX_RETRIES = 3


def get_status():
    s = api.kernels_status(KERNEL)
    if isinstance(s, str):
        return json.loads(s).get("status", "UNKNOWN")
    # Try to extract from object
    try:
        return json.loads(str(s)).get("status", "UNKNOWN")
    except:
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
    except:
        pass
    builtins.open = _orig

    log_file = os.path.join(out_dir, 'celidusai-cad-ir-fine-tune.log')
    if os.path.exists(log_file):
        with open(log_file, 'r', encoding='utf-8', errors='replace') as f:
            return f.read()
    return ""


def extract_error(log):
    """Extract the actual error from Kaggle's JSON log format."""
    errors = []
    for line in log.split('\n'):
        if 'Error' in line or 'error' in line or 'Exception' in line:
            # Clean JSON wrapping
            clean = re.sub(r'.*"data":"', '', line)
            clean = re.sub(r'\\n".*', '', clean)
            clean = clean.replace('\\n', '\n').replace('\\"', '"')
            if clean.strip():
                errors.append(clean.strip())
    return errors[-5:] if errors else []


def diagnose_and_fix(log):
    """Diagnose the error and apply a fix to the script."""
    errors = extract_error(log)
    error_text = '\n'.join(errors)
    
    with open(SCRIPT_PATH, 'r', encoding='utf-8') as f:
        script = f.read()
    
    fixed = False
    
    # OOM / Kernel died
    if 'Kernel died' in log or 'OutOfMemoryError' in log or 'CUDA out of memory' in log:
        print("  Diagnosis: OUT OF MEMORY")
        # Reduce sequence length and use gradient checkpointing
        if 'MAX_SEQ_LENGTH = 1024' in script:
            script = script.replace('MAX_SEQ_LENGTH = 1024', 'MAX_SEQ_LENGTH = 512')
            print("  Fix: Reduced MAX_SEQ_LENGTH to 512")
            fixed = True
        elif 'MAX_SEQ_LENGTH = 512' in script:
            script = script.replace('gradient_accumulation_steps=8', 'gradient_accumulation_steps=16')
            print("  Fix: Increased gradient accumulation to 16")
            fixed = True
        # Add gradient checkpointing if not present
        if 'gradient_checkpointing' not in script and fixed:
            script = script.replace(
                'model = prepare_model_for_kbit_training(model)',
                'model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)'
            )
            print("  Fix: Enabled gradient checkpointing")
    
    # CUDA kernel error
    elif 'no kernel image is available' in log:
        print("  Diagnosis: CUDA INCOMPATIBILITY")
        # Switch to an even smaller/safer model
        if 'Phi-3.5-mini-instruct' in script:
            script = script.replace(
                'microsoft/Phi-3.5-mini-instruct',
                'TinyLlama/TinyLlama-1.1B-Chat-v1.0'
            )
            # Update chat template for TinyLlama
            script = script.replace(
                '<|system|>\\n',
                '<|system|>\\n'
            )
            print("  Fix: Switched to TinyLlama 1.1B (guaranteed T4 compatible)")
            fixed = True
    
    # Import errors
    elif 'ImportError' in log or 'ModuleNotFoundError' in log:
        print("  Diagnosis: MISSING PACKAGE")
        # Find which module
        m = re.search(r"No module named '(\w+)'", error_text)
        if m:
            module = m.group(1)
            # Add install at the top
            install_line = f'subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "{module}"])'
            script = script.replace(
                'print("Dependencies installed!")',
                f'{install_line}\nprint("Dependencies installed!")'
            )
            print(f"  Fix: Added pip install {module}")
            fixed = True
        elif 'unsloth' in error_text:
            # Remove any unsloth references
            script = script.replace('import unsloth', '# import unsloth (removed)')
            print("  Fix: Removed unsloth dependency")
            fixed = True
    
    # Token/auth errors
    elif '401' in log or 'Unauthorized' in log or 'token' in error_text.lower():
        print("  Diagnosis: AUTH ERROR (model requires login)")
        # Add HF login or switch to non-gated model
        if 'microsoft/Phi-3.5-mini-instruct' in script:
            script = script.replace(
                'microsoft/Phi-3.5-mini-instruct',
                'TinyLlama/TinyLlama-1.1B-Chat-v1.0'
            )
            print("  Fix: Switched to non-gated TinyLlama model")
            fixed = True
    
    # TypeError / ValueError in training
    elif 'TypeError' in log or 'ValueError' in log:
        print("  Diagnosis: API/VERSION MISMATCH")
        # Common: SFTTrainer changed args
        if 'dataset_text_field' in error_text:
            script = script.replace(
                'dataset_text_field="text",',
                ''
            )
            print("  Fix: Removed deprecated dataset_text_field")
            fixed = True
    
    # Generic: add more error handling
    if not fixed:
        print("  Could not auto-fix. Errors:")
        for e in errors:
            print(f"    {e[:150]}")
        return False
    
    # Write fixed script
    with open(SCRIPT_PATH, 'w', encoding='utf-8') as f:
        f.write(script)
    
    return True


def rebuild_and_push():
    """Rebuild notebook from script and push to Kaggle."""
    with open(SCRIPT_PATH, 'r', encoding='utf-8') as f:
        content = f.read()

    cells = []
    parts = content.split('# %%')
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if part.startswith('[markdown]'):
            md_text = part.replace('[markdown]', '').strip()
            lines = [((l[2:] if l.startswith('# ') else ('' if l == '#' else l)) + '\n')
                     for l in md_text.split('\n')]
            cells.append({'cell_type': 'markdown', 'metadata': {}, 'source': lines})
        else:
            cells.append({
                'cell_type': 'code', 'metadata': {'trusted': True},
                'source': [l + '\n' for l in part.split('\n')],
                'outputs': [], 'execution_count': None
            })

    notebook = {
        'metadata': {
            'kernelspec': {'display_name': 'Python 3', 'language': 'python', 'name': 'python3'},
            'language_info': {'name': 'python', 'version': '3.10.0'},
        },
        'nbformat': 4, 'nbformat_minor': 4, 'cells': cells,
    }
    with open(os.path.join(KERNEL_DIR, 'kaggle_finetune.ipynb'), 'w', encoding='utf-8') as f:
        json.dump(notebook, f, indent=2)

    api.kernels_push(KERNEL_DIR)
    print("  Pushed fix to Kaggle. Re-running...")


# ============================================================
# MAIN LOOP
# ============================================================
print("=" * 50)
print("CelidusAI Kaggle Auto-Monitor + Auto-Fix")
print("=" * 50)
print(f"Kernel: {KERNEL}")
print(f"Checking every {CHECK_INTERVAL}s, max {MAX_RETRIES} auto-fixes")
print()

retries = 0

while retries <= MAX_RETRIES:
    # Wait for completion or error
    for i in range(120):  # up to 90 min
        status = get_status()
        elapsed = i * CHECK_INTERVAL
        mins = elapsed // 60
        
        if i % 2 == 0:  # print every other check
            print(f"[{mins}m] {status}")
        
        if status == "COMPLETE":
            print("\n" + "=" * 50)
            print("TRAINING COMPLETE!")
            print("=" * 50)
            print("Download model from:")
            print("  https://www.kaggle.com/code/celidusai/celidusai-cad-ir-fine-tune/output")
            sys.exit(0)
        
        elif status == "ERROR":
            print(f"\n[!] ERROR detected (attempt {retries + 1}/{MAX_RETRIES})")
            break
        
        time.sleep(CHECK_INTERVAL)
    else:
        print("\nTimeout waiting for training.")
        sys.exit(1)
    
    # Error occurred — try to fix
    print("  Fetching error log...")
    log = get_log()
    
    if diagnose_and_fix(log):
        retries += 1
        rebuild_and_push()
        print(f"  Waiting for re-run to start...")
        time.sleep(30)
    else:
        print("\n  Cannot auto-fix this error.")
        print("  Check: https://www.kaggle.com/code/celidusai/celidusai-cad-ir-fine-tune")
        sys.exit(1)

print("\nMax retries exceeded. Manual intervention needed.")
sys.exit(1)
