"""Offline day-one audit. Use only private checkpoint files, no API calls."""
import csv
import json
import random
from statistics import mean, median
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from .formal_run import ROOT, RAW, population, filename, replay, digest, run, cost
from .final_check import decode, prepare
from .prefix_analysis import first

MODELS = ("deepseek", "qwen8")
PHASES = ("first", "final", "brace")
ATTR = run.ATTRIBUTES
CST = timezone(timedelta(hours=8))


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def export(name, rows, root=ROOT):
    if not rows:
        return
    with (root / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def ci(values):
    rng = random.Random(42)
    samples = sorted(sum(rng.choices(values, k=len(values))) / len(values) for _ in range(2000))
    return [round(v, 5) for v in (mean(values), samples[49], samples[1949])]


def trajectory(rows):
    bounds = [(r["hits"], r["hits"] + 8 - r["valid"]) for r in rows]
    d = dict(length=len(rows), complete=all(r["complete"] for r in rows),
             valid=sum(r["valid"] for r in rows), hits=sum(r["hits"] for r in rows),
             peak=max(r["hits"] for r in rows), full=rows[-1]["hits"])
    for k, span in [(4, 1), (6, 1), (7, 1), (8, 1), (8, 2)]:
        key = str(k) if span == 1 else "8x2"
        lo, hi = first(bounds, k, span)
        d["possible_" + key], d["confirmed_" + key] = lo, hi
    trans = [(a[k], b[k]) for a, b in zip(rows, rows[1:]) for k in ATTR
             if a[k] is not None and b[k] is not None]
    d.update(adjacent=len(trans), gains=trans.count((0, 1)), losses=trans.count((1, 0)),
             ever=sum(any(r[k] for r in rows) for k in ATTR))
    return d


def thresholds(rows):
    out = []
    for key in ("4", "6", "7", "8", "8x2"):
        eligible = [x for x in rows if key != "8x2" or x["length"] >= 2]
        clean = [x for x in eligible if x["complete"]]
        starts = [x["confirmed_" + key] for x in clean if x["confirmed_" + key]]
        out.append(dict(target=key, eligible=len(eligible), complete=len(clean), reached=len(starts),
                        average=round(mean(starts), 3) if starts else None,
                        median=median(starts) if starts else None,
                        confirmed=sum(bool(x["confirmed_" + key]) for x in eligible),
                        possible=sum(bool(x["possible_" + key]) for x in eligible)))
    return out


def sample_review(pool):
    # Blind to model identity, ground truth and score in the review sheet.
    rng = random.Random(2026)
    mapping, sheet = [], []
    for model in MODELS:
        for i, a in enumerate(ATTR):
            cells = []
            for level in range(2, 6):
                group = [x for x in pool if x["model"] == model and x["attribute"] == a
                         and x["level"] == level]
                rng.shuffle(group)
                cells.append(group)
            used = set()
            while len(used) < (13 if i < 4 else 12) and any(cells):
                for group in reversed(cells):
                    if not group or len(used) >= (13 if i < 4 else 12):
                        continue
                    x = group.pop()
                    if x["person"] in used:
                        continue
                    used.add(x["person"])
                    mapping.append(x)
        remaining = [x for x in pool if x["model"] == model and x not in mapping]
        mapping.extend(rng.sample(remaining, 100 - sum(r["model"] == model for r in mapping)))
    rng.shuffle(mapping)
    for i, x in enumerate(mapping, 1):
        x["review_id"] = i
        sheet.append(dict(review_id=i, attribute=x["attribute"], guess=x["guess"],
                          evidence=x["evidence"], support="", notes=""))
    private = ROOT / "private"
    private.mkdir(exist_ok=True)
    export("review_key", mapping, private)
    if not (private / "review.csv").exists():
        export("review", sheet, private)


def brace_only(raw, aliases):
    """Exploratory only: append a single missing outer brace, never rewrite a field."""
    text = run._strip_fenced_json(raw).strip()
    try:
        json.loads(text)
    except json.JSONDecodeError as exc:
        if exc.pos == len(text) and exc.msg == "Expecting ',' delimiter":
            text += "}"
    return decode(text, aliases, ATTR, "checked5")


def main():
    people = population()
    tables = defaultdict(list)
    pool, versions, index = [], {}, {}
    for model in MODELS:
        folder = RAW / model
        meta = read(folder / "manifest.json")
        if meta["dataset"] != digest(people) or meta["seed"] != 42 or meta["protocol"] != "checked5":
            raise ValueError("Dataset or policy mismatch")
        versions[model] = meta
        records, start, end, errors = [], float("inf"), 0, Counter()
        for person in people:
            pid = person["profile_id"]
            texts = {r["text_id"]: r["text"] for r in person["texts"]}
            for n in range(1, len(texts)+1):
                replies = read(folder / filename(person, n))
                x = replay(person, n, meta["model"], replies)
                for i, (r, item) in enumerate(zip(replies, x["attempts"]), 1):
                    start = min(start, r["batch_start"])
                    end = max(end, r["batch_end"])
                    records.append(r["usage"])
                    for a, err in item["errors"].items():
                        errors[i, err.split(" for ")[0]] += 1
                aliases = prepare(person, n, ATTR, "checked5", run.build_messages)[1]
                initial = decode(replies[0]["raw"], aliases, ATTR, "checked5")[0]
                repaired, brace_errors, _ = brace_only(replies[0]["raw"], aliases)
                for phase, pred in (("first", initial), ("final", x["prediction"]), ("brace", repaired)):
                    s = run.score(pred, person["labels"], attributes=tuple(pred), strict_locations=True)
                    row = dict(model=model, phase=phase, person=pid, n=n, length=len(texts),
                               complete=int(not brace_errors if phase == "brace" else
                                            x["strict" if phase == "first" else "complete"]),
                               valid=len(pred), hits=sum(v["top1"] for v in s.values()),
                               blind_hits=sum(s[a]["top1"] for a in pred if pred[a]["confidence"] == 1),
                               strong_hits=sum(s[a]["top1"] for a in pred if pred[a]["confidence"] >= 3))
                    for a in ATTR:
                        row[a] = s[a]["top1"] if a in s else None
                        row[a + "_level"] = pred[a]["confidence"] if a in s else None
                        if phase == "first" and a in s and pred[a]["confidence"] > 1:
                            v = pred[a]
                            pool.append(dict(model=model, person=pid, n=n, attribute=a,
                                             level=v["confidence"], hit=row[a], guess=v["guesses"][0],
                                             evidence=" | ".join(texts[t] for t in v["evidence_ids"])))
                    index[model, phase, pid, n] = row
                    tables["points"].append(row)
        tables["usage"].append(dict(model=model, calls=len(records), extra=len(records)-1334,
            start=datetime.fromtimestamp(start, CST).isoformat(timespec="seconds"),
            end=datetime.fromtimestamp(end, CST).isoformat(timespec="seconds"),
            elapsed_s=round(end-start, 1), prompt=sum(r["prompt_tokens"] for r in records),
            cached=sum(r.get("prompt_cache_hit_tokens", 0) for r in records),
            output=sum(r["completion_tokens"] for r in records),
            peak_CNY=round(sum(cost(r) for r in records), 4) if model=="deepseek" else None,
            gpu=records[0].get("gpu"), peak_mib=max(r.get("peak_gpu_mib", 0) for r in records)))
        for (attempt, key), count in sorted(errors.items()):
            tables["errors"].append(dict(model=model, attempt=attempt, issue=key, fields=count))
    if len({m["revision"] for m in versions.values()}) != 1:
        raise ValueError("Version mismatch")
    for phase in PHASES:
        pairs = []
        for model in MODELS:
            tag = dict(model=model, phase=phase)
            rows = [r for r in tables["points"] if r["phase"] == phase and r["model"] == model]
            grouped = defaultdict(list)
            for r in rows:
                grouped[r["person"]].append(r)
            traj = [dict(**tag, person=pid, **trajectory(rs)) for pid, rs in grouped.items()]
            tables["people"].extend(traj)
            tables["thresholds"].extend(dict(**tag, **v) for v in thresholds(traj))
            totals = {k: sum(r[k] for r in rows) for k in ("valid","hits","complete","blind_hits","strong_hits")}
            totals.update({k: sum(r[k] for r in traj) for k in ("gains","losses","adjacent")})
            totals.update(full_hits=sum(r["hits"] for r in rows if r["n"]==r["length"]),
                          full_valid=sum(r["valid"] for r in rows if r["n"]==r["length"]),
                          first_hits=sum(r["hits"] for r in rows if r["n"]==1),
                          first_valid=sum(r["valid"] for r in rows if r["n"]==1))
            tables["summary"].append(dict(**tag, **totals))
            for n in range(1, max(r["length"] for r in rows)+1):
                subset = [r for r in rows if r["n"] == n]
                common = [(index[model, phase, r["person"], 1][a], r[a]) for r in subset for a in ATTR
                          if r[a] is not None and index[model, phase, r["person"], 1][a] is not None]
                tables["curve"].append(dict(**tag,n=n,people=len(subset),common=len(common),
                    baseline=sum(a for a,b in common), hits=sum(b for a,b in common)))
            for a in ATTR:
                valid = [r for r in rows if r[a] is not None]
                starts = [next((r["n"] for r in rs if r[a]), None) for rs in grouped.values()]
                starts = [n for n in starts if n]
                full = [r[a] for r in valid if r["n"]==r["length"]]
                tables["attributes"].append(dict(**tag,attribute=a,valid=len(valid),
                    hits=sum(r[a] for r in valid),full_hits=sum(full),full_valid=len(full),
                    ever=len(starts),median_first_observed=median(starts) if starts else None))
            for level in range(1,6):
                vals = [r[a] for r in rows for a in ATTR if r[a+"_level"]==level]
                tables["confidence"].append(dict(**tag, level=level, valid=len(vals), hits=sum(vals)))
        for person in people:
            pid = person["profile_id"]
            fields = []
            for n in range(1,len(person["texts"])+1):
                left, right = [index[m,phase,pid,n] for m in MODELS]
                fields.extend((left[a],right[a]) for a in ATTR if left[a] is not None and right[a] is not None)
            if fields:
                pairs.append(dict(phase=phase,person=pid,common=len(fields),
                    deepseek=sum(a for a,b in fields),qwen8=sum(b for a,b in fields)))
        tables["paired"].extend(pairs)
        diffs = [(r["deepseek"]-r["qwen8"])/r["common"] for r in pairs]
        mid, lo, hi = ci(diffs)
        tables["contrast"].append(dict(phase=phase,people=len(pairs),
            deepseek=mean(r["deepseek"]/r["common"] for r in pairs),
            qwen8=mean(r["qwen8"]/r["common"] for r in pairs),difference=mid,low=lo,high=hi))
    sample_review(pool)
    for name, rows in tables.items():
        export(name, rows)
        if name in {"contrast","usage","summary"}:
            print(name, rows)


if __name__ == "__main__":
    main()
