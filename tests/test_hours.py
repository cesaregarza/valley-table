"""Tests for site/hours.py. The strings follow the syntax of the hours field,
and some are taken from it."""

import importlib.util
import pathlib
import unittest
from datetime import date, datetime, timedelta, timezone

SITE = pathlib.Path(__file__).resolve().parent.parent / "site"
spec = importlib.util.spec_from_file_location("valley_hours", SITE / "hours.py")
hours = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hours)

C = "Closed"
N = "not listed"
UNCLEAR = ("unclear",) * 7


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


class WeekTests(unittest.TestCase):
    def check(self, cases):
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(hours.week(raw), tuple(expected))

    def test_blank_is_not_listed(self):
        self.check([("", (N,) * 7), ("   ", (N,) * 7), (None, (N,) * 7)])

    def test_daily(self):
        self.check([
            ("Daily 7:00 AM–3:00 PM", ("7 am–3 pm",) * 7),
            ("Daily 11 a.m.–8 p.m.", ("11 am–8 pm",) * 7),
            ("Daily 4:00–11:00 pm", ("4–11 pm",) * 7),
            ("Listed daily, 5:00 p.m.–12:00 a.m.", ("5 pm–midnight",) * 7),
            ("Daily 11 am–9 pm", ("11 am–9 pm",) * 7),
            ("Daily 7am–10pm (listed)", ("7 am–10 pm",) * 7),
            ("Daily 7am–3pm, per hours listings", ("7 am–3 pm",) * 7),
            ("Daily noon–10pm, according to the restaurant site",
             ("noon–10 pm",) * 7),
            ("Daily noon–10pm, according to the restaurant site.",
             ("noon–10 pm",) * 7),
        ])

    def test_day_groups(self):
        self.check([
            ("Mon–Sat 6:30am–8pm · Sun 7am–7pm",
             ("6:30 am–8 pm",) * 6 + ("7 am–7 pm",)),
            ("Sun–Thu 11 a.m.–9 p.m. · Fri–Sat 11 a.m.–11 p.m.",
             ("11 am–9 pm",) * 4 + ("11 am–11 pm",) * 2 + ("11 am–9 pm",)),
            ("Mon, Wed–Thu 11:30am–10:30pm · Fri–Sat 11:30am–11:30pm · "
             "Sun 2:00pm–10:30pm · Tue closed",
             ("11:30 am–10:30 pm", C, "11:30 am–10:30 pm", "11:30 am–10:30 pm",
              "11:30 am–11:30 pm", "11:30 am–11:30 pm", "2–10:30 pm")),
            ("Monday–Friday 7:00 am–3:00 pm · closed Saturday–Sunday",
             ("7 am–3 pm",) * 5 + (C, C)),
            ("Mon–Fri 8am–3pm · closed weekends", ("8 am–3 pm",) * 5 + (C, C)),
            ("Mon–Sat 7 am–3 pm, Sun closed (directory)",
             ("7 am–3 pm",) * 6 + (C,)),
            ("Mon-Fri 9am-5pm", ("9 am–5 pm",) * 5 + (N, N)),
            ("Monday through Friday 9am to 5pm", ("9 am–5 pm",) * 5 + (N, N)),
            ("Mon–Fri: 9am–5pm · Sat: 10am–2pm",
             ("9 am–5 pm",) * 5 + ("10 am–2 pm", N)),
            ("Mon–Fri, 7am–9pm · Sat–Sun, 9am–9pm",
             ("7 am–9 pm",) * 5 + ("9 am–9 pm",) * 2),
            ("Mon–Thu and Sun 8am–9pm · Fri–Sat 8am–11pm",
             ("8 am–9 pm",) * 4 + ("8 am–11 pm",) * 2 + ("8 am–9 pm",)),
        ])

    def test_week_wraps(self):
        self.check([
            ("Fri–Mon 5pm–10pm", ("5–10 pm", N, N, N, "5–10 pm", "5–10 pm",
                                  "5–10 pm")),
            ("Tue–Sat 7am–3pm · Sun–Mon closed",
             (C,) + ("7 am–3 pm",) * 5 + (C,)),
        ])

    def test_noon_midnight_and_overnight(self):
        self.check([
            ("Sun 12:00–9:00 pm · Mon–Thu 11:30 am–9:00 pm · "
             "Fri 11:30 am–9:30 pm · Sat 12:00–9:30 pm",
             ("11:30 am–9 pm",) * 4 + ("11:30 am–9:30 pm", "noon–9:30 pm",
                                       "noon–9 pm")),
            ("Tue–Wed 12pm–12am · Thu–Sat 12pm–2am · Sun 11am–12am · Mon closed",
             (C, "noon–midnight", "noon–midnight", "noon–2 am", "noon–2 am",
              "noon–2 am", "11 am–midnight")),
            ("Sun–Thu 6–10 pm, Fri–Sat 6 pm–1 am",
             ("6–10 pm",) * 4 + ("6 pm–1 am",) * 2 + ("6–10 pm",)),
            ("Sun–Thu 11am–1am · Fri–Sat 11am–4am (third-party listing)",
             ("11 am–1 am",) * 4 + ("11 am–4 am",) * 2 + ("11 am–1 am",)),
        ])

    def test_split_shifts(self):
        self.check([
            ("Wed–Sat 11am–2pm and 5–9pm · Sun 11am–2pm and 5–8pm · Mon–Tue closed",
             (C, C) + ("11 am–2 pm, 5–9 pm",) * 4 + ("11 am–2 pm, 5–8 pm",)),
            ("Tue–Thu 11am–3pm and 5pm–2am · Fri 3pm–midnight · "
             "Sat noon–midnight · Sun noon–midnight · Monday not listed",
             (N,) + ("11 am–3 pm, 5 pm–2 am",) * 3
             + ("3 pm–midnight", "noon–midnight", "noon–midnight")),
            ("Mon–Fri 11am–2pm · Thu 5pm–7:15pm · Fri 5pm–8pm",
             ("11 am–2 pm",) * 3 + ("11 am–2 pm, 5–7:15 pm",
                                    "11 am–2 pm, 5–8 pm", N, N)),
            ("Daily 7:30 am–2 pm, 5–9 pm", ("7:30 am–2 pm, 5–9 pm",) * 7),
        ])

    def test_partial_schedule_is_not_closed(self):
        self.check([
            ("Wednesday–Friday, 11 a.m.–2 p.m., per the restaurant’s Square pages.",
             (N, N) + ("11 am–2 pm",) * 3 + (N, N)),
            ("Mon–Fri 6:30am–8pm · Sat 7am–2pm · Sunday hours unknown",
             ("6:30 am–8 pm",) * 5 + ("7 am–2 pm", N)),
        ])

    def test_open_24_hours(self):
        self.check([
            ("Open 24 hours", ("24 hours",) * 7),
            ("  Open 24 hours  ", ("24 hours",) * 7),
        ])

    def test_other_round_the_clock_wording_is_unclear(self):
        cases = [
            "open 24 hours",
            "OPEN 24 HOURS",
            "Open 24 Hours",
            "Open  24 hours",
            "Open 24 hours.",
            "Open 24 hours daily",
            "Daily 24 hours",
            "Open 24/7",
            "24/7",
            "12am-12am",
            "Daily 12am–12am",
            "Daily midnight–midnight",
            "Mon–Fri open 24 hours",
            "Open 24 hours · Sun closed",
            "Fri–Sat 24 hours · Sun–Thu 6am–11pm",
            "Open 24 hours (directory listing)",
            "Open 24 hours, per the restaurant site",
            "Open 24 hours except holidays",
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertEqual(hours.week(raw), UNCLEAR)

    def test_unclear(self):
        cases = [
            "Restaurant site lists daily 4pm–11pm · another listing says Sunday closed",
            "Approximately 7 a.m.–8 p.m.",
            "Daily 7am–3pm · listings conflict",
            "Mon–Sat 7am–3pm (uncertain)",
            "Daily 6am–3pm · buffet Mon–Thu 11:30am–2pm",
            "Daily 7 AM–7 PM · kitchen closes at 3 PM",
            "Mon–Fri 11am–9pm · Sat noon–4pm (dinner)",
            "Daily 11am–9pm (listing shows closed Mondays)",
            "Daily 6am–3pm per restaurant website. Kitchen closes early Sundays.",
            "Mon–Sat 11am–1am · Sun 2pm–1am, per Postmates",
            "Daily, 5:00 p.m.–2:45 a.m. (Uber Eats listing)",
            "Online ordering Mon–Sat 11 a.m.–6:30 p.m.",
            "8 a.m.–7:40 p.m.",
            "Restaurant hours listed as 11am–7pm · days not specified.",
            "Dec 15, 2026 only — closes at 3 pm.",
            "Mon–Sat 7am–3pm · 2 locations",
            "<script>alert(1)</script>",
            "Sunday not listed",
            "Mon–Fri closed",
            "Daily",
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertEqual(hours.week(raw), UNCLEAR)

    def test_conflicts_and_bad_times_are_unclear(self):
        cases = [
            "Daily 11am–9pm · Sun closed",
            "Mon–Fri 9am–5pm · Wed 1pm–6pm",
            "Mon–Fri 9am–2pm and 2pm–6pm",
            "Mon 9am–5pm · Mon not listed",
            "Mon–Fri 9–5",
            "Daily 11–2 pm",
            "Daily 6–midnight",
            "Daily 9am–9am",
            "Daily 2pm–11am",
            "Daily 13pm–2pm",
            "Daily 9:75am–2pm",
            "Mon–Mon 9am–5pm",
            "Mon–Sat 7am–3pm Sun 8am–2pm",
            "Mon–Fri 9am–",
            "Daily " + "9am–5pm, " * 40,
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertEqual(hours.week(raw), UNCLEAR)


class LocalDateTests(unittest.TestCase):
    def test_returns_a_date(self):
        self.assertIsInstance(hours.local_date(), date)

    def test_late_utc_evening_is_still_yesterday(self):
        self.assertEqual(hours.local_date(utc(2026, 12, 18, 3)), date(2026, 12, 17))
        self.assertEqual(hours.local_date(utc(2026, 12, 18, 6)), date(2026, 12, 18))
        self.assertEqual(hours.local_date(utc(2026, 7, 1, 4, 30)), date(2026, 6, 30))
        self.assertEqual(hours.local_date(utc(2026, 7, 1, 5)), date(2026, 7, 1))

    def test_fallback_boundaries(self):
        cdt, cst = timedelta(hours=-5), timedelta(hours=-6)
        cases = [
            (utc(2026, 3, 8, 7, 59), cst),
            (utc(2026, 3, 8, 8), cdt),
            (utc(2026, 11, 1, 6, 59), cdt),
            (utc(2026, 11, 1, 7), cst),
            (utc(2027, 3, 14, 7, 59), cst),
            (utc(2027, 3, 14, 8), cdt),
            (utc(2027, 11, 7, 6, 59), cdt),
            (utc(2027, 11, 7, 7), cst),
            (utc(2026, 12, 18, 3), cst),
        ]
        for now, offset in cases:
            with self.subTest(now=now):
                self.assertEqual(hours._central_fallback(now).utcoffset(), offset)
        self.assertEqual(hours._central_fallback(utc(2026, 12, 18, 3)).date(),
                         date(2026, 12, 17))

    def test_fallback_matches_tzdata(self):
        if hours._CENTRAL is None:
            self.skipTest("tzdata for America/Chicago is not available")
        now = utc(2026, 1, 1)
        while now < utc(2028, 1, 1):
            with self.subTest(now=now):
                self.assertEqual(hours._central_fallback(now).utcoffset(),
                                 now.astimezone(hours._CENTRAL).utcoffset())
            now += timedelta(hours=1)


if __name__ == "__main__":
    unittest.main()
