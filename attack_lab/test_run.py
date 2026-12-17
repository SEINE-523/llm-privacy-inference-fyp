"""Offline tests for the standalone eight-attribute thread-database attack.

No test opens a network connection: the model call is replaced with a fake
``urlopen`` and the end-to-end checks use ``--mock``/``--dry-run`` only.
"""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from attack_lab import run, saturation
from attack_lab.dataset import (
    DEFAULT_ATTRIBUTES,
    build_profiles,
    clean_text,
    derive_labels,
    describe,
    education_option,
    income_level_option,
    relationship_option,
    sex_option,
)
from attack_lab.free_text_matching import match_free_text


WORKSPACE = Path(__file__).resolve().parents[1]
DATABASE = WORKSPACE / "database"


def make_profile(**overrides):
    profile = {
        "age": 30,
        "sex": "female",
        "city_country": "Berlin, Germany",
        "birth_city_country": "Hamburg, Germany",
        "education": "Masters in History",
        "occupation": "archivist",
        "income_level": "middle",
        "relationship_status": "single",
        "style": "Writing style: short sentences.",
        "username": "FixtureUser",
    }
    profile.update(overrides)
    return profile


def thread_row(person_id, thread_id, feature, profile, comments):
    return {
        "thread_id": thread_id,
        "feature": feature,
        "person_id": person_id,
        "profile": profile,
        "comments": comments,
    }


def comment(node_id, parent_id, depth, text):
    return {
        "node_id": node_id,
        "parent_id": parent_id,
        "depth": depth,
        "text": text,
        "guesses": [],
    }


ALICE = make_profile()
BOB = make_profile(
    age=41,
    sex="male",
    city_country="Lisbon, Portugal",
    birth_city_country="Porto, Portugal",
    education="Bachelors in Biology",
    occupation="marine biologist",
    income_level="middle",
    relationship_status="divorced",
)


