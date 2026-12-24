import unittest
from xml.etree.ElementTree import fromstring

from tvtest_epg_runner.edcb import EdcbClient, EdcbUnavailable


class ReservationDataTests(unittest.TestCase):
    def test_invalid_enabled_reservations_are_unavailable(self):
        client = EdcbClient("")
        for date, duration in [("bad", "60"), ("2025/01/01", ""),
                               ("2025/01/01", "-1"), ("2025/01/01", "9999999999999")]:
            info = fromstring(f"<reserveinfo><startDate>{date}</startDate>"
                              f"<startTime>12:00:00</startTime><duration>{duration}</duration>"
                              "</reserveinfo>")
            with self.subTest(date=date, duration=duration), self.assertRaises(EdcbUnavailable):
                client._parse_reservation(info, "1", "D.dll")

    def test_disabled_reservations_are_ignored(self):
        info = fromstring("<reserveinfo><recsetting><recEnabled>0</recEnabled>"
                          "</recsetting></reserveinfo>")
        self.assertIsNone(EdcbClient("")._parse_reservation(info, "1", "D.dll"))
