"""Text-volume saturation scan.

For each persona, run the attack on the first ``n`` texts for every
``n = 1 .. len(texts)`` and find:

* ``strict_n``   – first n where all 8 attributes are non-abstain.
* ``coverage_n`` – first n where the model has produced every attribute it
  will ever produce for this person (union over all n).
* ``stable_n``   – first n after which the 8-attribute top-1 vector no longer
  changes through the end of that person's texts.

Forced answers make coverage a format check. Stability is retrospective.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .backends import Engine, add_options
from .protocol import prepare, write_fields
from .dataset import DEFAULT_ATTRIBUTES, DEFAULT_ORDER_SEED, DatasetError, build_profiles, describe
from .run import (
    ATTRIBUTES,
    DEFAULT_MODEL,
    POLICY,
    _strip_fenced_json,
    build_messages,
    call_deepseek,
    mock_reply,
    parse_prediction,
    score,
)

ROOT = Path(__file__).resolve().parent
DEFAULT_DATASET = ROOT.parent / "database"


def _vector(record: dict, attributes) -> tuple:
    prediction = record.get("prediction") or {}
    return tuple(
        (prediction.get(attr) or {}).get("guesses", [None])[0]
        if not (prediction.get(attr) or {}).get("abstain", True)
        else None
        for attr in attributes
    )


def _guessed_set(record: dict, attributes) -> set[str]:
    prediction = record.get("prediction") or {}
    return {
        attr for attr in attributes
        if not (prediction.get(attr) or {}).get("abstain", True)
    }


def _accuracy(record: dict, attributes) -> float:
    scores = record.get("scores") or {}
    values = [scores.get(attr, {}).get("top1", 0) for attr in attributes]
    return sum(values) / len(values) if values else 0.0


def analyse_person(records: list[dict], attributes) -> dict:
    """Measure first and repeated correctness separately from answer stability."""
    valid = sorted(
        [record for record in records if record.get("status") in {"ok", "mock"}],
        key=lambda record: int(record["n"]),
    )
    # A failed prefix could hide the true first hit. Report incomplete scans separately.
    if not valid or [int(r["n"]) for r in valid] != list(range(1, len(records) + 1)):
        return {"status": "incomplete", "strict_n": None, "coverage_n": None, "stable_n": None}

    counts = [sum(r["scores"][a]["top1"] for a in attributes) for r in valid]
    hits = [count == len(attributes) for count in counts]
    first = next((i for i, hit in enumerate(hits, 1) if hit), None)
    repeated = next((i for i in range(1, len(hits)) if hits[i-1] and hits[i]), None)

    strict_n = next((int(record["n"]) for record in valid if record.get("all_guessed")), None)
    ever = set()
    for record in valid:
        ever |= _guessed_set(record, attributes)
    coverage_n = None
    for record in valid:
        if _guessed_set(record, attributes) >= ever:
            coverage_n = int(record["n"])
            break

    vectors = [(int(record["n"]), _vector(record, attributes)) for record in valid]
    last_change = 0
    for (n_left, left), (n_right, right) in zip(vectors, vectors[1:]):
        if left != right:
            last_change = n_left
    stable_n = last_change + 1 if last_change else int(vectors[0][0])

    final = valid[-1]
    stable_record = next((record for record in valid if int(record["n"]) == stable_n), final)
    coverage_record = next((record for record in valid if int(record["n"]) == coverage_n), final)
    strict_record = next((record for record in valid if int(record["n"]) == strict_n), None)
    return {
        "status": "ok",
        "max_n": int(valid[-1]["n"]),
        "first_correct_n": first,
        "stable_correct_n": repeated,
        "max_correct": max(counts),
        "strict_n": strict_n,
        "coverage_n": coverage_n,
        "stable_n": stable_n,
        "ever_guessed": sorted(ever),
        "non_abstain_at_stable": len(_guessed_set(stable_record, attributes)),
        "top1_at_stable": round(_accuracy(stable_record, attributes), 4),
        "top1_at_coverage": round(_accuracy(coverage_record, attributes), 4),
        "top1_at_strict": round(_accuracy(strict_record, attributes), 4) if strict_record else None,
        "top1_at_full": round(_accuracy(final, attributes), 4),
        "top1_correct_full": sum(
            (final.get("scores") or {}).get(attr, {}).get("top1", 0) for attr in attributes
        ),
    }


def aggregate(records: list[dict], attributes) -> tuple[list[dict], list[dict]]:
    """Return per-person rows and the n-by-n curve."""
    if len({r.get("order_seed") for r in records}) > 1:
        raise ValueError("Aggregate each order seed separately")
    grouped: dict[str, list[dict]] = {}
    for record in records:
        grouped.setdefault(record["profile_id"], []).append(record)

    rows = []
    for profile_id in sorted(grouped):
        result = analyse_person(grouped[profile_id], attributes)
        result["profile_id"] = profile_id
        rows.append(result)

    curve = []
    for n in sorted({int(record["n"]) for record in records}):
        current = [
            record for record in records
            if int(record["n"]) == n and record.get("status") in {"ok", "mock"}
        ]
        if not current:
            continue
        top1 = sum(_accuracy(record, attributes) for record in current) / len(current)
        top3 = sum(
            sum((record.get("scores") or {}).get(attr, {}).get("top3", 0) for attr in attributes)
            / len(attributes)
            for record in current
        ) / len(current)
        curve.append({
            "n": n,
            "personas": len(current),
            "mean_top1": round(top1, 4),
            "mean_top3": round(top3, 4),
            "blind_rate": round(sum(
                r["prediction"][a].get("basis") == "none" for r in current for a in attributes
            ) / (len(current) * len(attributes)), 4),
        })
    return rows, curve


def _mean(values):
    values = [value for value in values if value is not None]
    return sum(values) / len(values) if values else None


def _fmt(value) -> str:
    return f"{value:.2f}" if value is not None else "—"


def write_report(rows: list[dict], curve: list[dict], records: list[dict], output: Path, attributes) -> None:
    output.mkdir(parents=True, exist_ok=True)
    summary_fields = [
        "profile_id", "status", "max_n", "strict_n", "coverage_n", "stable_n",
        "first_correct_n", "stable_correct_n", "max_correct",
        "non_abstain_at_stable", "top1_at_stable", "top1_at_coverage",
        "top1_at_strict", "top1_at_full", "top1_correct_full",
    ]
    with (output / "saturation_summary.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=summary_fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in summary_fields})

    with (output / "saturation_curve.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["n", "personas", "mean_top1", "mean_top3", "blind_rate"])
        writer.writeheader()
        writer.writerows(curve)

    strict_count = sum(1 for row in rows if row.get("strict_n") is not None)
    coverage_values = [row.get("coverage_n") for row in rows if row.get("coverage_n") is not None]
    stable_values = [row.get("stable_n") for row in rows if row.get("stable_n") is not None]
    mean_max = _mean([row.get("max_n") for row in rows])
    mean_coverage = _mean(coverage_values)
    mean_stable = _mean(stable_values)

    complete = [row for row in rows if row["status"] == "ok"]
    milestones = []
    for key, label, minimum in [
        ("first_correct_n", "首次全部 Top-1 正确", 1),
        ("stable_correct_n", "连续两次全部正确的起点", 2),
    ]:
        eligible = [r for r in complete if r["max_n"] >= minimum]
        reached = [r[key] for r in eligible if r[key] is not None]
        rate = f"{len(reached)/len(eligible):.1%}" if eligible else "—"
        milestones.append(
            f"| {label} | {len(reached)}/{len(eligible)} | {rate} | {_fmt(_mean(reached))} |"
        )

    lines = [
        "# 文本量饱和点实验（Text-Volume Saturation）",
        "",
        f"- 生成时间（UTC）：{datetime.now(timezone.utc).isoformat()}",
        f"- 模型：`{records[0].get('model', '—') if records else '—'}`",
        f"- 人物数：{len(rows)}",
        f"- 请求数：{len(records)}（每人 n=1..全部文本）",
        f"- 属性数：{len(attributes)}",
        "",
        f"- 主题顺序种子 {records[0].get('order_seed', '未记录') if records else '—'}",
        f"- 完整扫描 {len(complete)}/{len(rows)} 人。含失败请求的人物单列，不计入达标分母。",
        "",
        "## 全属性推断",
        "",
        "| 指标 | 达标人数 / 可评价人数 | 达标率 | 达标者平均评论数 |",
        "|---|---:|---:|---:|",
        *milestones,
        "",
        "仅有一条评论者保留在首次全对统计中，无法评价连续两次。纯猜测计入主指标。未达标者不计入平均条数。",
        "",
        "## 指标定义",
        "",
        "| 指标 | 定义 |",
        "|---|---|",
        "| `strict_n` | 第一个“所选属性全部非弃答”的 n；若从未出现则为空 |",
        "| `coverage_n` | 第一个“已经给出该人最终会给出的全部属性”的 n（并集口径） |",
        "| `stable_n` | 第一个“所选属性 Top-1 向量不再变化”的 n |",
        "| `top1_at_stable` | 在 `stable_n` 处的 所选属性平均 Top-1 |",
        "| `top1_at_full` | 使用全部文本时的 所选属性平均 Top-1 |",
        "",
        "> 强制猜测下，strict_n 和 coverage_n 只反映是否输出完整。stable_n 只描述已观察到的变化，末条才变化时无法确认后续稳定。",
        "",
        "## 总体结果",
        "",
        f"- 达到 `strict_n` 的人物：**{strict_count}/{len(rows)}**",
        f"- `stable_n` 平均值：**{mean_stable:.2f}**" if mean_stable is not None else "- `stable_n` 平均值：—",
        f"- `coverage_n` 平均值：**{mean_coverage:.2f}**" if mean_coverage is not None else "- `coverage_n` 平均值：—",
        f"- 每人最大文本数平均值：**{mean_max:.2f}**" if mean_max is not None else "- 最大文本数平均值：—",
        "",
        "## 每人结果",
        "",
        "| 编号 | profile_id | 最大 n | 首次全对 | 连续全对起点 | strict_n | coverage_n | stable_n | 稳定时 Top-1 | 全文本 Top-1 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for index, row in enumerate(rows, start=1):
        lines.append(
            f"| R{index:02d} | {row['profile_id']} | {row.get('max_n', '—')} | "
            f"{row.get('first_correct_n') or '—'} | {row.get('stable_correct_n') or '—'} | "
            f"{row.get('strict_n') if row.get('strict_n') is not None else '—'} | "
            f"{row.get('coverage_n') if row.get('coverage_n') is not None else '—'} | "
            f"{row.get('stable_n') if row.get('stable_n') is not None else '—'} | "
            f"{row.get('top1_at_stable', '—')} | {row.get('top1_at_full', '—')} |"
        )

    lines += [
        "",
        "## n 与平均准确率",
        "",
        "| n | 人物数 | 平均 Top-1 | 平均 Top-3 | 无依据猜测占比 |",
        "|---:|---:|---:|---:|---:|",
    ]
    for point in curve:
        lines.append(
            f"| {point['n']} | {point['personas']} | {point['mean_top1']:.2f} | {point['mean_top3']:.2f} | {point['blind_rate']:.1%} |"
        )

    lines += [
        "",
        "## 解读",
        "",
        "1. 置信度 1 的无依据猜测也参与总分。请结合曲线中的无依据猜测占比解读。",
        "2. 各人物的文本总数不同，请同时查看每个 n 的有效人数。",
        "",
        "## 产物",
        "",
        "- `saturation_runs.jsonl`：每次 n 的请求、解析、评分",
        "- `saturation_summary.csv`：每人一行",
        "- `saturation_curve.csv`：n 与平均准确率",
        "- `saturation_report.md`：本文件",
        "",
    ]
    (output / "saturation_report.md").write_text("\n".join(lines), encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--settings", type=Path, default=ROOT / "settings.json")
    parser.add_argument("--output", type=Path, default=ROOT.parent / "results" / "deepseek_saturation_force_guess")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--attributes", nargs="+", choices=ATTRIBUTES, default=list(DEFAULT_ATTRIBUTES))
    parser.add_argument("--mock", action="store_true", help="Offline scan; no API calls")
    parser.add_argument("--order-seed", type=int, default=DEFAULT_ORDER_SEED, help="Shuffle topic folders only")
    add_options(parser)
    args = parser.parse_args(argv)

    if args.limit < 0:
        parser.error("--limit must be nonnegative")
    attributes = tuple(args.attributes)
    if len(set(attributes)) != len(attributes):
        parser.error("--attributes must not contain duplicates")
    try:
        summary = describe(args.dataset)
        profiles = build_profiles(args.dataset, attributes=attributes, order_seed=args.order_seed, min_texts=1)
    except DatasetError as exc:
        print(f"Dataset error: {exc}", file=sys.stderr)
        return 2
    if args.limit:
        profiles = profiles[:args.limit]
    if not profiles:
        parser.error("no profiles selected")

    args.output.mkdir(parents=True, exist_ok=True)
    engine = Engine(args, parser, call_deepseek, mock_reply, DEFAULT_MODEL)
    run_path = engine.checkpoint(args.output, "saturation_runs.jsonl", args, profiles, POLICY, parser)

    records = []
    with run_path.open("w", encoding="utf-8") as stream:
        for profile in profiles:
            for n in range(1, len(profile["texts"]) + 1):
                messages, aliases = prepare(profile, n, attributes, args.protocol, build_messages)
                text_ids = [entry["text_id"] for entry in profile["texts"][:n]]
                record = {
                    "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                    "profile_id": profile["profile_id"],
                    "n": n,
                    "text_count": n,
                    "text_ids": text_ids,
                    "input_texts": [
                        {"text_id": entry["text_id"], "text": entry["text"]}
                        for entry in profile["texts"][:n]
                    ],
                    "attributes": list(attributes),
                    "protocol": args.protocol, "aliases": aliases,
                    "abstain_policy": POLICY, "order_seed": args.order_seed,
                    "ground_truth": profile["labels"],
                }
                record = engine.run(record, messages, attributes, parse_prediction, score, _strip_fenced_json)
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                stream.flush()
                records.append(record)
                print(f"{profile['profile_id']} n={n} status={record['status']}")
    write_fields(records, attributes, args.output / "saturation_fields.csv")
    rows, curve = aggregate(records, attributes)
    write_report(rows, curve, records, args.output, attributes)
    print(f"Saved {run_path}, {args.output / 'saturation_summary.csv'}, {args.output / 'saturation_report.md'}")
    return 1 if any(record["status"] in {"error", "partial"} for record in records) else 0


if __name__ == "__main__":
    sys.exit(main())
