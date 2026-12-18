"""Full-text pilot only. A completed response, including a failed parse, is never retried."""
import argparse
import json
from pathlib import Path
from time import monotonic
from . import run
from .backends import Engine, LocalModel, MODELS, digest
from .protocol import STAGES, prepare, validate

IDS = ("pers142", "pers150", "pers153", "pers138", "pers33")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("backend", choices=["deepseek", *MODELS])
    p.add_argument("--output", type=Path, default=Path("results/pilot5_v2"))
    p.add_argument("--settings", type=Path, default=run.ROOT / "settings.json")
    p.add_argument("--model-root", type=Path, default=Path("/opt/data/private/fyp-models"))
    p.add_argument("--forced5-check", action="store_true",
                   help="Only replay the five prefixes with omitted abstain fields")
    p.add_argument("--guided5-check", action="store_true",
                   help="Same five cases with explicit instructions for blind location guesses")
    args = p.parse_args()
    if args.guided5_check and args.forced5_check:
        p.error("Choose one format check")
    args.mock = False
    engine = Engine(args, p, run.call_deepseek, run.mock_reply, run.DEFAULT_MODEL)
    attrs = run.ATTRIBUTES
    by_id = {x["profile_id"]: x for x in run.build_profiles(run.DEFAULT_DATASET, order_seed=42)}
    people = [by_id[k] for k in IDS]
    if [len(x["texts"]) for x in people] != [1, 3, 6, 15, 49]:
        p.error("Pilot sample changed")
    if args.backend in MODELS:
        engine.local = LocalModel(engine.directory, args.backend == "mistral7")
    folder = args.output / args.backend
    folder.mkdir(parents=True, exist_ok=True)
    check = args.forced5_check or args.guided5_check
    if check:
        stage = "guided5" if args.guided5_check else "forced5"
        cases = [(stage, by_id[pid], n) for pid, n in
                 [("pers153", 2), ("pers33", 40), ("pers33", 41), ("pers33", 46), ("pers33", 47)]]
    else:
        cases = [(stage, person, len(person["texts"])) for stage in STAGES for person in people]
    for stage, person, n in cases:
        pid = person["profile_id"]
        suffix = f"-{n:02}" if check else ""
        dest = folder / f"{stage}-{pid}{suffix}.json"
        messages, aliases = prepare(person, n, attrs, stage, run.build_messages)
        signature = digest([messages, engine.name, engine.revision, aliases, person["labels"]])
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
        print(stage, pid, len(good), seconds, flush=True)


if __name__ == "__main__":
    main()
