"""Sequential model runs, one process per model to release GPU memory."""
import argparse
import csv
import json
from pathlib import Path
import subprocess
import sys

from .backends import MODELS
from .protocol import DEFAULT_PROTOCOL, PROTOCOLS
from .dataset import DEFAULT_ORDER_SEED


def summarize(path):
    with path.open(encoding="utf8") as stream:
        rows = [json.loads(line) for line in stream]
    done = [r for r in rows if r["status"] == "ok"]
    scores = [v for r in done for v in r["scores"].values()]
    fields = [v for r in rows for v in r.get("scores", {}).values()]
    usage = [r.get("usage") or {} for r in rows]
    return dict(model=rows[0]["model"], seed=rows[0]["order_seed"], requests=len(rows),
                protocol=rows[0]["protocol"], valid=len(done), errors=len(rows)-len(done),
                partial=sum(r["status"] == "partial" for r in rows),
                valid_fields=len(fields), requested_fields=sum(len(r["attributes"]) for r in rows),
                field_top1=sum(v["top1"] for v in fields)/len(fields) if fields else "",
                top1=sum(x["top1"] for x in scores)/len(scores) if scores else "",
                top3=sum(x["top3"] for x in scores)/len(scores) if scores else "",
                tokens=sum(u.get("total_tokens", 0) for u in usage),
                peak_gpu_mib=max((u["peak_gpu_mib"] for u in usage if "peak_gpu_mib" in u), default=""),
                mean_seconds=sum(r["latency_seconds"] for r in done)/len(done) if done else "")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("models", nargs="+", choices=["deepseek", *MODELS])
    p.add_argument("--protocol", choices=("legacy", *PROTOCOLS), default=DEFAULT_PROTOCOL)
    p.add_argument("--scan", action="store_true")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--order-seed", type=int, default=DEFAULT_ORDER_SEED)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--model-root", type=Path, default=Path("/opt/data/private/fyp-models"))
    args = p.parse_args()
    mode, log = ("saturation", "saturation_runs.jsonl") if args.scan else ("run", "runs.jsonl")
    root = args.output / f"{mode}-{args.order_seed}-{args.protocol}"
    root.mkdir(parents=True, exist_ok=True)
    results = []
    failed = False
    for name in dict.fromkeys(args.models):
        dest = root / name
        cmd = [sys.executable, "-m", "attack_lab." + mode, "--backend", name,
               "--output", str(dest), "--protocol", args.protocol, "--order-seed", str(args.order_seed),
               "--model-root", str(args.model_root)]
        if args.resume and (dest / (log + ".parts") / "signature").exists():
            cmd.append("--resume")
        result = subprocess.run(cmd)
        if result.returncode:
            failed = True
            if result.returncode != 1 or not (dest / log).is_file():
                continue
        table = dest / ("saturation_summary.csv" if args.scan else "summary.csv")
        if not table.exists() or table.stat().st_mtime_ns < (dest / log).stat().st_mtime_ns:
            continue
        results.append(summarize(dest / log))
        with (root / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(results[0]))
            writer.writeheader()
            writer.writerows(results)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
