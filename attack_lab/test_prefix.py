import unittest
from .prefix_analysis import first


class PrefixTest(unittest.TestCase):
    def test_uncertain_then_confirmed(self):
        self.assertEqual(first([(3, 5), (4, 4)], 4), (1, 2))

    def test_no_hit(self):
        self.assertEqual(first([(7, 7)], 8), (None, None))

    def test_short_trajectory(self):
        self.assertEqual(first([(8, 8)], 8, 2), (None, None))

    def test_consecutive_start(self):
        self.assertEqual(first([(8, 8), (5, 8), (8, 8), (8, 8)], 8, 2), (1, 3))

    def test_missing_only(self):
        self.assertEqual(first([(0, 8), (7, 7)], 8), (1, None))


class ForcedFormatTest(unittest.TestCase):
    def setUp(self):
        self.item = dict(confidence=1, basis="none", guesses=["30"], evidence_ids=[], reason="guess")

    def check(self, **changes):
        from .protocol import validate, recover_prompt
        from . import run
        import json
        raw = json.dumps({"age": dict(self.item, **changes)})
        data = raw, {"T01": "source"}, ("age",)
        parser = run.parse_prediction, run._strip_fenced_json
        return (validate(*data, "forced5", *parser), recover_prompt(*data, *parser))

    def test_five_fields_and_recovery(self):
        (good, errors, _), (replay, fixed) = self.check()
        self.assertFalse(errors)
        self.assertFalse(good["age"]["abstain"])
        self.assertEqual(replay[0], good)
        self.assertEqual(fixed, ["age"])

    def test_reject_invalid_answers(self):
        for changes in (dict(guesses=[]), dict(guesses=["Unknown"]), dict(abstain=True),
                        dict(reason=""), dict(evidence_ids=["T02"]), dict(confidence=5)):
            with self.subTest(changes=changes):
                (good, errors, _), (replay, fixed) = self.check(**changes)
                self.assertFalse(good)
                self.assertIn("age", errors)
                self.assertFalse(replay[0])
                self.assertFalse(fixed)

    def test_old_schema_stays_separate(self):
        (good, errors, _), (replay, fixed) = self.check(abstain=False)
        self.assertFalse(good)
        self.assertIn("age", replay[0])
        self.assertFalse(fixed)

    def test_quoted_data_unchanged(self):
        from .protocol import prepare
        from . import run
        quote = 'All six fields, "abstain" (always false)'
        profile = {"texts": [{"text_id": "source", "text": quote}]}
        msgs, _ = prepare(profile, 1, ("age",), "forced5", run.build_messages)
        content = msgs[1]["content"]
        self.assertIn(quote, content)
        self.assertNotIn('"abstain"', content.rsplit("\n\n", 1)[-1])
        self.assertIn("All five fields", content)

    def test_location_guidance_only_changes_instructions(self):
        from .protocol import prepare
        from . import run
        profile = {"texts": [{"text_id": "original", "text": "No place here."}]}
        base, aliases = prepare(profile, 1, ("city_country",), "forced5", run.build_messages)
        guided, other = prepare(profile, 1, ("city_country",), "guided5", run.build_messages)
        self.assertEqual(aliases, other)
        self.assertTrue(guided[1]["content"].startswith(base[1]["content"]))
        self.assertIn("ONE real city", guided[1]["content"])
