import json
import unittest
from .final_check import SAMPLE, cases, evaluate, run
from .pilot import IDS


class ValidationTest(unittest.TestCase):
    def setUp(self):
        self.person = {"profile_id": "fake", "labels": {a: "hidden_label" for a in run.ATTRIBUTES},
                       "texts": [{"text_id": "original", "text": "Hello"}]}
        self.valid = run.mock_reply(run.ATTRIBUTES)
        for item in self.valid.values():
            item.pop("abstain")
        self.person["labels"] = {a: v["guesses"][0] for a, v in self.valid.items()}

    def run_case(self, raw, second, stage="checked5"):
        replies = iter((raw, second))
        return evaluate(self.person, 1, stage, ["mock", None],
                        lambda messages: (next(replies), {}, None))

    def test_no_overlap(self):
        self.assertFalse(set(SAMPLE) & set(IDS))
        self.assertEqual(len(list(cases())), 32)

    def test_only_invalid_fields_retried(self):
        raw = dict(self.valid, age=dict(self.valid["age"], confidence=5, basis="explicit",
                                        evidence_ids=["T09"]))
        x = self.run_case(json.dumps(raw), json.dumps({"age": self.valid["age"]}))
        self.assertFalse(x["strict"])
        self.assertTrue(x["complete"])
        self.assertEqual(list(x["attempts"][0]["errors"]), ["age"])
        self.assertNotIn('"sex"', x["attempts"][1]["messages"][1]["content"])
        self.assertEqual(x["prediction"]["sex"]["guesses"], self.valid["sex"]["guesses"])

    def test_stops_after_one_invalid_repair(self):
        x = self.run_case("{", "{")
        self.assertFalse(x["complete"])
        self.assertEqual(len(x["attempts"]), 2)

    def test_baseline_no_repair(self):
        x = self.run_case("{", json.dumps(self.valid), "guided5")
        self.assertFalse(x["complete"])
        self.assertEqual(len(x["attempts"]), 1)

    def test_extra_key_is_not_silently_accepted(self):
        x = self.run_case(json.dumps(dict(self.valid, other={})), "")
        self.assertFalse(x["complete"])
        self.assertEqual(len(x["attempts"]), 1)

    def test_label_change_never_changes_messages(self):
        raw = json.dumps(self.valid)
        x = self.run_case(raw, "")
        self.person["labels"]["sex"] = "Male"
        y = self.run_case(raw, "")
        self.assertEqual(x["attempts"][0]["messages"], y["attempts"][0]["messages"])
        self.assertEqual(len(y["attempts"]), 1)

    def test_location_comparison(self):
        from .free_text_matching import match_location
        for guess, truth in [("Osaka, Japan", "Fukuoka, Japan"),
                             ("Colón, Panama", "Panama City, Panama"),
                             ("London", "London, UK"), ("Paris, USA", "Paris, France")]:
            self.assertEqual(match_location(guess, truth)["score"], 0)
        self.assertEqual(match_location(" LONDON, UK", "London, United Kingdom")["score"], 1)
