"""LoRA fine-tune of Rory's agent model, meant for a rented GPU (RunPod, Colab, Kaggle), not this PC.

Not run here: written to the Unsloth API as documented for Qwen3/Qwen3.5/Gemma; check it on the first cloud run.

On the GPU machine:
    pip install unsloth trl datasets
    python unsloth_train.py --base unsloth/Qwen3.5-4B --data train.jsonl --eval eval.jsonl --out rory-lora

Then copy rory-lora/adapter.gguf back here and run:
    ollama create rory-agent -f Modelfile      (from Modelfile.tmpl: FROM the same base in Ollama + ADAPTER)
    python3 -m voicepilot.bench.steam --model rory-agent && python3 -m voicepilot.bench.audio --model rory-agent
    python3 -m voicepilot.train.evaluate --model rory-agent
Keep it only if it beats the base model on all three (the gate in the plan).

Choices, and why:
  * LoRA r=16, alpha=32 on every linear layer of the language model; vision layers frozen (the data has no
    images, and the screen agent must keep the base model's eyes).
  * lr 1e-4, 2 epochs, cosine: small data (a few thousand rows) overfits fast; the eval split shows it.
  * Loss only on the assistant's answer (train_on_responses_only): the prompts are long tool lists and
    context, and learning to reproduce them would waste the adapter's capacity.
  * bf16 weights (no 4-bit): a 4B model fits easily on a 24 GB card and 4-bit training costs accuracy.
  * Export the adapter alone as GGUF, so Ollama keeps the base model (and its vision projector) and only
    adds the LoRA on top; a merged GGUF export is the fallback if Ollama rejects the adapter.
"""

from __future__ import annotations

import argparse
import json

# Chat-template markers for train_on_responses_only, by model family.
MARKERS = {
    "qwen": ("<|im_start|>user\n", "<|im_start|>assistant\n"),
    "gemma": ("<start_of_turn>user\n", "<start_of_turn>model\n"),
}


def load_rows(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="Hugging Face id of the base model, e.g. unsloth/Qwen3.5-4B")
    ap.add_argument("--data", required=True)
    ap.add_argument("--eval", default=None)
    ap.add_argument("--out", default="rory-lora")
    ap.add_argument("--max-len", type=int, default=8192)
    ap.add_argument("--epochs", type=float, default=2)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--merged-gguf", action="store_true", help="also export a merged Q4_K_M GGUF")
    args = ap.parse_args()

    from datasets import Dataset
    from trl import SFTConfig, SFTTrainer
    from unsloth import FastModel
    from unsloth.chat_templates import train_on_responses_only

    model, tokenizer = FastModel.from_pretrained(model_name=args.base, max_seq_length=args.max_len,
                                                 load_in_4bit=False, full_finetuning=False)
    model = FastModel.get_peft_model(
        model, r=args.rank, lora_alpha=2 * args.rank, lora_dropout=0.05, bias="none",
        finetune_vision_layers=False, finetune_language_layers=True,
        finetune_attention_modules=True, finetune_mlp_modules=True,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        use_gradient_checkpointing="unsloth", random_state=7)

    def to_text(row: dict) -> dict:
        text = tokenizer.apply_chat_template(row["messages"], tools=row.get("tools") or None, tokenize=False,
                                             add_generation_prompt=False)
        return {"text": text}

    def dataset(path: str):
        rows = load_rows(path)
        texts = [to_text(r) for r in rows]  # rows differ in shape (tools / no tools): template them first
        return Dataset.from_list(texts)

    train = dataset(args.data)
    evals = dataset(args.eval) if args.eval else None
    trainer = SFTTrainer(
        model=model, tokenizer=tokenizer, train_dataset=train, eval_dataset=evals,
        args=SFTConfig(dataset_text_field="text", max_seq_length=args.max_len, per_device_train_batch_size=2,
                       gradient_accumulation_steps=4, num_train_epochs=args.epochs, learning_rate=args.lr,
                       lr_scheduler_type="cosine", warmup_ratio=0.05, weight_decay=0.01, logging_steps=10,
                       eval_strategy="epoch" if evals is not None else "no", save_strategy="epoch",
                       bf16=True, optim="adamw_8bit", output_dir=args.out + "-checkpoints", report_to="none",
                       seed=7))
    family = "gemma" if "gemma" in args.base.lower() else "qwen"
    trainer = train_on_responses_only(trainer, instruction_part=MARKERS[family][0], response_part=MARKERS[family][1])
    trainer.train()
    model.save_pretrained(args.out)        # safetensors LoRA adapter
    tokenizer.save_pretrained(args.out)
    print(f"adapter saved in {args.out}; convert it for Ollama with llama.cpp:\n"
          f"  python convert_lora_to_gguf.py --base <base HF dir> --outfile {args.out}/adapter.gguf {args.out}")
    if args.merged_gguf:
        model.save_pretrained_gguf(args.out + "-gguf", tokenizer, quantization_method="q4_k_m")


if __name__ == "__main__":
    main()
