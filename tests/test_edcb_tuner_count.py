import unittest
from datetime import datetime, timedelta

from tvtest_epg_runner.edcb import Reservation, free_until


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
