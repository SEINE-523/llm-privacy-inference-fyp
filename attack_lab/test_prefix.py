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
