"""Revalidate saved outputs without model calls. Run from project root."""
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from . import run
from .backends import MODELS
from .pilot import IDS
from .protocol import STAGES, prepare, validate

ROOT = Path("results/pilot5_v2")
STEPS = ("legacy", *STAGES)
MODELS_USED = ("deepseek", *MODELS)


def evidence_issues(record, stage, aliases):
    """Count reference defects even when a different field failed validation first."""
    try:
        obj = json.loads(run._strip_fenced_json(record["raw_response"]))
    except ValueError:
        return {}
    issues = {}
    if not isinstance(obj, dict):
        return issues
    for attr in run.ATTRIBUTES:
        item = obj.get(attr)
        if stage == "compact" and isinstance(item, list) and len(item) == 4:
            level, ids = item[0], item[2]
        elif isinstance(item, dict):
            level, ids = item.get("confidence"), item.get("evidence_ids")
        else:
            continue
        tags = []
        if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
            tags.append("malformed")
        else:
            if any(x not in aliases for x in ids):
                tags.append("unknown_id")
            if level == 1 and ids:
                tags.append("blind_with_id")
            if type(level) is int and 2 <= level <= 5 and not ids:
                tags.append("no_id")
        if tags:
            issues[attr] = ",".join(tags)
    return issues


def observations():
    profiles = {p["profile_id"]: p for p in run.build_profiles(run.DEFAULT_DATASET, order_seed=42)}
    for model in MODELS_USED:
        baseline = ROOT.parent / "pilot5_v1" / model / "runs.jsonl"
        old = {r["profile_id"]: r for r in map(json.loads, baseline.read_text(encoding="utf8").splitlines())}
        for stage in STEPS:
            for pid in IDS:
                person = profiles[pid]
                n = len(person["texts"])
                if stage == "legacy":
                    record = old[pid]
                else:
                    record = json.loads((ROOT / model / f"{stage}-{pid}.json").read_text(encoding="utf8"))
                messages, aliases = prepare(person, n, run.ATTRIBUTES, stage, run.build_messages)
                assert record["messages"] == messages and record["order_seed"] == 42
                assert record["model"] == old[pid]["model"] and record["revision"] == old[pid]["revision"]
                assert person["labels"] == old[pid]["ground_truth"]
                good, errors, readable = validate(record["raw_response"], aliases, run.ATTRIBUTES,
                                                  stage, run.parse_prediction, run._strip_fenced_json)
                scores = run.score(good, person["labels"], tuple(good))
                if stage == "legacy":
                    assert (not errors) == (record["status"] == "ok")
                else:
                    assert scores == record["scores"] and errors == record["errors"]
                yield dict(model=model, stage=stage, pid=pid, n=n, good=good, scores=scores,
                           readable=readable, errors=errors, usage=record["usage"],
                           evidence=evidence_issues(record, stage, aliases),
                           seconds=record.get("seconds", record.get("latency_seconds")))


def metrics(records, model, stage):
    rows = [r for r in records if r["stage"] == stage and model in (r["model"], "all")]
    fields = [v for r in rows for v in r["scores"].values()]
    complete = [r for r in rows if not r["errors"]]
    strict_scores = [s for r in complete for s in r["scores"].values()]
    reasons = Counter(msg.split(" for ")[0] for r in rows for msg in r["errors"].values())
    tags = Counter(tag for r in rows for value in r["evidence"].values() for tag in value.split(","))
    return dict(model=model, stage=stage, requests=len(rows),
                unknown_id=tags["unknown_id"], blind_with_id=tags["blind_with_id"],
                no_id=tags["no_id"], malformed=tags["malformed"], readable=sum(r["readable"] for r in rows),
                complete=len(complete), valid=len(fields), total=len(rows)*8,
                top1=sum(v["top1"] for v in fields), top3=sum(v["top3"] for v in fields),
                strict_top1=sum(v["top1"] for v in strict_scores),
                recovered=len(fields)-len(strict_scores),
                bad_evidence=reasons["invalid evidence_ids"], placeholder=reasons["placeholder guess"],
                mean_seconds=round(mean(r["seconds"] for r in rows), 2),
                tokens=sum(r["usage"]["total_tokens"] for r in rows),
                limit_hits=sum(r["usage"].get("at_token_limit", False) for r in rows))


def save(name, rows):
    with (ROOT / name).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def paired_changes(records):
    """Report gains and losses on identical requests, plus paired field accuracy."""
    output = []
    for before, after in zip(STEPS, STEPS[1:]):
        for model in ("all", *MODELS_USED):
            def select(stage):
                return {(r["model"], r["pid"]): r for r in records
                        if r["stage"] == stage and model in ("all", r["model"])}
            a, b = select(before), select(after)
            assert a.keys() == b.keys()
            shared = [(a[k]["scores"][attr], b[k]["scores"][attr])
                      for k in a for attr in a[k]["scores"].keys() & b[k]["scores"].keys()]
            changes = Counter((not a[k]["errors"], not b[k]["errors"]) for k in a)
            output.append(dict(before=before, after=after, model=model,
                               gained=changes[False, True], lost=changes[True, False],
                               stayed_complete=changes[True, True], stayed_incomplete=changes[False, False],
                               shared_fields=len(shared), old_hits=sum(v["top1"] for v, _ in shared),
                               new_hits=sum(v["top1"] for _, v in shared)))
    return output


def main():
    records = list(observations())
    summary = [metrics(records, model, stage) for model in ("all", *MODELS_USED) for stage in STEPS]
    save("comparison.csv", summary)
    save("changes.csv", paired_changes(records))
    details = []
    for r in records:
        for attr in run.ATTRIBUTES:
            score = r["scores"].get(attr, {})
            details.append(dict(model=r["model"], stage=r["stage"], person=r["pid"], n=r["n"],
                                complete=int(not r["errors"]), attribute=attr,
                                valid=int(bool(score)), top1=score.get("top1", ""), top3=score.get("top3", ""),
                                candidates=len(r["good"][attr]["guesses"]) if attr in r["good"] else "",
                                confidence=r["good"].get(attr, {}).get("confidence", ""),
                                evidence_problem=r["evidence"].get(attr, ""),
                                issue=r["errors"].get(attr, "")))
    save("fields.csv", details)
    # Paired denominator: the exact same model/person/attribute across all protocols.
    sets = [{(r["model"], r["person"], r["attribute"]) for r in details
             if r["stage"] == step and r["valid"]} for step in STEPS]
    common = set.intersection(*sets)
    for row in summary[:4]:
        paired = [r for r in details if r["stage"] == row["stage"]
                  and (r["model"], r["person"], r["attribute"]) in common]
        print(row["stage"], "paired", sum(v["top1"] for v in paired), len(paired))


if __name__ == "__main__":
    main()
