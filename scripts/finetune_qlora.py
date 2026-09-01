# -*- coding: utf-8 -*-
"""
CelidusAI — QLoRA fine-tuning script for Mistral 7B / Llama 3 8B
================================================================

Trains a local model on the exported CelidusAI build sequences so you
get a purpose-built CAD tool-calling model that doesn't depend on any
external API (Claude, GPT, etc.).

Requirements:
    pip install torch unsloth transformers datasets peft trl bitsandbytes

Hardware:
    - Minimum: 1x GPU with 8 GB VRAM (RTX 3060/4060)
    - Recommended: 1x GPU with 16+ GB VRAM (RTX 3090/4080/A100)
    - Training time: ~30-60 min on a 16 GB GPU with 1,423 examples

Usage:
    # Default: fine-tune Mistral 7B
    python scripts/finetune_qlora.py

    # Fine-tune Llama 3 8B instead
    python scripts/finetune_qlora.py --base-model meta-llama/Meta-Llama-3-8B-Instruct

    # Custom training data
    python scripts/finetune_qlora.py --data path/to/training_data.jsonl

    # Export to GGUF for Ollama after training
    python scripts/finetune_qlora.py --export-gguf

Output:
    ./celidusai-model/           — LoRA adapter weights
    ./celidusai-model-merged/    — Full merged model (for Ollama)
    ./celidusai-model.gguf       — Quantized GGUF (if --export-gguf)

After training, serve with Ollama:
    ollama create celidusai -f Modelfile
    python -m src.celidusai_server --provider local
"""

import argparse
import json
import os
import sys


def check_dependencies():
    """Check that required packages are installed."""
    missing = []
    for pkg in ["torch", "unsloth", "transformers", "datasets", "peft", "trl"]:
        try:
            __import__(pkg)
        except ImportError:
            missing.append(pkg)
    if missing:
        print("Missing packages: %s" % ", ".join(missing))
        print("\nInstall with:")
        print("  pip install torch unsloth transformers datasets peft trl bitsandbytes")
        print("\nFor unsloth (fastest QLoRA training):")
        print("  pip install \"unsloth[colab-new] @ git+https://github.com/unslothai/unsloth.git\"")
        sys.exit(1)


