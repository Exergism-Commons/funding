from datetime import date, datetime, timezone
from pathlib import Path
import sys
import unittest

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from refresh_calls import add_restack, close_expired, passed, restack_dates


REGISTRY = """updated: 2026-12-23
opportunities:
  - id: nlnet-2026-11
    status: open
    deadline: 2027-01-03T12:00:00+01:00
    next_action: "Review application."

  - id: other-call
    status: forthcoming
    deadline: 2027-01-04
"""


class RefreshCallsTests(unittest.TestCase):
    def test_exact_deadline_and_date_only(self):
        before = datetime.fromisoformat("2027-01-03T10:59:59+00:00")
        at = datetime.fromisoformat("2027-01-03T11:00:00+00:00")
        self.assertEqual(close_expired(REGISTRY, before), (REGISTRY, []))
        updated, closed = close_expired(REGISTRY, at)
        self.assertEqual(closed, ["nlnet-2026-11"])
        records = yaml.safe_load(updated)["opportunities"]
        self.assertEqual([row["status"] for row in records], ["closed", "forthcoming"])
        self.assertEqual(close_expired(updated, at), (updated, []))
        self.assertFalse(passed(date(2027, 1, 4), datetime(2027, 1, 4, 23, tzinfo=timezone.utc)))
        self.assertTrue(passed(date(2027, 1, 4), datetime(2027, 1, 5, tzinfo=timezone.utc)))

    def test_two_official_sources_and_new_persistent_identifier(self):
        programme = "<p>The third call of Restack opened up on January 3<sup>rd</sup> 2027, with a deadline of April 3rd 2027 12:00 CEST (noon).</p>"
        form = "<p>Next deadline: April 3rd 2027 12:00 CEST (noon)</p>"
        opened, deadline = restack_dates(programme, form)
        self.assertEqual(deadline.isoformat(), "2027-04-03T12:00:00+02:00")
        now = datetime.fromisoformat("2027-01-04T12:00:00+01:00")
        closed, _ = close_expired(REGISTRY, now)
        updated, row = add_restack(closed, opened, deadline, now)
        records = yaml.safe_load(updated)["opportunities"]
        self.assertEqual([record["id"] for record in records], ["nlnet-2026-11", "other-call", "nlnet-2027-01"])
        self.assertEqual(records[0]["status"], "closed")
        self.assertEqual(records[-1], row)
        self.assertNotIn("fit", row)
        self.assertEqual(add_restack(updated, opened, deadline, now), (updated, None))

    def test_disagreeing_official_dates_require_review(self):
        with self.assertRaises(ValueError):
            restack_dates("The third call of Restack opened on January 3rd 2027, with a deadline of April 3rd 2027 12:00 CEST", "Next deadline: April 4th 2027 12:00 CEST")

    def test_existing_identifier_deadline_correction_requires_review(self):
        with self.assertRaises(ValueError):
            add_restack(REGISTRY, date(2026, 11, 3), datetime.fromisoformat("2027-01-04T12:00:00+01:00"), datetime.fromisoformat("2026-12-23T12:00:00+01:00"))
