"""Fetch public Transformers files from ModelScope with verified resumable downloads."""
import argparse
import hashlib
import json
import re
import shutil
import time
from pathlib import Path

import requests

from .backends import MODELS

ROOT = "https://modelscope.cn/api/v1/models/"
FILES = re.compile(r"model(?:-\d+-of-\d+)?\.safetensors(?:\.index\.json)?|(?:config|generation_config|tokenizer_config|tokenizer|vocab|special_tokens_map)\.json|merges\.txt|tokenizer\.model|chat_template\.jinja")


def verify(path, sha):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024**2), b""):
            h.update(block)
    return h.hexdigest() == sha


def fetch(url, dest, f):
    target = dest / f["Path"]
    if target.exists() and verify(target, f["Sha256"]):
        return
    tmp = target.with_suffix(target.suffix + ".part")
    for attempt in range(4):
        try:
            n = tmp.stat().st_size if tmp.exists() else 0
            if n < f["Size"]:
                with requests.get(url + "/repo", params={"Revision": "master", "FilePath": f["Path"]},
                                  headers={"Range": f"bytes={n}-"} if n else {},
                                  stream=True, timeout=(12, 45)) as r:
                    r.raise_for_status()
                    with tmp.open("ab" if r.status_code == 206 else "wb") as out:
                        for block in r.iter_content(1024**2):
                            out.write(block)
            if tmp.stat().st_size == f["Size"] and verify(tmp, f["Sha256"]):
                tmp.replace(target)
                print("verified", target, flush=True)
                return
            if tmp.stat().st_size >= f["Size"]:
                tmp.unlink()
        except requests.RequestException as exc:
            print(type(exc).__name__, target, flush=True)
        time.sleep(2**attempt)
    raise RuntimeError(f"Unverified file: {target}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("models", nargs="+", choices=MODELS)
    p.add_argument("--model-root", type=Path, default=Path("/opt/data/private/fyp-models"))
    args = p.parse_args()
    for key in args.models:
        dest = args.model_root / key
        dest.mkdir(parents=True, exist_ok=True)
        marker = dest / "revision.txt"
        if marker.exists():
            print("Already prepared", key)
            continue
        url = ROOT + MODELS[key]
        r = requests.get(url + "/repo/files?Revision=master&Recursive=true", timeout=25)
        r.raise_for_status()
        files = [f for f in r.json()["Data"]["Files"] if FILES.fullmatch(f["Path"])]
        hashes = {f["Path"]: f["Sha256"] for f in files}
        if not {"config.json", "tokenizer.json"} <= hashes.keys() or not any(
                name.endswith(".safetensors") for name in hashes):
            raise RuntimeError("Incomplete model listing")
        size = sum(f["Size"] for f in files)
        print(key, size, flush=True)
        if shutil.disk_usage(dest).free < size + 5_000_000_000:
            raise RuntimeError("Insufficient disk space")
        for f in sorted(files, key=lambda x: x["Size"]):
            fetch(url, dest, f)
        manifest = json.dumps(hashes, sort_keys=True)
        (dest / "checksums.json").write_text(manifest)
        marker.write_text("modelscope-" + hashlib.sha256(manifest.encode()).hexdigest())


if __name__ == "__main__":
    main()
