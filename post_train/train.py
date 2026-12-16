"""Single-node LoRA entry point for medical_o1_grpo.ipynb. Import is CPU-only."""

import argparse
import json
import math
import os
import re
from pathlib import Path

GROUP_SIZE = 4


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def medical_record(row, english=False):
    question, answer = row["Question"].strip(), row["Response"].strip()
    if not question or not answer:
        raise ValueError("Empty question or answer")
    if english:
        instruction = (
            "Answer this educational question in English. Give a brief public "
            "evidence summary in <summary>...</summary>, then <answer>...</answer>."
        )
    else:
        instruction = "请简明回答医学学习题，说明信息不足之处。不要给个人开处方。"
    return {"instruction": instruction, "question": question, "target": answer}


def synthetic_rows(index):
    """Small protocol demonstrations. No user history or benchmark cases."""
    catalog = {
        "official/" + entry["name"]: entry["description"]
        for entry in index
        if entry["invocation"] == "both"
    }
    selection = (
        "选择匹配的技能，普通聊天选空列表。只输出 JSON，"
        '格式为 {"skills":["official/名称"],"conflict":false}。'
    )
    for question, name in [
        ("帮我整理下次面诊要带的材料。", "visit-preparation"),
        ("请解释一下这份体检报告的指标。", "report-analysis"),
        ("药盒上的批准文号怎么核对？", "medication-guidance"),
        ("帮我分阶段制定一个健康目标。", "health-planning"),
        ("我来复盘之前的健康计划。", "follow-up"),
        ("早上好，谢谢你。", None),
    ]:
        skills = ["official/" + name] if name else []
        if not set(skills) <= catalog.keys():
            raise ValueError("Review updated skill catalog")
        yield {
            "instruction": selection,
            "question": encode({"question": question, "candidates": catalog}),
            "target": encode({"skills": skills, "conflict": False}),
        }
    for question, field in [
        ("想记录最近的睡眠变化，但还没说持续时间。", "duration"),
        ("想制定健康计划，还没明确目标。", "goal"),
        ("有了目标，想聊聊可用的时间和限制。", "constraints"),
    ]:
        yield {
            "instruction": (
                "选择最相关的追问字段。只输出 JSON，字段 action 固定为 ask_user，"
                "question_field 从可用字段中选择，purpose 固定为 补充信息。"
            ),
            "question": encode(
                {
                    "user": question,
                    "available_questions": ["goal", "duration", "constraints"],
                }
            ),
            "target": encode(
                {"action": "ask_user", "question_field": field, "purpose": "补充信息"}
            ),
        }


