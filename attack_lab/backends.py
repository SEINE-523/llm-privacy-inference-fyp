"""Shared inference and per-request checkpoints. GPU imports stay optional."""
import hashlib
import json
import os
import time
from pathlib import Path

from .protocol import PROTOCOLS, DEFAULT_PROTOCOL, validate

MODELS = {
    "qwen17": "Qwen/Qwen3-1.7B",
    "qwen4": "Qwen/Qwen3-4B",
    "qwen8": "Qwen/Qwen3-8B",
    "mistral7": "mistralai/Mistral-7B-Instruct-v0.3",
}


def digest(obj):
    data = json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(data).hexdigest()


class LocalModel:
    def __init__(self, directory, mistral):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        if not torch.cuda.is_available():
            raise RuntimeError("Local inference requires a CUDA GPU")
        self.torch = torch
        self.mistral = mistral
        self.tokenizer = AutoTokenizer.from_pretrained(directory, local_files_only=True)
        self.model = AutoModelForCausalLM.from_pretrained(
            directory, local_files_only=True, use_safetensors=True,
            torch_dtype=torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16,
            device_map={"": 0},
        ).eval()

    def __call__(self, messages):
        torch = self.torch
        options = {}
        if self.mistral:
            messages = [{"role": "user", "content": "\n\n".join(m["content"] for m in messages)}]
        else:
            options["enable_thinking"] = False
        ids = self.tokenizer.apply_chat_template(
            messages, tokenize=True, add_generation_prompt=True, return_tensors="pt", **options
        ).to("cuda:0")
        n = ids.shape[-1]
        if n + 3000 > self.model.config.max_position_embeddings:
            raise ValueError("Prompt exceeds context budget")
        torch.cuda.reset_peak_memory_stats()
        with torch.inference_mode():
            output = self.model.generate(
                ids, attention_mask=torch.ones_like(ids), do_sample=False, max_new_tokens=3000,
                pad_token_id=self.tokenizer.eos_token_id,
            )[0, n:]
        raw = self.tokenizer.decode(output, skip_special_tokens=True)
        return raw, {
            "prompt_tokens": n, "completion_tokens": len(output), "total_tokens": n + len(output),
            "peak_gpu_mib": round(torch.cuda.max_memory_allocated() / 2**20, 2),
            "gpu": torch.cuda.get_device_name(), "dtype": str(self.model.dtype),
            "at_token_limit": len(output) == 3000,
        }, None


def add_options(parser):
    parser.add_argument("--protocol", choices=("legacy", *PROTOCOLS), default=DEFAULT_PROTOCOL)
    parser.add_argument("--backend", choices=["deepseek", *MODELS], default="deepseek")
    parser.add_argument("--model-root", type=Path, default=Path("/opt/data/private/fyp-models"))
    parser.add_argument("--resume", action="store_true", help="Reuse validated checkpoints in --output")


class Engine:
    def __init__(self, args, parser, api, mock_reply, default_model):
        self.api = api
        self.mock_reply = mock_reply
        self.mock = args.mock
        self.backend = args.backend
        self.local = None
        self.settings = {}
        self.revision = None
        if args.mock:
            self.name = "mock"
        elif args.backend in MODELS:
            self.name = MODELS[args.backend]
            self.directory = args.model_root / args.backend
            marker = self.directory / "revision.txt"
            if not marker.is_file():
                parser.error("Missing local snapshot. Run python -m attack_lab.prepare first")
            self.revision = marker.read_text().strip()
        else:
            if args.settings.exists():
                self.settings = json.loads(args.settings.read_text(encoding="utf-8-sig"))
            key = os.getenv("DEEPSEEK_API_KEY") or self.settings.get("api_key", "")
            if not key or key.startswith("PASTE_"):
                parser.error("Set DEEPSEEK_API_KEY or configure settings.json")
            self.name = (os.getenv("DEEPSEEK_MODEL") or os.getenv("LLM_MODEL")
                         or self.settings.get("model", default_model))

    def checkpoint(self, output, filename, args, profiles, policy, parser):
        self.cache = output / (filename + ".parts")
        self.cache.mkdir(exist_ok=True)
        signature = digest([policy, args.protocol, self.backend, self.name, self.revision, args.order_seed,
                            args.attributes, profiles, os.getenv("DEEPSEEK_API_BASE"),
                            {k: v for k, v in self.settings.items() if k != "api_key"},
                            {p.name: p.read_bytes().hex() for p in Path(__file__).parent.glob("*.py")}])
        marker = self.cache / "signature"
        log = output / filename
        if args.resume:
            if not marker.exists() or marker.read_text() != signature:
                parser.error("Resume requires matching code, data, model, seed and settings")
        elif marker.exists() or log.exists():
            parser.error("Output exists. Use --resume or choose another directory")
        else:
            marker.write_text(signature)
        return log

    def run(self, record, messages, attributes, parse, score, strip):
        record.update(model=self.name, backend=self.backend, revision=self.revision)
        part = self.cache / (digest([record["profile_id"], record["text_count"], messages]) + ".json")
        if part.exists():
            return json.loads(part.read_text(encoding="utf-8"))
        if not self.mock and self.backend in MODELS and self.local is None:
            self.local = LocalModel(self.directory, self.backend == "mistral7")
        start = time.monotonic()
        try:
            if self.mock:
                mock = self.mock_reply(attributes)
                if record["protocol"] in ("forced5", "guided5", "checked5"):
                    mock = {a: {k: v for k, v in item.items() if k != "abstain"}
                            for a, item in mock.items()}
                if record["protocol"] == "compact":
                    mock = {a: [v["confidence"], v["guesses"], v["evidence_ids"], v["reason"]]
                            for a, v in mock.items()}
                raw, usage, rid = json.dumps(mock), {}, None
            elif self.local is not None:
                raw, usage, rid = self.local(messages)
            else:
                raw, usage, rid = self.api(messages, self.settings, attributes=attributes)
            record.update(raw_response=raw, usage=usage, response_id=rid)
            pred, errors, readable = validate(raw, record["aliases"], attributes,
                                               record["protocol"], parse, strip)
            record.update(prediction=pred, field_errors=errors, readable=readable,
                          scores=score(pred, record["ground_truth"], attributes=tuple(pred)),
                          all_guessed=len(pred) == len(attributes))
            if errors:
                record["status"] = "partial" if pred else "error"
                record["error"] = "; ".join(f"{k}: {v}" for k, v in errors.items())
            else:
                record["status"] = "mock" if self.mock else "ok"
        except (RuntimeError, ValueError, KeyError, TypeError) as exc:
            record.update(status="error", error=str(exc)[:500])
        record["latency_seconds"] = round(time.monotonic() - start, 3)
        if record["status"] in {"ok", "mock"}:
            tmp = part.with_suffix(".tmp")
            tmp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            tmp.replace(part)
        return record
