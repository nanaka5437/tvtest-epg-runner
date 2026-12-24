import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from tvtest_epg_runner import edcb
from tvtest_epg_runner.edcb import EdcbClient, Reservation, free_until, tuner_count_for


def query(client, *tuners):
    """Run the real query against a canned EnumTunerReserveInfo answer."""
    body = "".join(
        f"<tuner><tunerID>{tuner_id}</tunerID><tunerName>{name}</tunerName>{inner}</tuner>"
        for tuner_id, name, inner in tuners)
    response = SimpleNamespace(
        content=f"<entry>{body}</entry>".encode("utf-8"), raise_for_status=lambda: None)
    with mock.patch.object(edcb.requests, "get", return_value=response):
        return client.enum_tuner_reserve()


def booking(start, duration):
    return (f"<reserveinfo><ID>1</ID><startDate>{start:%Y/%m/%d}</startDate>"
            f"<startTime>{start:%H:%M:%S}</startTime>"
            f"<duration>{duration}</duration></reserveinfo>")


class TunerCountTests(unittest.TestCase):
    def test_overlapping_margins_on_one_tuner_leave_another_free(self):
        now = datetime.now()
        later = now + timedelta(seconds=30)
        end = now + timedelta(minutes=1)
        bookings = [Reservation("1", "", now, end, "1", "D.dll"),
                    Reservation("2", "", now, end, "1", "D.dll"),
                    Reservation("3", "", later, end, "2", "D.dll")]
        self.assertEqual(free_until(bookings, 2, "D.dll", now, guard=5), (25, bookings[2]))
        self.assertEqual(free_until(bookings, 2, "D.dll", now, needed=2)[0], 0)

    def test_incomplete_tuner_does_not_hide_other_drivers(self):
        now = datetime(2026, 1, 1, 12)
        good = ("1", "A.dll", booking(now + timedelta(minutes=30), 3600))
        for broken, expected in ((("", "B.dll", ""), 0), (("2", "", ""), None)):
            with self.subTest(broken=broken):
                with self.assertLogs(edcb.logger, "WARNING"):
                    reservations, counts = query(EdcbClient(""), good, broken)
                self.assertEqual(tuner_count_for(counts, "B.dll"), expected)
                window, blocker = free_until(
                    reservations, tuner_count_for(counts, "A.dll"), "A.dll", now)
                self.assertEqual((window, blocker.tuner_name), (30 * 60 - 30, "A.dll"))