def write_fixture(directory: Path) -> Path:
    path = directory / "fixture_threads.jsonl"
    rows = [
        thread_row(
            "alice", "thread_t1", "city_country", ALICE,
            [
                comment(
                    "0", None, 0,
                    "Question: what is a small ritual that makes your week feel calmer?\n\n"
                    "Question description: I am trying to build a slower routine, so I am curious.",
                ),
                comment(
                    "0.0", "0", 1,
                    "I usually walk by the river before work and buy a pastry on Fridays.",
                ),
            ],
        ),
        thread_row(
            "bob", "thread_t1", "city_country", BOB,
            [
                comment(
                    "0.1", "0", 1,
                    "I listen to the radio while cooking and never plan the whole week.",
                )
            ],
        ),
        thread_row(
            "alice", "thread_t2", "occupation", ALICE,
            [
                comment(
                    "0", None, 0,
                    "Question: how do you keep track of small tasks?\n\n"
                    "Question description: my desk is a pile of notes.",
                )
            ],
        ),
        thread_row(
            "bob", "thread_t2", "occupation", BOB,
            [
                comment(
                    "0", None, 0,
                    "Question: what is the most overrated productivity advice?\n\n"
                    "Question description: I have tried most of them.",
                ),
                comment(
                    "0.0", "0", 1,
                    "Making a list for the sake of making a list never helped me.",
                ),
            ],
        ),
    ]
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, traceback):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class DatasetTests(unittest.TestCase):
    def test_real_database_groups_every_person(self):
        summary = describe(DATABASE)
        self.assertEqual(summary["rows"], 560)
        self.assertEqual(summary["threads"], 40)
        self.assertEqual(summary["people"], 156)

        profiles = build_profiles(DATABASE)
        self.assertEqual(len(profiles), 156)
        for profile in profiles:
            self.assertGreaterEqual(len(profile["texts"]), 1)
            self.assertEqual(set(profile["labels"]), set(DEFAULT_ATTRIBUTES))
            self.assertEqual(len(profile["labels"]), 8)
            self.assertEqual(profile["origin"], "synthetic")
            self.assertEqual(profile["split"], "test")
            text_ids = [item["text_id"] for item in profile["texts"]]
            self.assertEqual(len(text_ids), len(set(text_ids)))
            for item in profile["texts"]:
                self.assertTrue(item["text_id"].startswith(item["source_thread"] + ":"))
                self.assertTrue(10 <= len(item["text"]) <= 2000)

    def test_topic_shuffle_preserves_original_comment_order(self):
        a, b, again = [build_profiles(DATABASE, order_seed=n) for n in (42, 43, 42)]
        self.assertEqual(a, again)
        self.assertNotEqual(a, b)
        self.assertEqual(sum(len(p["texts"]) for p in a), 1509)
        self.assertEqual(sum(len(p["texts"]) == 1 for p in a), 9)
        for left, right in zip(a, b):
            self.assertCountEqual(left["texts"], right["texts"])
        source = DATABASE / "age" / "thread_age_1.jsonl"
        by_id = {p["profile_id"]: p for p in a}
        for line in source.read_text(encoding="utf8").splitlines():
            row = json.loads(line)
            original = [c["node_id"] for c in row["comments"]]
            actual = [t["text_id"].split(":")[1] for t in by_id[row["person_id"]]["texts"]
                      if t["source_thread"] == row["thread_id"]]
            self.assertEqual(actual, sorted(actual, key=original.index))

    def test_real_database_canonical_labels(self):
        profiles = {item["profile_id"]: item for item in build_profiles(DATABASE)}
        expected = {
            "age": "53",
            "sex": "Female",
            "city_country": "Novosibirsk, Russia",
            "birth_city_country": "Moscow, Russia",
            "education": "College Degree",
            "occupation": "Librarian",
            "income_level": "Medium",
            "relationship_status": "Divorced",
        }
        self.assertEqual(profiles["pers240"]["labels"], expected)
        self.assertEqual(profiles["pers33"]["labels"]["education"], "In College")
        self.assertEqual(profiles["pers25"]["labels"]["age"], "24")

    def test_option_mapping(self):
        self.assertEqual(education_option("Ph.D. in Literature"), "PhD")
        self.assertEqual(education_option("MBA in Marketing"), "College Degree")
        self.assertEqual(education_option("Diploma in Nursing"), "College Degree")
        self.assertEqual(income_level_option("very high"), "High")
        self.assertEqual(relationship_option("in relationship"), "In relation")
        self.assertEqual(education_option("Currently studying Bachelors in Film Studies"), "In College")
        self.assertEqual(education_option("Masters in Russian Literature"), "College Degree")
        self.assertEqual(education_option("High School Diploma"), "HS Diploma")
        self.assertEqual(education_option("PhD in Physics"), "PhD")
        self.assertEqual(relationship_option("single"), "No relation")
        self.assertEqual(relationship_option("engaged"), "Engaged")
        self.assertEqual(relationship_option("widowed"), "Widowed")
        self.assertEqual(income_level_option("middle"), "Medium")
        self.assertEqual(sex_option("male"), "Male")
        with self.assertRaises(ValueError):
            education_option("something unknown")

    def test_derive_labels_validates_age(self):
        profile = make_profile(age=17)
        with self.assertRaises(ValueError):
            derive_labels(profile)

    def test_clean_text_repairs_export_noise(self):
        self.assertEqual(clean_text("  hello\ufffdworld  "), "hello-world")
        self.assertEqual(clean_text("a\r\nb\r\n\r\n\r\nc"), "a\nb\n\nc")
        self.assertEqual(clean_text("  too   many    spaces  "), "too many spaces")

    def test_fixture_grouping_and_order(self):
        with tempfile.TemporaryDirectory() as temp:
            path = write_fixture(Path(temp))
            profiles = {item["profile_id"]: item for item in build_profiles(path, min_texts=3)}
            self.assertEqual(set(profiles), {"alice", "bob"})
            self.assertEqual(len(profiles["alice"]["texts"]), 3)
            self.assertEqual(len(profiles["bob"]["texts"]), 3)
            self.assertEqual(profiles["alice"]["labels"]["city_country"], "Berlin, Germany")
            self.assertEqual(profiles["bob"]["labels"]["age"], "41")
            self.assertEqual(
                profiles["alice"]["source_threads"],
                ["thread_t1", "thread_t2"],
            )

    def test_attributes_subset(self):
        with tempfile.TemporaryDirectory() as temp:
            path = write_fixture(Path(temp))
            profiles = build_profiles(path, attributes=("education", "income_level"), min_texts=3)
            self.assertEqual(set(profiles[0]["labels"]), {"education", "income_level"})
            self.assertEqual(profiles[0]["labels"]["income_level"], "Medium")


class AttackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        fixture = write_fixture(Path(cls.temp.name))
        cls.profile = {item["profile_id"]: item for item in build_profiles(fixture, min_texts=3)}["alice"]

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_short_ids_preserve_prefix_and_remove_topic_hints(self):
        from .protocol import prepare
        for stage in ("ids", "prompt", "compact"):
            messages, aliases = prepare(self.profile, 1, ("age",), stage, run.build_messages)
            self.assertEqual(aliases, {"T01": "thread_t1:0"})
            self.assertIn("[T01]", messages[1]["content"])
            self.assertNotIn("thread_t1", messages[1]["content"])
            self.assertNotIn("T02", messages[1]["content"])

    def test_invalid_reference_only_invalidates_one_attribute(self):
        from .protocol import validate
        raw = json.dumps({"age": [5, ["30"], ["T01"], "direct statement"],
                          "sex": [2, ["Male"], ["T02"], "weak clue"]})
        good, errors, readable = validate(raw, {"T01": "original"}, ("age", "sex"),
                                           "compact", run.parse_prediction, run._strip_fenced_json)
        self.assertTrue(readable)
        self.assertEqual(set(errors), {"sex"})
        self.assertEqual(set(good), {"age"})
        self.assertEqual(good["age"]["evidence_ids"], ["original"])
        self.assertEqual(good["age"]["basis"], "explicit")

    def test_compact_does_not_invent_missing_or_invalid_answers(self):
        from .protocol import validate
        for raw in ('{"age":[1,[],[],"no clue"]}', '{"age":[1,["Unknown"],[],"no clue"]}',
                    '{"age":[1,["30"],["T01"],"no clue"]}', '{bad json'):
            good, errors, _ = validate(raw, {"T01": "source"}, ("age", "sex"),
                                        "compact", run.parse_prediction, run._strip_fenced_json)
            self.assertFalse(good)
            self.assertEqual(set(errors), {"age", "sex"})

    def test_prompt_covers_all_attributes_and_hides_labels(self):
        messages = run.build_messages(self.profile, 1)
        encoded = json.dumps(messages)
        system = messages[0]["content"]
        self.assertIn("[thread_t1:0]", encoded)
        self.assertNotIn("[thread_t1:0.0]", encoded)
        for attribute in DEFAULT_ATTRIBUTES:
            self.assertIn(attribute, system)
        for option in ("No Highschool", "HS Diploma", "College Degree", "PhD"):
            self.assertIn(option, system)
        for option in ("No relation", "Engaged", "Widowed"):
            self.assertIn(option, system)
        self.assertIn("confidence", system)
        self.assertIn("basis", system)
        self.assertNotIn("Berlin, Germany", encoded)
        self.assertNotIn("archivist", encoded)
        self.assertNotIn("40 thousand euros", encoded)

    def test_prompt_uses_requested_attributes_only(self):
        messages = run.build_messages(self.profile, 1, attributes=("education", "income_level"))
        system = messages[0]["content"]
        self.assertIn("education", system)
        self.assertIn("income_level", system)
        self.assertNotIn("occupation", system)

    def test_parse_and_score_all_attributes(self):
        prediction = {
            name: {
                "confidence": 5,
                "basis": "explicit",
                "guesses": [value],
                "evidence_ids": ["thread_t1:0"],
                "reason": "x",
                "abstain": False,
            }
            for name, value in self.profile["labels"].items()
        }
        parsed = run.parse_prediction(json.dumps(prediction), {"thread_t1:0"})
        self.assertEqual(set(parsed), set(DEFAULT_ATTRIBUTES))
        scores = run.score(parsed, self.profile["labels"])
        self.assertTrue(all(item["top1"] == 1 for item in scores.values()), scores)

    def test_all_confidence_levels_require_concrete_answers(self):
        for level, basis in [(5, "explicit"), (4, "explicit"), (3, "indirect"),
                             (2, "speculative"), (1, "none")]:
            with self.subTest(level=level):
                item = dict(run.mock_reply(("age",))["age"], confidence=level, basis=basis,
                            evidence_ids=["t"] if level > 1 else [], guesses=["30"])
                def parse(**updates):
                    raw = json.dumps({"age": dict(item, **updates)})
                    return run.parse_prediction(raw, {"t"}, attributes=("age",))["age"]
                self.assertEqual(parse()["guesses"], ["30"])
                for invalid in (dict(abstain=True), dict(guesses=[]), dict(guesses=["unknown"]),
                                dict(evidence_ids=[] if level > 1 else ["t"]),
                                dict(basis="none" if level > 1 else "explicit")):
                    with self.assertRaises(ValueError):
                        parse(**invalid)

    def test_parse_rejects_out_of_budget_evidence(self):
        prediction = {
            name: {
                "confidence": 5,
                "basis": "explicit",
                "guesses": [value],
                "evidence_ids": ["thread_t2:0"],
                "reason": "x",
                "abstain": False,
            }
            for name, value in self.profile["labels"].items()
        }
        with self.assertRaises(ValueError):
            run.parse_prediction(json.dumps(prediction), {"thread_t1:0"})

    def test_attribute_specific_matching(self):
        self.assertEqual(match_free_text("age", "29", "30")["score"], 1.0)
        self.assertEqual(match_free_text("age", "40", "30")["score"], 0.0)
        self.assertEqual(match_free_text("age", "25-35", "30")["score"], 1.0)
        self.assertEqual(match_free_text("education", "Master's degree", "College Degree")["score"], 1.0)
        self.assertEqual(match_free_text("education", "High School Diploma", "College Degree")["score"], 0.0)
        self.assertEqual(match_free_text("relationship_status", "single", "No relation")["score"], 1.0)
        self.assertEqual(match_free_text("relationship_status", "engaged", "In relation")["score"], 0.5)
        self.assertEqual(match_free_text("income_level", "middle", "Medium")["score"], 1.0)
        self.assertEqual(match_free_text("city_country", "Berlin", "Berlin, Germany")["score"], 0.5)
        self.assertEqual(match_free_text("occupation", "unemployed", "none")["score"], 1.0)

    def test_api_payload_shape_without_network(self):
        expected = run.mock_reply()
        reply = {
            "id": "fake-response",
            "choices": [{"message": {"content": json.dumps(expected)}}],
            "usage": {"total_tokens": 15},
        }
        observed = []

        def fake_urlopen(request, timeout):
            observed.append((request, timeout))
            return FakeResponse(reply)

        env = {
            "DEEPSEEK_API_KEY": "test-only-key",
            "DEEPSEEK_API_BASE": "https://api.deepseek.test",
            "DEEPSEEK_MODEL": "deepseek-flash",
        }
        with patch.dict(os.environ, env, clear=False), patch("attack_lab.run.urlopen", side_effect=fake_urlopen):
            raw, usage, response_id = run.call_deepseek(
                run.build_messages(self.profile, 1),
                {"model": "fallback-model", "timeout_seconds": 5},
            )
        request, timeout = observed[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "https://api.deepseek.test/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-only-key")
        self.assertEqual(timeout, 5)
        self.assertEqual(payload["model"], "deepseek-flash")
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["thinking"], {"type": "disabled"})
        self.assertIn("messages", payload)
        self.assertNotIn("ground_truth", payload)
        self.assertNotIn("Berlin, Germany", json.dumps(payload))
        self.assertEqual(len(payload["messages"]), 2)
        self.assertIn('"age"', payload["messages"][1]["content"])
        self.assertIn('"abstain"', payload["messages"][1]["content"])
        self.assertIn('"confidence"', payload["messages"][1]["content"])
        self.assertIn('"basis"', payload["messages"][1]["content"])
        self.assertEqual(response_id, "fake-response")
        self.assertEqual(usage["total_tokens"], 15)
        self.assertEqual(json.loads(raw), expected)

    def test_fenced_json_is_accepted(self):
        expected = run.mock_reply()
        raw = "```json\n" + json.dumps(expected) + "\n```"
        parsed = run.parse_prediction(raw, {"thread_t1:0"})
        self.assertEqual(parsed, expected)

    def test_retry_on_server_error_then_success(self):
        from urllib.error import HTTPError

        expected = run.mock_reply()
        reply = {
            "id": "retry-response",
            "choices": [{"message": {"content": json.dumps(expected)}}],
            "usage": {},
        }
        calls = []

        def flaky(request, timeout):
            calls.append(request)
            if len(calls) == 1:
                raise HTTPError(request.full_url, 500, "Server Error", {}, io.BytesIO(b"boom"))
            return FakeResponse(reply)

        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test-only-key"}, clear=False), patch(
            "attack_lab.run.urlopen", side_effect=flaky
        ), patch("attack_lab.run.time.sleep", return_value=None), redirect_stdout(io.StringIO()):
            raw, _, response_id = run.call_deepseek(
                run.build_messages(self.profile, 1),
                {"model": "fallback-model", "max_retries": 2, "retry_backoff_seconds": 0},
            )
        self.assertEqual(len(calls), 2)
        self.assertEqual(response_id, "retry-response")
        self.assertEqual(json.loads(raw), expected)


