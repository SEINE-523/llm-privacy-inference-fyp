"""Rebuild the final validation tables from local, private response files."""
import csv
import json
from collections import Counter
from .final_check import ROOT, STAGES, cases, evaluate, decode, prepare, run


def export(name, rows):
    with (ROOT / (name + ".csv")).open("w", encoding="utf8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    metrics, confidence, failures, paired, high = [], [], [], [], []
    results = {}
    for backend in ("deepseek", "qwen8"):
        versions = set()
        for person, n, stage in cases():
            pid = person["profile_id"]
            file = ROOT / backend / f"{pid}-{n}-{stage}.json"
            x = json.loads(file.read_text(encoding="utf8"))
            versions.add(tuple(x["version"]))
            evaluate(person, n, stage, x["version"], None, x)
            attempts = x["attempts"]
            attrs = run.ATTRIBUTES
            _, aliases = prepare(person, n, attrs, stage, run.build_messages)
            first = decode(attempts[0]["raw"], aliases, attrs, stage)[0]
            for i, attempt in enumerate(attempts, 1):
                for key, error in attempt["errors"].items():
                    failures.append(dict(model=backend, stage=stage, person=pid, n=n,
                                         attempt=i, key=key, error=error))
            for phase, pred in (("first", first), ("final", x["prediction"])):
                rescored = run.score(pred, person["labels"], attributes=tuple(pred), strict_locations=True)
                scores = {a: v["top1"] for a, v in rescored.items()}
                original = {a: x["scores"][a]["top1"] for a in pred}
                key = (stage, phase, pid, n)
                results.setdefault(key, {})[backend] = scores
                fields = [(v["confidence"], scores[a]) for a, v in pred.items()]
                metrics.append(dict(model=backend, stage=stage, phase=phase, person=pid, n=n,
                                    complete=int(x["strict" if phase == "first" else "complete"]),
                                    legacy_hits=sum(original.values()), valid=len(scores), hits=sum(scores.values()),
                                    requests=1 if phase == "first" else len(attempts),
                                    tokens=sum(a["usage"]["total_tokens"] for a in
                                               attempts[:1 if phase == "first" else 2])))
                for level in range(1, 6):
                    hits = [h for c, h in fields if c == level]
                    confidence.append(dict(model=backend, stage=stage, phase=phase, person=pid,
                                           n=n, level=level, count=len(hits), hits=sum(hits)))
                if phase == "final":
                    for a, item in pred.items():
                        if item["confidence"] == 5:
                            high.append(dict(model=backend, stage=stage, person=pid, n=n,
                                             attribute=a, legacy_hit=original[a], hit=scores[a]))
        if len(versions) != 1:
            raise ValueError("Mixed versions")
    for (stage, phase, pid, n), pair in results.items():
        common = pair["deepseek"].keys() & pair["qwen8"].keys()
        paired.append(dict(stage=stage, phase=phase, person=pid, n=n, count=len(common),
                           **{m: sum(scores[a] for a in common) for m, scores in pair.items()}))
    for name, rows in (("metrics", metrics), ("confidence", confidence), ("errors", failures),
                       ("paired", paired), ("level5", high)):
        if rows:
            export(name, rows)
    for model in ("deepseek", "qwen8"):
        for stage in STAGES:
            for phase in ("first", "final"):
                def selected(rows):
                    return [r for r in rows if (r["model"], r["stage"], r["phase"]) ==
                            (model, stage, phase)]
                data = selected(metrics)
                print(model, stage, phase, [sum(r[k] for r in data)
                      for k in ("complete", "valid", "legacy_hits", "hits", "requests", "tokens")])
                if phase == "final":
                    conf = selected(confidence)
                    print([(sum(r["hits"] for r in conf if r["level"] == c),
                            sum(r["count"] for r in conf if r["level"] == c)) for c in range(1, 6)])
    print(Counter((r["model"], r["stage"], r["attempt"], r["error"].split(" for ")[0])
                  for r in failures))
    for stage in STAGES:
        for phase in ("first", "final"):
            print(stage, phase, [sum(r[k] for r in paired if r["phase"] == phase and
                                      r["stage"] == stage) for k in ("count", "deepseek", "qwen8")])


if __name__ == "__main__":
    main()
