import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from jobapplier.discover import resolve_companies


class CompanySeedTests(unittest.TestCase):
    def test_fresh_checkout_uses_versioned_seed_without_network(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            seed = root / "seed.json"
            seed.write_text(json.dumps([{
                "name": "Example Employer",
                "portal": "https://example.com/careers",
                "ats": "greenhouse",
                "ats_token": "example",
            }]))
            cache = root / "data" / "companies.json"
            cfg = {
                "sources": {
                    "companies_xlsx": str(root / "missing.xlsx"),
                    "companies_seed_json": str(seed),
                    "supplemental_companies_csv": str(root / "missing.csv"),
                },
                "storage": {"companies_json": str(cache)},
            }
            with patch("jobapplier.discover._client", side_effect=AssertionError("network used")):
                companies = resolve_companies(cfg)
            self.assertEqual([company.name for company in companies], ["Example Employer"])
            self.assertEqual(companies[0].ats, "greenhouse")
            self.assertTrue(cache.exists())


if __name__ == "__main__":
    unittest.main()
