import unittest

from app.filters import format_comp, matches_pay
from app.listing_parser import _parse_comp


MIN_CTC = 10
MIN_STIPEND = 50_000


def parse(text: str) -> dict:
    return _parse_comp(text)


def passes(listing: dict) -> bool:
    return matches_pay(
        listing,
        min_ctc_lpa=MIN_CTC,
        min_stipend_monthly=MIN_STIPEND,
    )


class ParseCompTests(unittest.TestCase):
    def test_ctc_range_uses_upper_bound(self):
        listing = parse("CTC - 20-35 LPA")
        self.assertEqual(listing["comp_type"], "ctc")
        self.assertEqual(listing["ctc_min_lpa"], 20)
        self.assertEqual(listing["ctc_max_lpa"], 35)
        self.assertTrue(passes(listing))

    def test_ctc_range_with_spaces(self):
        listing = parse("CTC - 15 - 30 LPA")
        self.assertEqual(listing["ctc_min_lpa"], 15)
        self.assertEqual(listing["ctc_max_lpa"], 30)
        self.assertTrue(passes(listing))

    def test_salary_monthly_range_uses_upper_bound(self):
        listing = parse("Salary - 40,000 - 80,000/month")
        self.assertEqual(listing["comp_type"], "stipend")
        self.assertEqual(listing["stipend_min_monthly"], 40_000)
        self.assertEqual(listing["stipend_max_monthly"], 80_000)
        self.assertTrue(passes(listing))
        self.assertEqual(format_comp(listing), "₹40,000–₹80,000/month")

    def test_salary_below_stipend_threshold_fails(self):
        listing = parse("Salary - ₹30,000/month")
        self.assertEqual(listing["stipend_max_monthly"], 30_000)
        self.assertFalse(passes(listing))

    def test_ctc_competitive_passes(self):
        listing = parse("CTC - Competitive")
        self.assertEqual(listing["comp_type"], "competitive")
        self.assertIsNone(listing["ctc_max_lpa"])
        self.assertTrue(passes(listing))
        self.assertEqual(format_comp(listing), "Competitive")

    def test_no_pay_line_passes_as_unlisted(self):
        listing = parse("Company - Startup\nRole - Software Engineer\nLocation - Remote")
        self.assertEqual(listing["comp_type"], "unlisted")
        self.assertIsNone(listing["ctc_max_lpa"])
        self.assertIsNone(listing["stipend_max_monthly"])
        self.assertTrue(passes(listing))
        self.assertEqual(format_comp(listing), "Not listed")

    def test_stipend_lakh_range_monthly(self):
        listing = parse("Stipend - ₹6–8 Lakh/month")
        self.assertEqual(listing["comp_type"], "stipend")
        self.assertEqual(listing["stipend_min_monthly"], 600_000)
        self.assertEqual(listing["stipend_max_monthly"], 800_000)
        self.assertTrue(passes(listing))

    def test_ctc_lakh_crore_per_annum(self):
        listing = parse("CTC - 50 Lakh - 1 Crore per annum")
        self.assertEqual(listing["comp_type"], "ctc")
        self.assertEqual(listing["ctc_min_lpa"], 50)
        self.assertEqual(listing["ctc_max_lpa"], 100)
        self.assertTrue(passes(listing))

    def test_low_stipend_range_fails(self):
        listing = parse("Stipend - 25,000 - 30,000/month")
        self.assertEqual(listing["stipend_max_monthly"], 30_000)
        self.assertFalse(passes(listing))

    def test_existing_stipend_formats_still_parse(self):
        cases = [
            ("Stipend - 60,000/month", 60_000, True),
            ("Stipend - ₹50,000/month", 50_000, False),
            ("Stipend - ₹30,000–40,000/month", 40_000, False),
            ("Stipend - ₹1,00,000/month (₹25 LPA PPO)", 100_000, True),
        ]
        for text, expected_max, should_pass in cases:
            with self.subTest(text=text):
                listing = parse(text)
                self.assertEqual(listing["comp_type"], "stipend")
                self.assertEqual(listing["stipend_max_monthly"], expected_max)
                self.assertEqual(passes(listing), should_pass)

    def test_package_and_negotiable_aliases(self):
        package = parse("Package - 12 LPA")
        self.assertEqual(package["ctc_max_lpa"], 12)
        self.assertTrue(passes(package))

        negotiable = parse("Salary - Negotiable")
        self.assertEqual(negotiable["comp_type"], "competitive")
        self.assertTrue(passes(negotiable))


if __name__ == "__main__":
    unittest.main()
