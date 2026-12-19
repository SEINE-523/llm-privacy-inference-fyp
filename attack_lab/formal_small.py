"""Run the day-one protocol with the smaller Qwen snapshots."""
import argparse
from pathlib import Path
from . import formal_run as f
from .backends import Engine, LocalModel, digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", choices=["qwen4", "qwen17"])
    parser.add_argument("--model-root", type=Path, default=Path("/opt/data/private/fyp-models"))
    args = parser.parse_args()
    args.mock = False
    engine = Engine(args, parser, None, None, None)
    files = [Path(__file__), Path(f.__file__)]
    files.extend(Path(__file__).with_name(m + ".py") for m in
                 ("run", "protocol", "backends", "dataset", "free_text_matching", "final_check"))
    revision = digest({p.name: p.read_text(encoding="utf8") for p in files})
    f.execute(Path("results/small/raw") / args.backend, f.population(),
              [engine.name, engine.revision], revision=revision,
              local=LocalModel(engine.directory, False))


if __name__ == "__main__":
    main()
