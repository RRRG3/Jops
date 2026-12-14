import unittest

from jobapplier.answers import choose_option, resolve


class TestAnswersAndOptionMatching(unittest.TestCase):
    def setUp(self):
        self.profile = {
            "identity": {
                "first_name": "Alex",
                "last_name": "Example",
                "full_name": "Alex Example",
                "email": "alex@example.com",
                "phone": "+1 (555) 010-0000",
                "phone_country_code": "+1"
            },
            "address": {
                "street": "123 Example Street",
                "city": "San Jose",
                "state": "CA",
                "state_full": "California",
                "postal_code": "95101",
                "country": "United States",
                "country_code": "US"
            },
            "work_authorization": {
                "status": "F-1 student, OPT approval pending",
                "authorized_to_work_us": True,
                "requires_sponsorship_now_or_future": True,
                "requires_sponsorship_answer": "Yes",
                "visa_type": "F-1",
                "stem_opt_eligible": True
            },
            "education": [
                {
                    "school": "San Jose State University",
                    "degree": "Master of Science",
                    "field": "Software Engineering",
                    "start": "2025-01",
                    "end": "2026-08",
                    "gpa": "3.66/4.0"
                }
            ],
            "preferences": {
                "desired_salary": "120000",
                "earliest_start_date": "2026-06-01",
                "open_to_relocate": True,
                "open_to_remote": True
            },
            "voluntary_self_id": {
                "gender": "Male",
                "hispanic_latino": "No",
                "race_ethnicity": "Asian",
                "veteran_status": "I am not a protected veteran",
                "disability_status": "No, I do not have a disability"
            },
            "custom_answers": {
                "why do you want to work here": "Excited about your platform and scalable architecture.",
                "years with python": "4 years"
            }
        }

    def test_choose_option_affirmative_sponsorship(self):
        options = [
            "I will require visa sponsorship now or in the future",
            "I will not require visa sponsorship now or in the future"
        ]
        pick = choose_option("Yes", options)
        self.assertEqual(pick, "I will require visa sponsorship now or in the future")

    def test_choose_option_negative_sponsorship(self):
        options = [
            "I will require visa sponsorship now or in the future",
            "I will not require visa sponsorship now or in the future"
        ]
        pick = choose_option("No", options)
        self.assertEqual(pick, "I will not require visa sponsorship now or in the future")

    def test_choose_option_authorized_to_work(self):
        options = [
            "Yes, I am legally authorized to work in the United States",
            "No, I am not legally authorized to work in the United States"
        ]
        pick = choose_option("Yes", options)
        self.assertEqual(pick, "Yes, I am legally authorized to work in the United States")

    def test_choose_option_gender_synonyms(self):
        options = ["Man", "Woman", "Non-binary", "I prefer not to say"]
        pick_male = choose_option("Male", options)
        self.assertEqual(pick_male, "Man")

        pick_female = choose_option("Female", options)
        self.assertEqual(pick_female, "Woman")

    def test_choose_option_states(self):
        # Full name matching state abbreviation
        pick_abbr = choose_option("California", ["NY", "CA", "TX"])
        self.assertEqual(pick_abbr, "CA")

        # Abbreviation matching full state name
        pick_full = choose_option("CA", ["New York", "California", "Texas"])
        self.assertEqual(pick_full, "California")

    def test_choose_option_veteran_and_disability(self):
        vet_options = [
            "I identify as one or more of the classifications of protected veteran",
            "I am not a protected veteran",
            "I do not wish to answer"
        ]
        pick_vet = choose_option("I am not a protected veteran", vet_options)
        self.assertEqual(pick_vet, "I am not a protected veteran")

    def test_resolve_work_auth_stem_and_opt(self):
        res_stem = resolve("Are you eligible for a 24-month STEM OPT extension?", self.profile)
        self.assertIsNotNone(res_stem)
        self.assertEqual(res_stem.value, "Yes")

        res_opt = resolve("Are you currently on OPT or F-1 status?", self.profile)
        self.assertIsNotNone(res_opt)
        self.assertEqual(res_opt.value, "Yes")

        res_auth = resolve("Are you legally authorized to work in the United States?", self.profile)
        self.assertIsNotNone(res_auth)
        self.assertEqual(res_auth.value, "Yes")

    def test_resolve_split_dates(self):
        res_year = resolve("Graduation Year", self.profile)
        self.assertIsNotNone(res_year)
        self.assertEqual(res_year.value, "2026")

        res_month = resolve("Graduation Month", self.profile)
        self.assertIsNotNone(res_month)
        self.assertIn(res_month.value, ("August", "08"))

        res_start_year = resolve("Start Year", self.profile)
        self.assertIsNotNone(res_start_year)
        self.assertEqual(res_start_year.value, "2025")

    def test_resolve_custom_answers(self):
        res_custom = resolve("Why do you want to work here at this company?", self.profile)
        self.assertIsNotNone(res_custom)
        self.assertEqual(res_custom.value, "Excited about your platform and scalable architecture.")

        res_py = resolve("How many years with Python do you have?", self.profile)
        self.assertIsNotNone(res_py)
        self.assertEqual(res_py.value, "4 years")


if __name__ == "__main__":
    unittest.main()