def load_dataset(data_path):
    """Load the JSONL training data into HuggingFace Dataset format."""
    from datasets import Dataset

    examples = []
    with open(data_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            messages = obj.get("messages", [])
            if len(messages) >= 3:
                examples.append({
                    "system": messages[0]["content"],
                    "user": messages[1]["content"],
                    "assistant": messages[2]["content"],
                })

    print("Loaded %d training examples from %s" % (len(examples), data_path))
    return Dataset.from_list(examples)


def format_chatml(example):
    """Format a single example into ChatML template for training."""
    text = (
        "<|im_start|>system\n" + example["system"] + "<|im_end|>\n"
        "<|im_start|>user\n" + example["user"] + "<|im_end|>\n"
        "<|im_start|>assistant\n" + example["assistant"] + "<|im_end|>"
    )
    return {"text": text}


def format_llama3(example):
    """Format for Llama 3 Instruct chat template."""
    text = (
        "<|begin_of_text|><|start_header_id|>system<|end_header_id|>\n\n"
        + example["system"] + "<|eot_id|>"
        "<|start_header_id|>user<|end_header_id|>\n\n"
        + example["user"] + "<|eot_id|>"
        "<|start_header_id|>assistant<|end_header_id|>\n\n"
        + example["assistant"] + "<|eot_id|>"
    )
    return {"text": text}


def train(base_model, data_path, output_dir, epochs, batch_size, lr,
          max_seq_length, export_gguf):
    """Run QLoRA fine-tuning."""
    check_dependencies()

    from unsloth import FastLanguageModel
    from trl import SFTTrainer
    from transformers import TrainingArguments
    import torch

    print("=" * 60)
    print("CelidusAI QLoRA Fine-Tuning")
    print("=" * 60)
    print("Base model:   %s" % base_model)
    print("Training data: %s" % data_path)
    print("Output:       %s" % output_dir)
    print("Epochs:       %d" % epochs)
    print("Batch size:   %d" % batch_size)
    print("Learning rate: %s" % lr)
    print("Max seq len:  %d" % max_seq_length)
    print("=" * 60)

    # Load base model with 4-bit quantization
    print("\n[1/5] Loading base model (4-bit quantized)...")
    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=base_model,
        max_seq_length=max_seq_length,
        dtype=None,  # auto-detect (float16 for most GPUs)
        load_in_4bit=True,
        # token = "hf_...",  # uncomment if you need HuggingFace auth
    )

    # Add LoRA adapters
    print("[2/5] Adding LoRA adapters...")
    model = FastLanguageModel.get_peft_model(
        model,
        r=64,  # LoRA rank — higher = more capacity, more VRAM
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                        "gate_proj", "up_proj", "down_proj"],
        lora_alpha=32,
        lora_dropout=0.05,
        bias="none",
        use_gradient_checkpointing="unsloth",  # saves 60% VRAM
        random_state=42,
    )

    # Print trainable parameters
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model.parameters())
    print("  Trainable parameters: %d / %d (%.2f%%)" % (
        trainable, total, 100 * trainable / total))

    # Load and format dataset
    print("[3/5] Loading training data...")
    dataset = load_dataset(data_path)

    # Choose formatter based on model type
    is_llama3 = "llama-3" in base_model.lower() or "llama3" in base_model.lower()
    formatter = format_llama3 if is_llama3 else format_chatml
    dataset = dataset.map(formatter)
    print("  Format: %s" % ("Llama 3" if is_llama3 else "ChatML"))

    # Set up trainer
    print("[4/5] Training...")
    trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        train_dataset=dataset,
        dataset_text_field="text",
        max_seq_length=max_seq_length,
        dataset_num_proc=2,
        packing=True,  # pack short examples together for efficiency
        args=TrainingArguments(
            per_device_train_batch_size=batch_size,
            gradient_accumulation_steps=4,
            warmup_steps=10,
            num_train_epochs=epochs,
            learning_rate=lr,
            fp16=not torch.cuda.is_bf16_supported(),
            bf16=torch.cuda.is_bf16_supported(),
            logging_steps=10,
            optim="adamw_8bit",
            weight_decay=0.01,
            lr_scheduler_type="cosine",
            seed=42,
            output_dir=output_dir,
            save_strategy="epoch",
            report_to="none",
        ),
    )

    # Show GPU memory before training
    if torch.cuda.is_available():
        mem = torch.cuda.max_memory_allocated() / 1024**3
        print("  GPU memory used (before training): %.1f GB" % mem)

    # Train
    stats = trainer.train()
    print("\n  Training complete!")
    print("  Loss: %.4f" % stats.training_loss)
    if torch.cuda.is_available():
        mem = torch.cuda.max_memory_allocated() / 1024**3
        print("  Peak GPU memory: %.1f GB" % mem)

    # Save LoRA adapter
    print("\n[5/5] Saving model...")
    model.save_pretrained(output_dir)
    tokenizer.save_pretrained(output_dir)
    print("  LoRA adapter saved to: %s" % output_dir)

    # Merge and save full model (for Ollama)
    merged_dir = output_dir + "-merged"
    print("  Merging LoRA into base model...")
    model.save_pretrained_merged(merged_dir, tokenizer, save_method="merged_16bit")
    print("  Full model saved to: %s" % merged_dir)

    # Export to GGUF for Ollama
    if export_gguf:
        gguf_path = output_dir + ".gguf"
        print("  Exporting to GGUF (Q4_K_M quantization)...")
        model.save_pretrained_gguf(
            gguf_path.replace(".gguf", ""),
            tokenizer,
            quantization_method="q4_k_m",
        )
        print("  GGUF saved to: %s" % gguf_path)

        # Create Ollama Modelfile
        modelfile_path = os.path.join(os.path.dirname(output_dir), "Modelfile")
        _write_modelfile(modelfile_path, gguf_path, is_llama3)
        print("  Modelfile saved to: %s" % modelfile_path)
        print("\n  To register with Ollama:")
        print("    ollama create celidusai -f %s" % modelfile_path)
        print("    python -m src.celidusai_server --provider local")
    else:
        print("\n  To export GGUF for Ollama later:")
        print("    python scripts/finetune_qlora.py --export-gguf --skip-train")
        print("    ollama create celidusai -f Modelfile")

    print("\nDone! Your CelidusAI model is ready.")


