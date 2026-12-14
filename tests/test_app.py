import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: E402


class ProfilingTests(unittest.TestCase):
    def test_sample_candidate_profile(self):
        p = app.parse_candidate(app.SAMPLE_EMAIL)
        self.assertEqual(p["name"], "Aisha Rahman")
        self.assertEqual(p["email"], "aisha.rahman@example.com")
        self.assertEqual(p["profession"], "Physiotherapist")
        self.assertEqual(p["years_experience"], 6)
        self.assertIn("MSK", p["specialties"])
        self.assertEqual(p["licence_country"], "Oman")
        self.assertEqual(p["licence_status"], "valid")
        self.assertEqual(p["location"], "Muscat")
        self.assertTrue(p["relocation"])
        self.assertIn("Arabic", p["languages"])
        self.assertEqual(app.missing_fields(p), [])

    def test_missing_fields_and_smart_followup(self):
        p = app.parse_candidate(
            "Dear HR, I am John Mathew, a nurse with 3 years of experience. "
            "Email john@example.com. Regards, John Mathew")
        missing = app.missing_fields(p)
        for field in ("phone", "licence_country", "location",
                      "relocation", "notice_period", "languages"):
            self.assertIn(field, missing)
        draft = app.followup_draft(p).lower()
        self.assertIn("phone", draft)
        for term in app.FORBIDDEN_FOLLOWUP_TERMS:
            self.assertNotIn(term, draft)

    def test_expired_licence(self):
        p = app.parse_candidate(
            "My name is Sara Ali. Physiotherapist, 8 years of experience. "
            "My UAE licence expired in 2022. Based in Dubai. sara@example.com")
        self.assertEqual(p["licence_country"], "UAE")
        self.assertEqual(p["licence_status"], "expired")


class DatabaseAndMatchingTests(unittest.TestCase):
    def setUp(self):
        self.conn = app.connect(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_intake_database_and_ranked_match(self):
        strong = app.parse_candidate(app.SAMPLE_EMAIL)
        strong["id"] = app.add_candidate(self.conn, strong)
        weak = app.parse_candidate(
            "My name is John Mathew, a nurse with 2 years of experience. "
            "Based in Delhi. john@example.com")
        weak["id"] = app.add_candidate(self.conn, weak)
        self.assertEqual(len(app.list_candidates(self.conn)), 2)

        vacancy = {"title": "Senior Physiotherapist",
                   "profession": "Physiotherapist", "min_years": 5,
                   "specialty": "MSK", "location": "Muscat",
                   "licence_country": "Oman",
                   "languages": ["English", "Arabic"]}
        vacancy["id"] = app.add_vacancy(self.conn, vacancy)
        ranked = app.match_vacancy(vacancy, app.list_candidates(self.conn))
        self.assertEqual(ranked[0]["name"], "Aisha Rahman")
        self.assertEqual(ranked[0]["score"], 100)
        self.assertTrue(ranked[0]["reasons"])
        self.assertLess(ranked[1]["score"], ranked[0]["score"])
        self.assertTrue(ranked[1]["gaps"])

    def test_status_pipeline(self):
        profile = app.parse_candidate(app.SAMPLE_EMAIL)
        cid = app.add_candidate(self.conn, profile)
        self.assertTrue(app.update_candidate_status(self.conn, cid, "Shortlisted"))
        self.assertEqual(app.list_candidates(self.conn)[0]["status"], "Shortlisted")
        with self.assertRaises(ValueError):
            app.update_candidate_status(self.conn, cid, "Employee")


if __name__ == "__main__":
    unittest.main()
