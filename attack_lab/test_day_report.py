import unittest
from .day_report import trajectory, thresholds, ci, ATTR


def sample(hits, valid=8):
    row = dict(hits=hits, valid=valid, complete=valid==8)
    row.update({k: int(i < hits) if i < valid else None for i, k in enumerate(ATTR)})
    return row


class TrajectoryTests(unittest.TestCase):
    def test_disjoint_ever_and_simultaneous(self):
        left, right = sample(7), sample(7)
        right[ATTR[0]], right[ATTR[-1]] = 0, 1
        r = trajectory([left, right])
        self.assertEqual((r["ever"], r["peak"], r["gains"], r["losses"]), (8,7,1,1))
        self.assertIsNone(r["confirmed_8"])

    def test_bounds_complete_and_short(self):
        a = trajectory([sample(8)])
        b = trajectory([sample(7,7), sample(8)])
        c = trajectory([sample(7), sample(8), sample(8)])
        single, twice = thresholds([a,b,c])[-2:]
        self.assertEqual((single["complete"], single["reached"], single["average"]), (2,2,1.5))
        self.assertEqual((twice["eligible"], twice["possible"], twice["confirmed"]), (2,2,1))
        self.assertEqual(twice["median"], 2)

    def test_missing_does_not_count_as_wrong_transition(self):
        r = trajectory([sample(8), sample(0,0), sample(0)])
        self.assertEqual((r["losses"],r["adjacent"]), (0,0))
        self.assertEqual(ci([0,0]), [0,0,0])

    def test_brace_only(self):
        from .day_report import brace_only
        import json
        from . import run
        mock = run.mock_reply(ATTR)
        for item in mock.values():
            item.pop("abstain")
        raw = json.dumps(mock)
        self.assertEqual(len(brace_only(raw[:-1], {})[0]), 8)
        self.assertFalse(brace_only(raw[:-2], {})[0])
        self.assertFalse(brace_only(raw + "}", {})[0])