def _write_modelfile(path, gguf_path, is_llama3):
    """Write an Ollama Modelfile for serving the fine-tuned model."""
    if is_llama3:
        template = '''FROM {gguf}

TEMPLATE """<|begin_of_text|><|start_header_id|>system<|end_header_id|>

{{{{ .System }}}}<|eot_id|><|start_header_id|>user<|end_header_id|>

{{{{ .Prompt }}}}<|eot_id|><|start_header_id|>assistant<|end_header_id|>

"""

PARAMETER stop "<|eot_id|>"
PARAMETER temperature 0.1
PARAMETER num_predict 2048

SYSTEM """You are CelidusAI, a CAD copilot that converts plain-English descriptions into FreeCAD tool-call sequences. You MUST produce a complete plan that creates solid 3D geometry with real volume. Respond ONLY with a JSON array of tool calls. Dimensions in millimetres."""
'''
    else:
        template = '''FROM {gguf}

TEMPLATE """<|im_start|>system
{{{{ .System }}}}<|im_end|>
<|im_start|>user
{{{{ .Prompt }}}}<|im_end|>
<|im_start|>assistant
"""

PARAMETER stop "<|im_end|>"
PARAMETER temperature 0.1
PARAMETER num_predict 2048

SYSTEM """You are CelidusAI, a CAD copilot that converts plain-English descriptions into FreeCAD tool-call sequences. You MUST produce a complete plan that creates solid 3D geometry with real volume. Respond ONLY with a JSON array of tool calls. Dimensions in millimetres."""
'''

    with open(path, "w", encoding="utf-8") as f:
        f.write(template.format(gguf=os.path.abspath(gguf_path)))


def main():
    parser = argparse.ArgumentParser(
        description="Fine-tune a local model for CelidusAI CAD generation")
    parser.add_argument("--base-model", default="unsloth/mistral-7b-instruct-v0.3-bnb-4bit",
                        help="HuggingFace model ID (default: Mistral 7B Instruct)")
    parser.add_argument("--data", default="training_data.jsonl",
                        help="Training data JSONL path")
    parser.add_argument("--output", default="./celidusai-model",
                        help="Output directory for the trained model")
    parser.add_argument("--epochs", type=int, default=3,
                        help="Number of training epochs (default: 3)")
    parser.add_argument("--batch-size", type=int, default=2,
                        help="Per-device batch size (default: 2)")
    parser.add_argument("--lr", type=float, default=2e-4,
                        help="Learning rate (default: 2e-4)")
    parser.add_argument("--max-seq-length", type=int, default=4096,
                        help="Max sequence length (default: 4096)")
    parser.add_argument("--export-gguf", action="store_true",
                        help="Export to GGUF format for Ollama")
    parser.add_argument("--skip-train", action="store_true",
                        help="Skip training, only export (use with --export-gguf)")
    args = parser.parse_args()

    if not os.path.exists(args.data):
        print("Training data not found: %s" % args.data)
        print("Run first: python scripts/export_training_data.py")
        sys.exit(1)

    if args.skip_train:
        print("Skipping training — loading from %s" % args.output)
        check_dependencies()
        from unsloth import FastLanguageModel
        model, tokenizer = FastLanguageModel.from_pretrained(
            model_name=args.output,
            max_seq_length=args.max_seq_length,
            load_in_4bit=True,
        )
        gguf_path = args.output + ".gguf"
        is_llama3 = "llama-3" in args.base_model.lower()
        model.save_pretrained_gguf(
            gguf_path.replace(".gguf", ""),
            tokenizer,
            quantization_method="q4_k_m",
        )
        modelfile_path = "Modelfile"
        _write_modelfile(modelfile_path, gguf_path, is_llama3)
        print("GGUF exported. Run: ollama create celidusai -f Modelfile")
    else:
        train(args.base_model, args.data, args.output, args.epochs,
              args.batch_size, args.lr, args.max_seq_length, args.export_gguf)


if __name__ == "__main__":
    main()
