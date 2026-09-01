# %% [markdown]
# # CelidusAI — Fine-tune Phi-3.5 Mini on the VERIFIED CAD-IR dataset
#
# Dataset: `celidusai/celidusai-cad-ir-training` (415 examples, 100% executed +
# geometry-validated in headless FreeCAD 1.1.1, 0 errors).
#
# Fixes vs the previous kernel (which died with "Kernel died" / OOM):
#   - loads the model in **4-bit** (bitsandbytes) instead of fp16 (~2.5 GB VRAM)
#   - `MAX_SEQ_LENGTH = 4096` (old 1024 truncated ~59% of examples)
#   - examples longer than the context are skipped, never truncated
#     (training on cut JSON teaches broken outputs)
#   - LoRA r=32 (less VRAM than r=64)
#   - adapter-only save by default (the fp16 merge step was an OOM risk)
#
# **Runtime:** Kaggle GPU x2 (T4 x2 or P100, free tier)
# **Model:** microsoft/Phi-3.5-mini-instruct (4-bit QLoRA)

# %%
import subprocess, sys
# torch 2.5.1 supports sm_60 (P100) through sm_90 — works on every Kaggle GPU
subprocess.check_call([sys.executable, "-m", "pip", "install", "-q",
    "torch==2.5.1", "torchvision==0.20.1", "torchaudio==2.5.1",
    "--index-url", "https://download.pytorch.org/whl/cu121"])
subprocess.check_call([sys.executable, "-m", "pip", "install", "-q",
    "transformers==4.46.3", "peft==0.13.2", "trl==0.12.2",
    "accelerate==1.1.1", "datasets", "bitsandbytes>=0.43.3"])
import importlib, torch
for m in ("torch", "transformers", "peft", "trl", "accelerate"):
    importlib.invalidate_caches()
print("Dependencies installed!")
print(f"  torch {torch.__version__} (cuda {torch.version.cuda})")

# %%
import torch

if not torch.cuda.is_available():
    raise SystemExit("ERROR: No GPU detected! Enable GPU in notebook settings.")

cap = torch.cuda.get_device_capability(0)
name = torch.cuda.get_device_name(0)
print(f"GPU: {name} (compute capability sm_{cap[0]}{cap[1]})")
if cap[0] < 6:
    raise SystemExit(f"ERROR: GPU too old (sm_{cap[0]}{cap[1]}).")
print("GPU OK.")

# %% [markdown]
# ## Load training data (verified dataset only)

# %%
import os
import json

DATA_PATHS = [
    "/kaggle/input/celidusai-cad-ir-training/celidusai_ir_training.jsonl",
    "/kaggle/input/celidusai-training/celidusai_ir_training.jsonl",
    "/kaggle/input/training-data/celidusai_ir_training.jsonl",
]
TRAINING_DATA = None
for p in DATA_PATHS:
    if os.path.exists(p):
        TRAINING_DATA = p
        break
if TRAINING_DATA is None:
    for root, dirs, files in os.walk("/kaggle/input"):
        for f in files:
            if f == "celidusai_ir_training.jsonl":
                TRAINING_DATA = os.path.join(root, f)
                break
        if TRAINING_DATA:
            break
if TRAINING_DATA is None:
    raise FileNotFoundError(
        "Training data not found! Add the dataset "
        "'celidusai/celidusai-cad-ir-training' via Add Input.")

print(f"Training data: {TRAINING_DATA}")
with open(TRAINING_DATA, encoding="utf-8") as f:
    lines = [l for l in f.readlines() if l.strip()]
print(f"Examples in file: {len(lines)}")

# %% [markdown]
# ## Load model (4-bit)

# %%
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

BASE_MODEL = "microsoft/Phi-3.5-mini-instruct"
MAX_SEQ_LENGTH = 4096
EPOCHS = 12
LEARNING_RATE = 2e-4

print(f"Loading {BASE_MODEL} in 4-bit...")
tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL, trust_remote_code=True)
tokenizer.pad_token = tokenizer.eos_token
tokenizer.padding_side = "right"

bnb = BitsAndBytesConfig(
    load_in_4bit=True,
    bnb_4bit_quant_type="nf4",
    bnb_4bit_compute_dtype=torch.float16,
    bnb_4bit_use_double_quant=True,
)
model = AutoModelForCausalLM.from_pretrained(
    BASE_MODEL,
    quantization_config=bnb,
    device_map="auto",
    trust_remote_code=True,
)
model.config.use_cache = False
print("Model loaded!")
print(f"GPU memory: {torch.cuda.max_memory_allocated()/1024**3:.2f} GB")

# %% [markdown]
# ## LoRA adapters

# %%
from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training

model = prepare_model_for_kbit_training(model)
lora_config = LoraConfig(
    r=32,
    lora_alpha=16,
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                    "gate_proj", "up_proj", "down_proj"],
    lora_dropout=0.05,
    bias="none",
    task_type="CAUSAL_LM",
)
model = get_peft_model(model, lora_config)
model.enable_input_require_grads()

trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
total = sum(p.numel() for p in model.parameters())
print(f"Trainable: {trainable:,} / {total:,} ({100*trainable/total:.2f}%)")

