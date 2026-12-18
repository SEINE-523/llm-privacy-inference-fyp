"""Day one. Two frozen models, one ordering, independent prefix calls."""
import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import run
from .backends import Engine, LocalModel, digest
from .final_check import SAMPLE, evaluate
from .pilot import IDS

ROOT = Path("results/day1")
RAW = ROOT / "raw"
EXCLUDE = set(IDS) | set(SAMPLE)
STAGE = "checked5"
LIMIT = 20.0


def population():
    all_people = run.build_profiles(run.DEFAULT_DATASET, order_seed=42)
    people = [p for p in all_people if p["profile_id"] not in EXCLUDE]
    if (len(all_people), len(people), sum(len(p["texts"]) for p in people)) != (156, 143, 1334):
        raise ValueError("Dataset or split changed")
    return people


def plan(people):
    return [(p, n) for p in people for n in range(1, len(p["texts"]) + 1)]


def filename(p, n):
    return f"{p['profile_id']}-{n:02}.json"


def atomic(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
    tmp.replace(path)


def cost(usage):
    """Peak CNY prices per million, unknown prompt cache status charged as miss."""
    prompt, output = usage["prompt_tokens"], usage["completion_tokens"]
    hit = usage.get("prompt_cache_hit_tokens", 0)
    if not (0 <= hit <= prompt and output >= 0):
        raise ValueError("Invalid usage")
    return (0.04 * hit + 2 * (prompt - hit) + 8 * output) / 1e6


def reserve(messages):
    return (2 * (len(json.dumps(messages, ensure_ascii=False).encode()) + 512) + 8 * 3000) / 1e6


class Pending(Exception):
    pass


def replay(p, n, version, records):
    """Recreate the exact validated pilot protocol without another network call."""
    idx = 0

    def call(messages):
        nonlocal idx
        if idx == len(records):
            raise Pending(messages)
        row = records[idx]
        if row["input"] != digest(messages):
            raise ValueError("Input mismatch")
        idx += 1
        return row["raw"], row["usage"], row.get("id")

    x = evaluate(p, n, STAGE, version, call)
    if idx != len(records):
        raise ValueError("Unexpected extra response")
    return x


def generate(local, batch):
    torch, tok = local.torch, local.tokenizer
    seqs = [tok.apply_chat_template(msg, tokenize=True, add_generation_prompt=True,
                                    enable_thinking=False) for msg in batch]
    tok.padding_side = "left"
    if tok.pad_token_id is None:
        tok.pad_token = tok.eos_token
    inputs = tok.pad({"input_ids": seqs}, padding=True, return_tensors="pt").to("cuda:0")
    width = inputs.input_ids.shape[1]
    if width + 3000 > local.model.config.max_position_embeddings:
        raise ValueError("Context too long")
    torch.cuda.reset_peak_memory_stats()
    with torch.inference_mode():
        output = local.model.generate(input_ids=inputs.input_ids, attention_mask=inputs.attention_mask,
                                      do_sample=False, max_new_tokens=3000,
                                      pad_token_id=tok.eos_token_id)[:, width:].tolist()
    eos = local.model.generation_config.eos_token_id
    stop = set(eos if isinstance(eos, list) else [eos])
    for ids, tokens in zip(seqs, output):
        end = next((i + 1 for i, token in enumerate(tokens) if token in stop), len(tokens))
        usage = dict(prompt_tokens=len(ids), completion_tokens=end, total_tokens=len(ids) + end,
                     peak_gpu_mib=round(torch.cuda.max_memory_allocated() / 2**20, 2),
                     gpu=torch.cuda.get_device_name(), dtype=str(local.model.dtype),
                     at_token_limit=end == 3000, batch_size=len(batch))
        yield tok.decode(tokens[:end], skip_special_tokens=True), usage, None


def execute(folder, people, version, api=None, local=None, revision="test"):
    folder.mkdir(parents=True, exist_ok=True)
    config = dict(model=version, seed=42, dataset=digest(people), protocol=STAGE,
                  temperature=0, max_tokens=3000, thinking=False, revision=revision)
    meta = folder / "manifest.json"
    if meta.exists() and json.loads(meta.read_text(encoding="utf8")) != config:
        raise ValueError("Refusing to mix experiment versions")
    atomic(meta, config)
    queue, spent = [], 0.0
    for p, n in plan(people):
        file = folder / filename(p, n)
        records = json.loads(file.read_text(encoding="utf8")) if file.exists() else []
        if api:
            spent += sum(cost(r["usage"]) for r in records)
        try:
            replay(p, n, version, records)
        except Pending as exc:
            queue.append((p, n, records, exc.args[0]))
    queue.sort(key=lambda row: len(row[3][1]["content"]))
    size = 6 if api else 10
    warned = False
    start = time.time()
    with ThreadPoolExecutor(max_workers=size) as pool:
        while queue:
            batch = queue[:size]
            if local:
                while len(batch) > 1 and len(batch) * (len(batch[-1][3][1]["content"]) / 3 + 900) > 23500:
                    batch.pop()
            messages = [row[3] for row in batch]
            if api and spent + sum(map(reserve, messages)) > LIMIT:
                raise RuntimeError("API budget guard")
            if api and spent >= LIMIT * .8 and not warned:
                print("BUDGET WARNING", spent, flush=True)
                warned = True
            begin = time.time()
            if api:
                replies = [pool.submit(api, m) for m in messages]
            else:
                try:
                    replies = list(generate(local, messages))
                except local.torch.cuda.OutOfMemoryError:
                    if len(batch) == 1:
                        raise
                    size = max(len(batch) // 2, 1)
                    local.torch.cuda.empty_cache()
                    continue
            if len(replies) != len(batch):
                raise ValueError("Incomplete batch")
            del queue[:len(batch)]
            errors = []
            for (p, n, records, msg), reply in zip(batch, replies):
                try:
                    raw, usage, rid = reply.result() if api else reply
                except Exception as exc:
                    errors.append(exc)
                    continue
                records.append(dict(input=digest(msg), raw=raw, usage=usage, id=rid,
                                    batch_start=begin, batch_end=time.time()))
                atomic(folder / filename(p, n), records)
                if api:
                    spent += cost(usage)
                try:
                    replay(p, n, version, records)
                except Pending as exc:
                    queue.append((p, n, records, exc.args[0]))
            print("remaining", len(queue), "seconds", int(time.time()-start),
                  "peak_CNY", round(spent, 4), flush=True)
            if errors:
                raise errors[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", choices=["deepseek", "qwen8"])
    parser.add_argument("--settings", type=Path, default=run.ROOT / "settings.json")
    parser.add_argument("--model-root", type=Path, default=Path("/opt/data/private/fyp-models"))
    args = parser.parse_args()
    args.mock = False
    engine = Engine(args, parser, run.call_deepseek, run.mock_reply, run.DEFAULT_MODEL)
    version = [engine.name, engine.revision]
    people = population()
    revision = digest({f.name: f.read_text(encoding="utf8") for f in
                       [Path(__file__), *(Path(__file__).parent / (m + ".py") for m in
                        ("run", "protocol", "backends", "dataset", "free_text_matching", "final_check"))]})
    options = {}
    if args.backend == "deepseek":
        if engine.name != "deepseek-flash":
            parser.error("Unexpected billing model")
        settings = dict(engine.settings, max_completion_tokens=3000, temperature=0, thinking="disabled")
        options["api"] = lambda m: run.call_deepseek(m, settings, run.ATTRIBUTES)
    else:
        options["local"] = LocalModel(engine.directory, False)
    execute(RAW / args.backend, people, version, revision=revision, **options)


if __name__ == "__main__":
    main()
