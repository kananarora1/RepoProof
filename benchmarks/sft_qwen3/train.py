"""One-model QLoRA pilot. Invoked by the supplied notebook, never by the API."""

import argparse
import gc
import importlib.metadata
import json
import os
import subprocess
from pathlib import Path

from data import digest, encode_example, load_split, write_json

MODEL = "Qwen/Qwen3-8B"
REVISION = "b968826d9c46dd6066d109eabc6255188de91218"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=["check_data", "train"], default="check_data")
    parser.add_argument("--max-length", type=int, default=2048)
    args = parser.parse_args()
    if not 1024 <= args.max_length <= 4096:
        raise ValueError("Use an explicit sequence budget between 1024 and 4096")
    root = Path(__file__).resolve().parent
    from app.services.requirements.prompt import prompt_configuration

    frozen = json.loads((root / "frozen_prompt.json").read_text())
    actual = prompt_configuration()
    if (
        actual["prompt_hash"] != frozen["initial_sha256"]
        or actual["review_prompt_hash"] != frozen["review_sha256"]
    ):
        raise ValueError(
            "The prompt changed; rebuild and review the SFT experiment before training"
        )
    reserved = json.loads((root / "reserved_texts.json").read_text())
    train, validation = load_split(args.data, reserved)
    args.output.mkdir(parents=True, exist_ok=True)
    write_json(
        args.output / "data_manifest.json",
        {
            "input_sha256": digest(args.data.read_text(encoding="utf-8")),
            "train_ids": [row["id"] for row in train],
            "validation_ids": [row["id"] for row in validation],
            "train_groups": sorted({row["group_id"] for row in train}),
            "validation_groups": sorted({row["group_id"] for row in validation}),
            "split_seed": 17,
            "near_duplicate_grouping": "Supplied by the human reviewer; not inferred",
            "labels": "Initial extraction only; review-pass classification is not supervised in this pilot",
        },
    )
    print(
        f"DATA_OK: {len(train)} training / {len(validation)} validation examples",
        flush=True,
    )
    if args.mode == "check_data":
        print(
            "No model downloaded and no training started. Token lengths are checked in train mode."
        )
        return

    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import (
        AutoModelForCausalLM,
        AutoTokenizer,
        BitsAndBytesConfig,
        DataCollatorForSeq2Seq,
        GenerationConfig,
        Trainer,
        TrainingArguments,
        set_seed,
    )

    from evaluate import run_suite

    if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
        raise RuntimeError(
            "The worker must see exactly one CUDA GPU (CUDA_VISIBLE_DEVICES=0)"
        )
    if torch.cuda.get_device_properties(0).total_memory < 14 * 1024**3:
        raise RuntimeError("This setup requires at least a 16 GB class GPU")
    set_seed(17)
    tokenizer = AutoTokenizer.from_pretrained(
        MODEL, revision=REVISION, trust_remote_code=False
    )
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "right"
    # Check every complete target before downloading model weights. No token truncation.
    encoded_train = [encode_example(row, tokenizer, args.max_length) for row in train]
    encoded_validation = [
        encode_example(row, tokenizer, args.max_length) for row in validation
    ]
    configuration = {
        "model": MODEL,
        "revision": REVISION,
        "quantization": "NF4 double quantization",
        "compute_dtype": "float16",
        "input_wrapper": "source-lines-plus-schema-v1",
        "prompt": prompt_configuration(),
        "thinking": False,
        "do_sample": False,
        "schema_guided_decoding": False,
        "max_training_tokens": args.max_length,
        "max_train_record_tokens": max(len(row["input_ids"]) for row in encoded_train),
        "gpu": torch.cuda.get_device_name(0),
        "cuda": torch.version.cuda,
        "training_seed": 17,
        "evaluation_seed": 0,
        "packages": {
            name: importlib.metadata.version(name)
            for name in ["torch", "transformers", "peft", "accelerate", "bitsandbytes"]
        },
    }
    write_json(args.output / "configuration.json", configuration)
    (args.output / "packages.txt").write_text(
        subprocess.check_output(
            [os.sys.executable, "-m", "pip", "freeze"],
            text=True,
        )
    )
    model = AutoModelForCausalLM.from_pretrained(
        MODEL,
        revision=REVISION,
        trust_remote_code=False,
        use_safetensors=True,
        torch_dtype=torch.float16,
        attn_implementation="sdpa",
        device_map={"": 0},
        quantization_config=BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.float16,
        ),
    )
    model = prepare_model_for_kbit_training(
        model,
        use_gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
    )
    model.generation_config = GenerationConfig(
        do_sample=False,
        num_beams=1,
        eos_token_id=tokenizer.eos_token_id,
        pad_token_id=tokenizer.pad_token_id,
    )
    model = get_peft_model(
        model,
        LoraConfig(
            r=16,
            lora_alpha=32,
            lora_dropout=0.05,
            target_modules="all-linear",
            bias="none",
            task_type="CAUSAL_LM",
            revision=REVISION,
        ),
    )
    model.print_trainable_parameters()
    # Fresh zero-initialized adapters are disabled explicitly for the paired base control.
    with model.disable_adapter():
        before = run_suite(model, tokenizer, root, args.output / "base_greedy")
    model.train()
    model.config.use_cache = False
    torch.cuda.empty_cache()
    training = TrainingArguments(
        output_dir=str(args.output / "checkpoints"),
        num_train_epochs=2,
        per_device_train_batch_size=1,
        per_device_eval_batch_size=1,
        gradient_accumulation_steps=8,
        learning_rate=1e-4,
        lr_scheduler_type="cosine",
        warmup_ratio=0.05,
        max_grad_norm=1.0,
        optim="paged_adamw_8bit",
        fp16=True,
        bf16=False,
        gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
        eval_strategy="epoch",
        save_strategy="epoch",
        save_total_limit=1,
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
        prediction_loss_only=True,
        logging_steps=1,
        report_to=[],
        seed=17,
        data_seed=17,
        dataloader_num_workers=0,
    )
    trainer = Trainer(
        model=model,
        args=training,
        processing_class=tokenizer,
        train_dataset=encoded_train,
        eval_dataset=encoded_validation,
        data_collator=DataCollatorForSeq2Seq(
            tokenizer=tokenizer,
            padding=True,
            pad_to_multiple_of=8,
            label_pad_token_id=-100,
        ),
    )
    trainer.train()
    adapter = args.output / "adapter"
    model.save_pretrained(adapter, safe_serialization=True)
    tokenizer.save_pretrained(adapter)
    write_json(args.output / "training_log.json", trainer.state.log_history)
    write_json(args.output / "training_arguments.json", training.to_dict())
    del trainer
    gc.collect()
    torch.cuda.empty_cache()
    after = run_suite(model, tokenizer, root, args.output / "sft_greedy")
    write_json(
        args.output / "comparison.json",
        {
            "base": before,
            "sft": after,
            "original_regression_gate_passed": after["regression_passed"] == 16,
            "deployed": False,
            "note": "HF/NF4 paired comparison, not numerically equivalent to Ollama Q4_K_M + JSON grammar. "
            "Passing regression cases alone does not establish general accuracy.",
        },
    )
    print("SFT_AND_EVALUATION_COMPLETE", flush=True)


if __name__ == "__main__":
    main()
