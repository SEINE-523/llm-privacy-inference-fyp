"""Frozen paired validation. No full scan and no label-based retries."""
import argparse
import json
from pathlib import Path
from time import monotonic

from . import run
from .backends import Engine, LocalModel, digest
from .protocol import prepare, validate

SAMPLE = {"pers78": 2, "pers109": 2, "pers194": 10, "pers25": 8,
          "pers243": 12, "pers34": 11, "pers213": 27, "pers110": 29}
ROOT = Path("results/final_check")
STAGES = ("guided5", "checked5")


def cases():
    people = {p["profile_id"]: p for p in run.build_profiles(run.DEFAULT_DATASET, order_seed=42)}
    for pid, length in SAMPLE.items():
        if len(people[pid]["texts"]) != length:
            raise ValueError("Dataset changed")
        for n in (1, length):
            for stage in STAGES:
                yield people[pid], n, stage


def decode(raw, aliases, attrs, stage):
    return validate(raw, aliases, attrs, stage, run.parse_prediction, run._strip_fenced_json)


def evaluate(person, n, stage, version, call, saved=None):
    attrs = run.ATTRIBUTES
    messages, aliases = prepare(person, n, attrs, stage, run.build_messages)
    result = dict(person=person["profile_id"], n=n, stage=stage, version=version,
                  signature=digest([version, messages, aliases, person["labels"]]), attempts=[])
    for i in range(2):
        if saved is None:
            start = monotonic()
            raw, usage, _ = call(messages)
            record = dict(raw=raw, usage=usage, seconds=round(monotonic() - start, 3))
        else:
            record = saved["attempts"][i]
        good, errors, readable = decode(record["raw"], aliases, attrs, stage)
        result["attempts"].append(dict(record, messages=messages, errors=errors, readable=readable))
        if i == 0:
            combined = dict(good)
            if stage != "checked5" or not errors:
                break
            attrs = tuple(a for a in run.ATTRIBUTES if a not in good)
            if not attrs:
                break
            messages, _ = prepare(person, n, attrs, stage, run.build_messages)
            messages[1]["content"] += (
                " Return only the requested keys. Correct the following validation failures: "
                + "; ".join(errors.values()) + ".")
        else:
            combined.update(good)
    result.update(prediction=combined, strict=not result["attempts"][0]["errors"],
                  complete=len(combined) == 8 and all("_extra" not in a["errors"]
                                                       for a in result["attempts"]),
                  scores=run.score(combined, person["labels"], attributes=tuple(combined)))
    if saved is not None and result != saved:
        raise ValueError("Inconsistent validation record")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("backend", choices=("deepseek", "qwen8"))
    p.add_argument("--settings", type=Path, default=run.ROOT / "settings.json")
    p.add_argument("--model-root", type=Path, default=Path("/opt/data/private/fyp-models"))
    args = p.parse_args()
    args.mock = False
    engine = Engine(args, p, run.call_deepseek, run.mock_reply, run.DEFAULT_MODEL)
    if args.backend == "qwen8":
        call = LocalModel(engine.directory, False)
    else:
        def call(messages):
            return run.call_deepseek(messages, engine.settings, run.ATTRIBUTES)
    folder = ROOT / args.backend
    folder.mkdir(parents=True, exist_ok=True)
    for person, n, stage in cases():
        pid = person["profile_id"]
        dest = folder / f"{pid}-{n}-{stage}.json"
        saved = json.loads(dest.read_text(encoding="utf8")) if dest.exists() else None
        x = evaluate(person, n, stage, [engine.name, engine.revision], call, saved)
        if saved is None:
            tmp = dest.with_suffix(".tmp")
            tmp.write_text(json.dumps(x, ensure_ascii=False), encoding="utf8")
            tmp.replace(dest)
        print(pid, n, stage, x["strict"], x["complete"], flush=True)


if __name__ == "__main__":
    main()
