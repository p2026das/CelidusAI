# -*- coding: utf-8 -*-
"""CelidusAI CAD fine-tuning (QLoRA) — runnable scaffold.

Fine-tunes a causal code LLM on the verified_combined SFT files using
HuggingFace transformers + PEFT (4-bit QLoRA). This file is intentionally
framework-complete (not a stub); it requires the [training] extras and a CUDA
GPU to actually run:

    pip install -e ".[training]"
    python scripts/format_training_data.py
    python scripts/train_cad.py --config scripts/train_config.json

It will NOT run on this CPU-only box; it is provided so training is a single
command once a GPU host is available. The data is 100% ground-truth-verified
(see data/verified_combined), so overfitting to fabricated geometry is
impossible by construction.
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def load_config(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def pick_sft_file(cfg, data_dir):
    lib = cfg.get("library", "all")
    if lib == "build123d":
        return os.path.join(data_dir, "sft_build123d.jsonl")
    if lib == "freecad":
        return os.path.join(data_dir, "sft_freecad.jsonl")
    return os.path.join(data_dir, "sft_all.jsonl")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(ROOT, "scripts",
                                                      "train_config.json"))
    args = ap.parse_args()
    cfg = load_config(args.config)

    # ---- dependency check (clear error off-GPU / before install) ----------
    try:
        import torch
        from datasets import load_dataset
        from transformers import (AutoModelForCausalLM, AutoTokenizer,
                                  TrainingArguments, Trainer)
        from peft import LoraConfig, get_peft_model
    except ImportError as e:
        sys.exit("Missing training deps. Run: pip install -e \".[training]\"\n"
                 "ImportError: %s" % e)

    if not torch.cuda.is_available():
        sys.exit("CUDA GPU required for QLoRA training; this host has none. "
                 "Run on a GPU machine.")

    base_model = cfg["base_model"]
    data_dir = cfg.get("data_dir", os.path.join(ROOT, "data",
                                                "verified_combined"))
    sft_file = pick_sft_file(cfg, data_dir)
    print("Base model : %s" % base_model)
    print("SFT data   : %s" % sft_file)

    tokenizer = AutoTokenizer.from_pretrained(base_model, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    quant_config = None
    if cfg.get("quantization") == "4bit":
        from transformers import BitsAndBytesConfig
        quant_config = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16,
            bnb_4bit_use_double_quant=True)

    model = AutoModelForCausalLM.from_pretrained(
        base_model, quantization_config=quant_config,
        torch_dtype=torch.bfloat16, device_map="auto",
        trust_remote_code=True)

    lora_r = int(cfg.get("lora_r", 16))
    lora_alpha = int(cfg.get("lora_alpha", 32))
    lora_dropout = float(cfg.get("lora_dropout", 0.05))
    model = get_peft_model(model, LoraConfig(
        r=lora_r, lora_alpha=lora_alpha, lora_dropout=lora_dropout,
        target_modules=cfg.get("target_modules", "all-linear"),
        bias="none", task_type="CAUSAL_LM"))
    model.print_trainable_parameters()

    max_len = int(cfg.get("max_seq_length", 2048))

    def tokenize(example):
        text = tokenizer.apply_chat_template(
            example["messages"], tokenize=False,
            add_generation_prompt=False)
        tok = tokenizer(text, truncation=True, max_length=max_len,
                        padding="max_length")
        tok["labels"] = tok["input_ids"].copy()
        return tok

    ds = load_dataset("json", data_files={"train": sft_file}, split="train")
    ds = ds.map(tokenize, remove_columns=["messages"])

    training_args = TrainingArguments(
        output_dir=cfg.get("output_dir", os.path.join(ROOT, "models",
                                                       "celidusai-cad-lora")),
        per_device_train_batch_size=int(cfg.get("per_device_train_batch_size",
                                                 1)),
        gradient_accumulation_steps=int(cfg.get("gradient_accumulation_steps",
                                                 4)),
        learning_rate=float(cfg.get("learning_rate", 2e-4)),
        num_train_epochs=int(cfg.get("num_train_epochs", 3)),
        logging_steps=1, save_strategy="epoch", fp16=False, bf16=True,
        report_to="none", optim="paged_adamw_8bit",
    )

    trainer = Trainer(model=model, args=training_args, train_dataset=ds,
                      tokenizer=tokenizer)
    trainer.train()
    trainer.save_model()
    print("Saved adapter to %s" % training_args.output_dir)


if __name__ == "__main__":
    main()
