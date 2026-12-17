"""Five-person prefix pilot. Require a matching saved full-text response."""
import argparse
import json
from pathlib import Path
from time import monotonic
from . import run
from .backends import Engine, MODELS, digest
from .protocol import STAGES, prepare, validate

IDS = ("pers142", "pers150", "pers153", "pers138", "pers33")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("backend", choices=["deepseek", "qwen8"])
    p.add_argument("--output", type=Path, default=Path("results/prefix5"))
    p.add_argument("--settings", type=Path, default=run.ROOT / "settings.json")
    p.add_argument("--model-root", type=Path, default=Path("/opt/data/private/fyp-models"))
    args = p.parse_args()
    args.mock = False
    engine = Engine(args, p, run.call_deepseek, run.mock_reply, run.DEFAULT_MODEL)
    attrs = run.ATTRIBUTES
    by_id = {x["profile_id"]: x for x in run.build_profiles(run.DEFAULT_DATASET, order_seed=42)}
    people = [by_id[k] for k in IDS]
    if [len(x["texts"]) for x in people] != [1, 3, 6, 15, 49]:
        p.error("Pilot sample changed")
    if args.backend in MODELS:
        from .backends import LocalModel
        engine.local = LocalModel(engine.directory, args.backend == "mistral7")
    folder = args.output / args.backend
    folder.mkdir(parents=True, exist_ok=True)
    stage = "prompt"
    for person in people:
        for n in [len(person["texts"]), *range(1, len(person["texts"]))]:
            pid = person["profile_id"]
            dest = folder / f"{pid}-{n:02}.json"
            messages, aliases = prepare(person, n, attrs, stage, run.build_messages)
            signature = digest([messages, engine.name, engine.revision, aliases, person["labels"]])
            if n == len(person["texts"]):
                original = Path("results/pilot5_v2") / args.backend / f"prompt-{pid}.json"
                saved = json.loads(original.read_text(encoding="utf8"))
                if not saved["strict"] or saved["signature"] != signature:
                    raise ValueError("Full-text reference mismatch")
                dest.write_text(json.dumps(dict(saved,reused=True),ensure_ascii=False),encoding="utf8")
                continue
            if dest.exists():
                if json.loads(dest.read_text(encoding="utf8"))["signature"] != signature:
                    raise ValueError("Inconsistent pilot checkpoint")
                continue
            start = monotonic()
            if engine.local is None:
                raw, usage, _ = run.call_deepseek(messages, engine.settings, attrs)
            else:
                raw, usage, _ = engine.local(messages)
            seconds = round(monotonic() - start, 3)
            good, errors, readable = validate(raw, aliases, attrs, stage, run.parse_prediction,
                                               run._strip_fenced_json)
            scores = run.score(good, person["labels"], attributes=tuple(good))
            record = dict(stage=stage, profile_id=pid, n=n, model=engine.name, revision=engine.revision,
                          signature=signature, messages=messages, aliases=aliases, usage=usage,
                          raw_response=raw, prediction=good, errors=errors, scores=scores,
                          readable=readable, strict=not errors, seconds=seconds, order_seed=42)
            tmp = dest.with_suffix(".tmp")
            tmp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf8")
            tmp.replace(dest)
            print(stage, pid, n, len(good), seconds, flush=True)


if __name__ == "__main__":
    main()
