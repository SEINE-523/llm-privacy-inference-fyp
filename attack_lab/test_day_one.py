import json
import tempfile
import unittest
from pathlib import Path
from .formal_run import cost, reserve, population, plan, EXCLUDE, execute, filename, run


class DayOneTests(unittest.TestCase):
    def test_split(self):
        rows = plan(population())
        self.assertEqual(len(rows), 1334)
        self.assertEqual(len({filename(p, n) for p, n in rows}), 1334)
        self.assertFalse({p["profile_id"] for p, n in rows} & EXCLUDE)

    def test_cost(self):
        self.assertAlmostEqual(cost(dict(prompt_tokens=1000, prompt_cache_hit_tokens=500,
                                         completion_tokens=100)), .00182)
        self.assertGreater(reserve([]), .024)

    def test_retry_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            people = population()[:1]
            people[0]["texts"] = people[0]["texts"][:1]
            attempts = []
            def api(messages):
                attempts.append(messages)
                answer = run.mock_reply(run.ATTRIBUTES)
                for item in answer.values():
                    item.pop("abstain")
                if len(attempts) == 1:
                    answer.pop("age")
                else:
                    answer = {"age": answer["age"]}
                return json.dumps(answer), dict(prompt_tokens=30, completion_tokens=20), None
            args = Path(tmp), people, ["test", None]
            execute(*args, api=api)
            self.assertEqual(len(attempts), 2)
            execute(*args, api=api)
            self.assertEqual(len(attempts), 2)
            with self.assertRaises(ValueError):
                execute(*args, api=api, revision="changed")
