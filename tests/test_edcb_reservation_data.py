import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock
from xml.etree.ElementTree import fromstring

from tvtest_epg_runner import edcb
from tvtest_epg_runner.edcb import EdcbClient, free_until, tuner_count_for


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


class ReservationDataTests(unittest.TestCase):
    def test_invalid_enabled_reservations_are_rejected(self):
        client = EdcbClient("")
        for date, duration in [("bad", "60"), ("2025/01/01", ""),
                               ("2025/01/01", "-1"), ("2025/01/01", "9999999999999")]:
            info = fromstring(f"<reserveinfo><startDate>{date}</startDate>"
                              f"<startTime>12:00:00</startTime><duration>{duration}</duration>"
                              "</reserveinfo>")
            with self.subTest(date=date, duration=duration), self.assertRaises(ValueError):
                client._parse_reservation(info, "1", "D.dll")

    def test_disabled_reservations_are_ignored(self):
        info = fromstring("<reserveinfo><recsetting><recEnabled>0</recEnabled>"
                          "</recsetting></reserveinfo>")
        self.assertIsNone(EdcbClient("")._parse_reservation(info, "1", "D.dll"))

    def test_unreadable_reservation_holds_back_only_its_driver(self):
        now = datetime(2026, 1, 1, 12)
        soon = now + timedelta(minutes=30)
        client = EdcbClient("")
        tuners = [("1", "A.dll", booking(soon, 3600)),
                  ("2", "B.dll", booking(soon, 0)), ("3", "b.DLL", "")]
        with self.assertLogs(edcb.logger, "WARNING") as logs:
            reservations, counts = query(client, *tuners)
            query(client, *tuners)
        self.assertEqual(len(logs.output), 1)

        # A.dll の予約は残り、始まる前 (マージン30秒) までしか空かない
        window, blocker = free_until(
            reservations, tuner_count_for(counts, "A.dll"), "A.dll", now)
        self.assertEqual((window, blocker.tuner_name), (30 * 60 - 30, "A.dll"))
        # 大文字小文字の違う同じドライバーも含めて、B.dll は貸し出さない
        self.assertEqual(tuner_count_for(counts, "B.dll"), 0)
        self.assertEqual(free_until(reservations, 0, "B.dll", now), (0, None))