# %% [markdown]
# ## Prepare dataset — skip examples that do not fit the context
# Truncating would teach the model to emit incomplete JSON, so over-long
# examples are skipped (they remain in the dataset for future long-context
# training).

# %%
from datasets import Dataset

examples = []
skipped_long = 0
for line in lines:
    obj = json.loads(line)
    msgs = obj.get("messages", [])
    if len(msgs) < 3:
        continue
    text = (
        "<|system|>\n" + msgs[0]["content"] + "<|end|>\n"
        "<|user|>\n" + msgs[1]["content"] + "<|end|>\n"
        "<|assistant|>\n" + msgs[2]["content"] + "<|end|>"
    )
    if len(tokenizer.encode(text)) > MAX_SEQ_LENGTH:
        skipped_long += 1
        continue
    examples.append({"text": text})

dataset = Dataset.from_list(examples)
print(f"Training examples: {len(dataset)} "
      f"(skipped {skipped_long} longer than {MAX_SEQ_LENGTH} tokens)")
print(f"Sample (first 200 chars): {dataset[0]['text'][:200]}...")

# %% [markdown]
# ## Train

# %%
from trl import SFTTrainer
from transformers import TrainingArguments

OUTPUT_DIR = "/kaggle/working/celidusai-model"

training_args = TrainingArguments(
    output_dir=OUTPUT_DIR,
    per_device_train_batch_size=1,
    gradient_accumulation_steps=4,
    warmup_ratio=0.05,
    num_train_epochs=EPOCHS,
    learning_rate=LEARNING_RATE,
    fp16=True,
    logging_steps=5,
    optim="adamw_8bit",
    weight_decay=0.01,
    lr_scheduler_type="cosine",
    seed=42,
    save_strategy="epoch",
    save_total_limit=2,
    report_to="none",
    max_grad_norm=0.3,
    gradient_checkpointing=True,
)

trainer = SFTTrainer(
    model=model,
    tokenizer=tokenizer,
    train_dataset=dataset,
    dataset_text_field="text",
    max_seq_length=MAX_SEQ_LENGTH,
    packing=True,
    args=training_args,
)

print("Starting training...")
print(f"  Epochs: {EPOCHS}, seq len: {MAX_SEQ_LENGTH}")
stats = trainer.train()
print(f"\nTraining complete!  Loss: {stats.training_loss:.4f}")
print(f"GPU peak: {torch.cuda.max_memory_allocated()/1024**3:.1f} GB")

# %% [markdown]
# ## Test inference (uses the exact system prompt from the training data)

# %%
model.eval()
SYSTEM_PROMPT = json.loads(lines[0])["messages"][0]["content"]
test_prompts = [
    "Create a 100 x 50 x 15 mm mounting plate with four 6 mm holes at the corners",
    "Create a cylinder 40 mm diameter and 80 mm long",
    "Create a 60 x 60 x 10 mm base plate with a centered 20 mm hole",
]
valid_json = 0
for prompt in test_prompts:
    input_text = (
        "<|system|>\n" + SYSTEM_PROMPT + "<|end|>\n"
        "<|user|>\n" + prompt + "<|end|>\n<|assistant|>\n"
    )
    inputs = tokenizer(input_text, return_tensors="pt").to("cuda")
    with torch.no_grad():
        outputs = model.generate(
            **inputs, max_new_tokens=1024, temperature=0.1, do_sample=True)
    response = tokenizer.decode(
        outputs[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True)
    response = response.strip()
    print(f"\nPrompt: {prompt}\nResponse: {response[:300]}")
    try:
        ir = json.loads(response)
        valid_json += 1
        print(f"  VALID JSON - {len(ir.get('operations', []))} operations")
    except json.JSONDecodeError:
        start = response.find("{")
        try:
            ir = json.loads(response[start:response.rfind("}") + 1])
            valid_json += 1
            print(f"  VALID JSON (extracted) - "
                  f"{len(ir.get('operations', []))} operations")
        except Exception:
            print("  Not valid JSON yet")
print(f"\nValid JSON: {valid_json}/{len(test_prompts)}")

# %% [markdown]
# ## Save LoRA adapter (merge later, off-notebook, to avoid OOM)

# %%
ADAPTER_DIR = "/kaggle/working/celidusai-lora"
model.save_pretrained(ADAPTER_DIR)
tokenizer.save_pretrained(ADAPTER_DIR)
print(f"LoRA adapter saved to: {ADAPTER_DIR}")

import os
size = sum(os.path.getsize(os.path.join(ADAPTER_DIR, f))
           for f in os.listdir(ADAPTER_DIR)
           if os.path.isfile(os.path.join(ADAPTER_DIR, f))) / 1024**2
print(f"Adapter size: {size:.1f} MB")

# %%
print("\n" + "=" * 60)
print("TRAINING COMPLETE!")
print("=" * 60)
print(f"Final loss: {stats.training_loss:.4f}")
print(f"Model: {BASE_MODEL} (4-bit QLoRA)")
print(f"Training examples: {len(dataset)} (of 415 verified; "
      f"{skipped_long} too long for {MAX_SEQ_LENGTH}-token context)")
print("\nDownload celidusai-lora/ from the notebook output.")
print("Merge locally with: peft merge / scripts/finetune_qlora.py --export-gguf")
