import json
import unittest

from jobapplier.fill import Filler
from jobapplier.runner import Runner


PROFILE = {
    "documents": {
        "resume": "/tmp/default.pdf",
        "resumes": {
            "swe_newgrad": "/tmp/software.pdf",
            "data_platform": "/tmp/data.pdf",
            "ml_ai": "/tmp/ml.pdf",
        },
    }
}


class ResumeSelectionTest(unittest.TestCase):
    def test_auto_uses_role_family_resume(self):
        job = {"reasons": json.dumps(["family=data_platform", "title matches Data Engineer"])}
        filler = Filler(PROFILE, {}, resume_key="auto")

        path, source = filler._resume_for_job(job)

        self.assertEqual(path.name, "data.pdf")
        self.assertEqual(source, "documents.resumes.data_platform")

    def test_manual_resume_overrides_role_family(self):
        job = {"reasons": json.dumps(["family=data_platform", "title matches Data Engineer"])}
        filler = Filler(PROFILE, {}, resume_key="ml_ai")

        path, source = filler._resume_for_job(job)

        self.assertEqual(path.name, "ml.pdf")
        self.assertEqual(source, "documents.resumes.ml_ai")

    def test_default_resume_can_be_forced(self):
        job = {"reasons": json.dumps(["family=data_platform", "title matches Data Engineer"])}
        filler = Filler(PROFILE, {}, resume_key="default")

        path, source = filler._resume_for_job(job)

        self.assertEqual(path.name, "default.pdf")
        self.assertEqual(source, "documents.resume")

    def test_role_filter_matches_only_selected_family(self):
        data_row = {"reasons": json.dumps(["family=data_platform"])}
        swe_row = {"reasons": json.dumps(["family=swe_newgrad"])}

        self.assertTrue(Runner._matches_role(data_row, "data_platform"))
        self.assertFalse(Runner._matches_role(swe_row, "data_platform"))
        self.assertTrue(Runner._matches_role(swe_row, ""))


if __name__ == "__main__":
    unittest.main()
