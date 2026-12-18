"""Compare the five selected format failures without replacing first responses."""
import csv
import json
from pathlib import Path
from . import run
from .backends import digest
from .protocol import prepare, validate, recover_prompt

ROOT = Path("results/forced5")


def main():
    people = {x["profile_id"]: x for x in run.build_profiles(run.DEFAULT_DATASET, order_seed=42)}
    rows = []
    for backend in ("deepseek", "qwen8"):
        for pid, n in [("pers153", 2)] + [("pers33", i) for i in (40, 41, 46, 47)]:
            name = f"{pid}-{n:02}.json"
            original = ROOT.parent / "prefix5" / backend / name
            revised = ROOT / backend / ("forced5-" + name)
            versions = set()
            pair = []
            files = [("prompt", original), ("forced5", revised)]
            if backend == "qwen8":
                files.append(("guided5", ROOT.parent / "guided5" / backend / ("guided5-" + name)))
            for stage, file in files:
                record = json.loads(file.read_text(encoding="utf8"))
                person = people[pid]
                messages, aliases = prepare(person, n, run.ATTRIBUTES, stage, run.build_messages)
                version = record["model"], record["revision"]
                versions.add(version)
                signature = digest([messages, *version, aliases, person["labels"]])
                args = record["raw_response"], aliases, run.ATTRIBUTES
                parser = run.parse_prediction, run._strip_fenced_json
                good, errors, readable = validate(*args, stage, *parser)
                scores = run.score(good, person["labels"], attributes=tuple(good))
                if (signature != record["signature"] or record["messages"] != messages
                        or record["aliases"] != aliases or record["stage"] != stage
                        or record["profile_id"] != pid or record["n"] != n
                        or record["prediction"] != good or record["scores"] != scores
                        or record["errors"] != errors or record["strict"] != (not errors)
                        or record["readable"] != readable):
                    raise ValueError(file)
                fixed = []
                if stage == "prompt":
                    (good, _, _), fixed = recover_prompt(*args, *parser)
                replay = run.score(good, person["labels"], attributes=tuple(good))
                pair.append(replay)
                rows.append(dict(backend=backend, person=pid, n=n, stage=stage,
                                 strict=int(not errors), valid=len(scores),
                                 hits=sum(s["top1"] for s in scores.values()),
                                 recovered=len(fixed), tokens=record["usage"]["total_tokens"]))
            if len(versions) != 1:
                raise ValueError("Model version changed")
            common = set.intersection(*(set(scores) for scores in pair))
            for row, scores in zip(rows[-len(pair):], pair):
                row.update(common_after_recovery=len(common),
                           common_hits=sum(scores[k]["top1"] for k in common))
    with (ROOT / "comparison.csv").open("w", encoding="utf8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