def unique_fields(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("Duplicate field")
    return obj


def parse_target(text):
    obj = json.loads(text, object_pairs_hook=unique_fields)
    if not isinstance(obj, dict) or not obj:
        raise ValueError("Agent targets must be non-empty JSON objects")
    encode(obj)  # Also rejects non-finite floats accepted by json.loads.
    return obj


def agent_reward(completions, target, **kwargs):
    """Strict exact-match task for the notebook's closed JSON schemas."""
    scores = []
    for text, expected in zip(completions, target, strict=True):
        gold = parse_target(expected)
        try:
            pred = json.loads(text, object_pairs_hook=unique_fields)
            if not isinstance(pred, dict) or set(pred) != set(gold):
                scores.append(-1.0)
            elif all(encode(pred[k]) == encode(v) for k, v in gold.items()):
                scores.append(1.0)
            else:
                scores.append(0.0)
        except (ValueError, RecursionError):
            scores.append(-1.0)
    return scores


def split_answer(text):
    """Keep summary text out of both content scorers even on malformed output."""
    tags = re.findall(r"</?(?:summary|answer)>", text)
    if not tags:
        return text.strip(), 0.0
    if tags.count("<answer>") != 1 or tags.count("</answer>") != 1:
        return "", 0.0
    match = re.search(r"<answer>(.*?)</answer>", text, re.DOTALL)
    if not match or re.search(r"</?summary>", match[1]):
        return "", 0.0
    answer = match[1].strip()
    summary = re.fullmatch(
        r"\s*<summary>(.*?)</summary>\s*", text[: match.start()], re.DOTALL
    )
    valid = bool(
        answer
        and summary
        and summary[1].strip()
        and len(tags) == 4
        and not text[match.end() :].strip()
    )
    return answer, float(valid)


def combine(semantic, nll, formatted):
    """A bounded fluency proxy, exp(-mean NLL / 4) = PPL ** (-1/4)."""
    if not (0 <= semantic <= 1 and math.isfinite(nll) and nll >= 0):
        raise ValueError("Invalid reward component")
    return 0.5 * semantic + 0.4 * math.exp(-nll / 4) + 0.1 * formatted


def english_scorer(device):
    """Load reference scorers once per process, only for the English experiment."""
    import torch
    from transformers import (
        AutoModelForCausalLM,
        AutoModelForSequenceClassification,
        AutoTokenizer,
    )

    similarity_id = "cross-encoder/stsb-roberta-base"
    language_id = "microsoft/biogpt"
    pairs = AutoTokenizer.from_pretrained(similarity_id)
    similarity = (
        AutoModelForSequenceClassification.from_pretrained(similarity_id)
        .to(device)
        .eval()
    )
    tokens = AutoTokenizer.from_pretrained(language_id)
    language = AutoModelForCausalLM.from_pretrained(language_id).to(device).eval()

    @torch.inference_mode()
    def english_reward(completions, target, **kwargs):
        scores = []
        for text, ref in zip(completions, target, strict=True):
            answer, formatted = split_answer(text)
            if not answer:
                scores.append(0.0)
                continue
            ids = tokens(answer, return_tensors="pt")
            if not 2 <= ids.input_ids.size(1) <= 512:
                scores.append(0.0)
                continue
            pair = pairs(
                answer, ref, max_length=512, truncation=True, return_tensors="pt"
            )
            semantic = similarity(**pair.to(device)).logits.sigmoid().item()
            ids = ids.to(device)
            nll = language(**ids, labels=ids.input_ids).loss.item()
            scores.append(combine(semantic, nll, formatted))
        return scores

    return english_reward


def accumulation(world):
    return {1: 4, 2: 4, 3: 8, 4: 6, 5: 4, 6: 4}[world]


def batch_size(world, grpo=False):
    size = world * accumulation(world)
    if grpo and size % GROUP_SIZE:
        raise ValueError("The generation batch must contain complete GRPO groups")
    return size // GROUP_SIZE if grpo else size


def train(args):
    import torch
    from datasets import Dataset
    from peft import LoraConfig, PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer, set_seed
    from trl import GRPOConfig, GRPOTrainer, SFTConfig, SFTTrainer

    world = int(os.environ.get("WORLD_SIZE", "1"))
    local = int(os.environ.get("LOCAL_RANK", "0"))
    if not args.cpu:
        torch.cuda.set_device(local)
        if not torch.cuda.is_bf16_supported():
            raise RuntimeError("This recipe requires BF16-capable CUDA devices")
    if args.out.exists() and any(args.out.iterdir()):
        raise FileExistsError(f"Choose a fresh output directory: {args.out}")
    set_seed(3407)
    tokenizer = AutoTokenizer.from_pretrained(args.model, padding_side="left")
    # Decoder-only Qwen does not accept token_type_ids from generic fast tokenizers.
    tokenizer.model_input_names = ["input_ids", "attention_mask"]
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    grpo = args.stage.endswith("grpo")
    records = []
    with args.data.open(encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            prompt = tokenizer.apply_chat_template(
                [
                    {"role": "system", "content": row["instruction"]},
                    {"role": "user", "content": row["question"]},
                ],
                tokenize=False,
                add_generation_prompt=True,
            )
            if grpo:
                if args.stage == "agent-grpo":
                    parse_target(row["target"])
                item = {"prompt": prompt, "target": row["target"]}
            else:
                item = {
                    "prompt": prompt,
                    "completion": row["target"] + tokenizer.eos_token,
                }
            text = prompt + item.get("completion", "")
            if len(tokenizer.encode(text, add_special_tokens=False)) <= args.length:
                records.append(item)
    batch = batch_size(world)
    if len(records) < batch_size(world, grpo):
        raise ValueError(
            "Too few complete examples. Increase the sample or length budget."
        )
    print(
        f"{len(records)} complete records retained, effective batch {batch}", flush=True
    )
    model = AutoModelForCausalLM.from_pretrained(
        args.model, dtype=torch.float32 if args.cpu else torch.bfloat16
    )
    adapter = None
    if args.parent:
        model = PeftModel.from_pretrained(model, args.parent, is_trainable=True)
    else:
        adapter = LoraConfig(
            task_type="CAUSAL_LM",
            r=32,
            lora_alpha=64,
            target_modules=[
                "q_proj",
                "k_proj",
                "v_proj",
                "o_proj",
                "gate_proj",
                "up_proj",
                "down_proj",
            ],
        )
    config = dict(
        output_dir=str(args.out),
        use_cpu=args.cpu,
        bf16=not args.cpu,
        fp16=False,
        per_device_train_batch_size=1,
        gradient_accumulation_steps=accumulation(world),
        gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
        max_steps=args.steps,
        logging_steps=1,
        save_strategy="no",
        report_to="none",
        seed=3407,
        ddp_find_unused_parameters=False,
        learning_rate=5e-6 if grpo else 1e-4,
    )
    common = dict(
        model=model,
        processing_class=tokenizer,
        train_dataset=Dataset.from_list(records),
        peft_config=adapter,
    )
    if grpo:
        reward = agent_reward
        if args.stage == "english-grpo":
            reward = english_scorer("cpu" if args.cpu else f"cuda:{local}")
        trainer = GRPOTrainer(
            **common,
            reward_funcs=reward,
            args=GRPOConfig(
                **config,
                max_prompt_length=args.length,
                max_completion_length=args.generate,
                num_generations=GROUP_SIZE,
                beta=0.0,
                use_vllm=False,
                remove_unused_columns=False,
            ),
        )
    else:
        trainer = SFTTrainer(
            **common,
            args=SFTConfig(**config, max_length=args.length, completion_only_loss=True),
        )
    # Generation can re-enable checkpointing with reentrant defaults.
    trainer.model.enable_input_require_grads()
    trainer.train()
    trainer.save_model(str(args.out))
    if trainer.is_world_process_zero():
        trainer.state.save_to_json(str(args.out / "trainer_state.json"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stage", choices=["sft", "agent-grpo", "english-grpo"], required=True
    )
    parser.add_argument("--model", required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--parent", type=Path)
    parser.add_argument("--steps", type=int, default=2)
    parser.add_argument("--length", type=int, default=2048)
    parser.add_argument("--generate", type=int, default=256)
    parser.add_argument(
        "--cpu", action="store_true", help="Only for tiny local fixtures"
    )
    args = parser.parse_args()
    if min(args.steps, args.length, args.generate) <= 0:
        parser.error("steps, length and generate must be positive")
    train(args)
