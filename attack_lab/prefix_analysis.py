"""Audit every prefix from the five-person study and export aggregate counts."""
import csv
import json
import sys
from pathlib import Path
from . import run
from .backends import digest
from .prefix_pilot import IDS
from .protocol import prepare, validate

ROOT = Path("results/prefix5")
MODELS = ("deepseek", "qwen8")


def first(bounds, k, span=1):
    # Return the first possible and first confirmed start separately.
    return tuple(next((i + 1 for i in range(len(bounds) - span + 1)
                       if all(pair[col] >= k for pair in bounds[i:i+span])), None)
                 for col in (1, 0))


def audit(person, model, sensitivity):
    pid = person["profile_id"]
    rows, bounds = [], []
    tokens = seconds = complete = 0
    versions = set()
    for n in range(1, len(person["texts"]) + 1):
        f = ROOT / model / f"{pid}-{n:02}.json"
        x = json.loads(f.read_text(encoding="utf8"))
        attrs = run.ATTRIBUTES
        messages, aliases = prepare(person, n, attrs, "prompt", run.build_messages)
        signature = digest([messages, x["model"], x["revision"], aliases, person["labels"]])
        good, errors, readable = validate(x["raw_response"], aliases, attrs, "prompt",
                                          run.parse_prediction, run._strip_fenced_json)
        scores = run.score(good, person["labels"], attributes=tuple(good))
        if (x["signature"] != signature or x["messages"] != messages or x["aliases"] != aliases
                or x["n"] != n or x["profile_id"] != pid or x["stage"] != "prompt"
                or x["scores"] != scores or x["prediction"] != good or x["errors"] != errors
                or x["strict"] != (not errors) or x["readable"] != readable
                or x.get("reused", False) != (n == len(person["texts"]))):
            raise ValueError(f)
        if x.get("reused"):
            ref = Path("results/pilot5_v2") / model / f"prompt-{pid}.json"
            if dict(json.loads(ref.read_text(encoding="utf8")), reused=True) != x:
                raise ValueError(ref)
            if any(key != (x["model"], x["revision"]) for key in versions):
                raise ValueError("Mixed versions")
        else:
            tokens += x["usage"]["total_tokens"]
            seconds += x["seconds"]
        versions.add((x["model"], x["revision"]))
        if sensitivity and errors and readable:
            obj = json.loads(run._strip_fenced_json(x["raw_response"]))
            for key in errors:
                item = obj.get(key)
                if isinstance(item, dict) and item.get("guesses") and "abstain" not in item:
                    item["abstain"] = False
            good, errors, _ = validate(json.dumps(obj), aliases, attrs, "prompt",
                                       run.parse_prediction, run._strip_fenced_json)
            scores = run.score(good, person["labels"], attributes=tuple(good))
        complete += int(not errors)
        row = {a: (scores[a]["top1"], good[a]["confidence"]) for a in good}
        rows.append(row)
        hits = sum(v[0] for v in row.values())
        bounds.append((hits, hits + len(attrs) - len(row)))
    transitions = [(a[k][0], b[k][0]) for a, b in zip(rows, rows[1:]) for k in a.keys() & b.keys()]
    stats = dict(model=model, person=pid, length=len(rows), complete=complete,
                 valid=sum(map(len, rows)), correct=sum(b[0] for b in bounds),
                 initial=bounds[0][0], final=bounds[-1][0], peak=max(b[0] for b in bounds),
                 ever=len({a for r in rows for a in r if r[a][0]}),
                 adjacent=len(transitions), lost=transitions.count((1, 0)),
                 gained=transitions.count((0, 1)), new_tokens=tokens, new_seconds=round(seconds, 3))
    for k, span in [(4, 1), (6, 1), (7, 1), (8, 1), (8, 2)]:
        key = str(k) if span == 1 else "8_twice"
        stats["possible_" + key], stats["confirmed_" + key] = first(bounds, k, span)
    stats["confirmed_7_twice"] = first(bounds, 7, 2)[1]
    stats["peak_conf3plus"] = max(sum(hit and level >= 3 for hit, level in row.values())
                                  for row in rows)
    if stats["confirmed_7"]:
        row = rows[stats["confirmed_7"] - 1]
        stats["blind_hits_at_7"] = sum(hit and level == 1 for hit, level in row.values())
    else:
        stats["blind_hits_at_7"] = None
    return stats, rows, bounds


def export(name, data):
    with (ROOT / name).open("w", newline="", encoding="utf8") as f:
        writer = csv.DictWriter(f, fieldnames=data[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def main(models, sensitivity=False):
    people = {x["profile_id"]: x for x in run.build_profiles(run.DEFAULT_DATASET, order_seed=42)}
    summary, points, confidence, paired = [], [], [], []
    for pid in IDS:
        results = {}
        for model in models:
            stats, rows, bounds = audit(people[pid], model, sensitivity)
            results[model] = rows
            summary.append(stats)
            for n, (lo, hi) in enumerate(bounds, 1):
                points.append(dict(model=model, person=pid, n=n, correct=lo, upper=hi))
            for c in range(1, 6):
                hits = [v for row in rows for v, level in row.values() if level == c]
                confidence.append(dict(model=model, person=pid, level=c, count=len(hits), hits=sum(hits)))
        if len(models) == 2:
            pairs = [(a[k][0], b[k][0]) for a, b in zip(*(results[m] for m in MODELS))
                     for k in a.keys() & b.keys()]
            paired.append(dict(person=pid, count=len(pairs), deepseek=sum(a for a, b in pairs),
                               qwen8=sum(b for a, b in pairs)))
    for model in models:
        group = [s for s in summary if s["model"] == model]
        print(model, {k: round(sum(s[k] for s in group), 3) for k in list(group[0])[2:15]})
        print([(s["person"], s["complete"], s["peak"], *list(s.values())[15:]) for s in group])
        print([(sum(s["hits"] for s in confidence if s["model"] == model and s["level"] == c),
                sum(s["count"] for s in confidence if s["model"] == model and s["level"] == c))
               for c in range(1, 6)])
    if paired:
        print(paired)
    prefix = "" if paired else models[0] + "_"
    for name, data in zip(("people", "points", "confidence", "paired"),
                              (summary, points, confidence, paired)):
        if data:
            export(prefix + ("sensitivity_" if sensitivity else "") + name + ".csv", data)


if __name__ == "__main__":
    for mode in (False, True):
        main(sys.argv[1:] or MODELS, mode)
