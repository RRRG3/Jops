import unittest

from jobapplier.match import _years_required
from jobapplier.models import Job


class ExperienceRangeTests(unittest.TestCase):
    def years(self, description):
        return _years_required(Job(company="Example", title="Software Engineer", url="https://example.com/job", description=description))

    def test_ignored_large_range_does_not_crash(self):
        self.assertIsNone(self.years("Company history spans 30-40 years."))

    def test_large_range_preserves_actual_requirement(self):
        self.assertEqual(self.years("Company history spans 30-40 years. Requires 3 years experience."), 3)

    def test_normal_range_keeps_existing_upper_bound(self):
        self.assertEqual(self.years("Requires 3-5 years experience."), 5)

    def test_range_with_one_ignored_endpoint(self):
        self.assertEqual(self.years("20-30 years experience."), 20)