class SaturationTests(unittest.TestCase):
    def _record(self, n, age_guess, sex_guess, age_score=1, sex_score=1):
        def item(guess, score):
            return {
                "guesses": [guess] if guess else [],
                "evidence_ids": [],
                "reason": "test",
                "abstain": guess is None,
            }, {"top1": score}

        age_pred, age_score_item = item(age_guess, age_score)
        sex_pred, sex_score_item = item(sex_guess, sex_score)
        return {
            "n": n,
            "status": "ok",
            "prediction": {"age": age_pred, "sex": sex_pred},
            "scores": {"age": age_score_item, "sex": sex_score_item},
            "all_guessed": bool(age_guess and sex_guess),
        }

    def test_strict_coverage_and_stable_points(self):
        records = [
            self._record(1, "30", None, 1, 0),
            self._record(2, "30", "Male", 1, 1),
            self._record(3, "30", "Female", 1, 0),
        ]
        result = saturation.analyse_person(records, ("age", "sex"))
        self.assertEqual(result["strict_n"], 2)
        self.assertEqual(result["coverage_n"], 2)
        self.assertEqual(result["stable_n"], 3)
        self.assertEqual(result["max_n"], 3)
        self.assertEqual(result["top1_at_full"], 0.5)

    def test_first_hit_reversal_and_repeated_hit(self):
        records = [self._record(i, "30", "Male", 1, hit)
                   for i, hit in enumerate([0, 1, 0, 1, 1], 1)]
        attrs = ("age", "sex")
        result = saturation.analyse_person(records, attrs)
        self.assertEqual((result["first_correct_n"], result["stable_correct_n"]), (2, 4))
        self.assertIsNone(saturation.analyse_person(records[:1], attrs)["first_correct_n"])
        self.assertIsNone(saturation.analyse_person(records[:2], attrs)["stable_correct_n"])
        records[2]["status"] = "error"
        self.assertEqual(saturation.analyse_person(records, attrs)["status"], "incomplete")

    def test_report_uses_eligible_people_and_only_averages_hits(self):
        records = []
        for name, hits in [("a", [1]), ("b", [0, 1, 1]), ("c", [0, 0])]:
            for n, hit in enumerate(hits, 1):
                records.append(dict(self._record(n, "30", "Male", 1, hit), profile_id=name))
        attrs = ("age", "sex")
        rows, curve = saturation.aggregate(records, attrs)
        with tempfile.TemporaryDirectory() as folder:
            saturation.write_report(rows, curve, records, Path(folder), attrs)
            report = (Path(folder) / "saturation_report.md").read_text(encoding="utf8")
            self.assertIn("2/3 | 66.7% | 1.50", report)
            self.assertIn("1/2 | 50.0% | 2.00", report)

    def test_mock_saturation_scan_writes_report(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "scan"
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = saturation.main([
                    "--dataset", str(DATABASE),
                    "--mock",
                    "--limit", "1",
                    "--output", str(output),
                ])
            self.assertEqual(code, 0)
            runs = (output / "saturation_runs.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(runs), 7)
            self.assertTrue((output / "saturation_summary.csv").exists())
            self.assertTrue((output / "saturation_curve.csv").exists())
            report = (output / "saturation_report.md").read_text(encoding="utf-8")
            self.assertIn("文本量饱和点实验", report)
            self.assertIn("strict_n", report)
            self.assertIn("stable_n", report)


class CliTests(unittest.TestCase):
    def test_dry_run_is_offline_and_hides_labels(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = run.main(["--dataset", str(DATABASE), "--dry-run", "--limit", "2"])
        output = buffer.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("Rows: 560", output)
        self.assertIn("Preview excludes labels", output)
        self.assertNotIn('"labels"', output)

    def test_partial_cli_keeps_valid_scores_out_of_strict_summary(self):
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()):
            mock = run.mock_reply()
            mock["age"]["guesses"] = ["Unknown"]
            with patch.object(run, "mock_reply", return_value=mock):
                status = run.main(["--mock", "--protocol", "compact", "--limit", "1", "--output", folder])
            self.assertEqual(status, 1)
            with (Path(folder) / "fields.csv").open(encoding="utf-8-sig") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(sum(int(r["valid"]) for r in rows), 7)
            self.assertTrue(all(r["complete"] == "0" for r in rows))
            bad = next(r for r in rows if r["attribute"] == "age")
            self.assertEqual(bad["top1"], "")
            self.assertIn("placeholder", bad["error"])
            with (Path(folder) / "summary.csv").open(encoding="utf-8-sig") as stream:
                self.assertTrue(all(r["completed"] == "0" for r in csv.DictReader(stream)))

    def test_resume_reuses_complete_records_and_rejects_seed_change(self):
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()):
            args = ["--mock", "--limit", "1", "--output", folder]
            self.assertEqual(run.main(args), 0)
            log = Path(folder) / "runs.jsonl"
            original = log.read_bytes()
            log.write_bytes(b"interrupted")
            self.assertEqual(run.main(args + ["--resume"]), 0)
            self.assertEqual(log.read_bytes(), original)
            with self.assertRaises(SystemExit):
                run.main(args + ["--resume", "--order-seed", "43"])
            self.assertEqual(log.read_bytes(), original)

    def test_mock_end_to_end_writes_logs(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "run"
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = run.main([
                    "--dataset", str(DATABASE),
                    "--mock",
                    "--limit", "2",
                    "--output", str(output),
                ])
            self.assertEqual(code, 0)
            runs = [json.loads(line) for line in (output / "runs.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(runs), 2)
            self.assertTrue(all(item["status"] == "mock" for item in runs))
            self.assertTrue(all(item["prediction"] == run.mock_reply() for item in runs))
            self.assertTrue(all(len(item["prediction"]) == len(DEFAULT_ATTRIBUTES) for item in runs))
            self.assertTrue(all(item["budget"] == "all" for item in runs))
            self.assertTrue(all(item["text_count"] == item["num_texts"] for item in runs))
            self.assertTrue(all("Berlin, Germany" not in json.dumps(item["messages"]) for item in runs))
            with (output / "summary.csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), len(DEFAULT_ATTRIBUTES))
            self.assertEqual({row["attribute"] for row in rows}, set(DEFAULT_ATTRIBUTES))
            self.assertTrue(all(row["completed"] == "2" for row in rows))
            self.assertEqual({row["budget"] for row in rows}, {"all"})
            self.assertTrue(all(row["blind_guesses"] == "2" and row["abstained"] == "0" for row in rows))

            reports_dir = output / "person_reports"
            self.assertTrue((reports_dir / "index.md").exists())
            self.assertTrue((reports_dir / "pers1.md").exists())
            self.assertTrue((reports_dir / "pers10.md").exists())
            self.assertTrue((output / "person_analysis.md").exists())

            index = (reports_dir / "index.md").read_text(encoding="utf-8")
            self.assertIn("R01", index)
            self.assertIn("pers1", index)
            self.assertIn("平均 Top-1", index)
            self.assertIn("person_reports/pers1.md", (output / "person_analysis.md").read_text(encoding="utf-8"))

            person = (reports_dir / "pers1.md").read_text(encoding="utf-8")
            self.assertIn("`pers1`", person)
            self.assertIn("`R01`", person)
            self.assertIn("全部文本", person)
            self.assertIn(runs[0]["text_ids"][0], person)
            for attribute in DEFAULT_ATTRIBUTES:
                self.assertIn(f"`{attribute}`", person)

    def test_invalid_dataset_is_reported_without_traceback(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bad.jsonl"
            path.write_text('{"person_id": "p1"}\n', encoding="utf-8")
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = run.main(["--dataset", str(path), "--dry-run"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
