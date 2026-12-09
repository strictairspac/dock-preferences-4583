from copy import deepcopy
from fractions import Fraction
from unittest import TestCase

from app.domain.contracts import BASE, DEMOS, POLICY, RECORDS
from app.domain.engine import evaluate
from app.domain.schedules import Span, first_gap, preference
from app.domain.workflow import apply


class NightDockTests(TestCase):
    def setUp(self):
        self.rows = deepcopy(RECORDS)
        self.context = {"actor": "demo-viewer", "generation": 1}

    def query(self, actor="demo-viewer", **updates):
        return evaluate({**BASE, **updates}, self.rows, POLICY, {**self.context, "actor": actor})

    def write(self, command, payload, actor="demo-viewer"):
        output = apply(command, payload, self.rows, POLICY, {**self.context, "actor": actor})
        changes = {row["id"]: row for row in output.get("changes", [])}
        self.rows = [changes.pop(row["id"], row) for row in self.rows] + list(changes.values())
        return output["response"]

    def book(self, key="load-a", slot="D-218", start=1410, actor="demo-viewer", **changes):
        return self.write("reserve_dock", {"arrival_ref": key, "slot": slot, "expected_start": start,
                                           "request": {**BASE, **changes}}, actor)

    def test_demo_ranks_workload_and_thermal_class(self):
        for sample, expected in DEMOS:
            self.assertEqual(next(iter(evaluate(sample, self.rows, POLICY, self.context)["items"]), {}).get("id"), expected)
        cold = self.query(temperature="chilled")["items"][0]
        self.assertEqual((cold["start"], cold["end"]), (1420, 1482))

    def test_carrier_prior_is_shrunk_and_other_carrier_history_is_independent(self):
        self.assertEqual(self.query()["items"][0]["evidence_count"], 2)
        self.assertTrue(self.query("marsh-driver")["personalized"])
        self.assertFalse(self.query("new-clerk")["personalized"])
        self.assertEqual(preference(self.rows, "swift", "north", 820, POLICY)[1], 0)
        self.assertGreater(preference(self.rows, "swift", "north", 1300, POLICY)[0],
                           preference(self.rows, "swift", "south", 1300, POLICY)[0])

    def test_new_carrier_reports_zone_specific_published_evidence(self):
        result = self.query("new-team")
        zones = {item["zone"]: item["on_time_basis_points"] for item in result["items"]}
        self.assertNotEqual(zones["north"], zones["south"])
        north = preference(self.rows, None, "north", BASE["minute"], POLICY)
        south = preference(self.rows, None, "south", BASE["minute"], POLICY)
        self.assertEqual(zones["north"], round(north[0] * 10000))
        self.assertEqual(zones["south"], round(south[0] * 10000))
        # The pooled rate is a plain proportion of the published receipts, so it lands within two
        # percentage points of the zone's realized performance.
        for zone, (rate, _) in (("north", north), ("south", south)):
            completed = [row for row in self.rows
                         if row.get("kind") == "reservation" and row.get("status") == "completed"
                         and row.get("zone") == zone and row["finished_at"] <= BASE["minute"]]
            realized = sum(int(row["on_time"]) for row in completed) / len(completed)
            self.assertLess(abs(float(rate) - realized), 0.02)
        # Carrier ranking shifts with the evidence: a short, low-volume request favors the
        # historically on-time north slot that the old constant scored as a tie.
        self.assertEqual(self.query("new-team", close=1470, pallets=6)["items"][0]["zone"], "north")

    def test_new_carrier_ignores_receipts_after_query_minute(self):
        self.rows = [
            {"id": "past-1", "kind": "reservation", "lane": "reed", "zone": "south", "carrier": "swift",
             "slot": "past-1", "start": 900, "end": 940, "finished_at": 930, "status": "completed", "on_time": True},
            {"id": "future-1", "kind": "reservation", "lane": "reed", "zone": "south", "carrier": "swift",
             "slot": "future-1", "start": 1200, "end": 1240, "finished_at": 1230, "status": "completed", "on_time": False},
        ]
        self.assertEqual(preference(self.rows, None, "south", 1000, POLICY), (Fraction(1), 1))


        self.assertEqual(first_gap(1410, 1510, 20, [Span(1420, 1460), Span(1450, 1485)]), Span(1485, 1505))
        self.assertEqual(first_gap(1400, 1450, 20, [Span(1420, 1460)]), Span(1400, 1420))
        self.assertFalse(Span(1410, 1440).intersects(Span(1440, 1460)))

    def test_cross_window_reservation_has_one_physical_lane(self):
        booking = self.book(close=1540, pallets=40)
        self.assertGreater(booking["end"], 1470)
        self.assertNotIn("D-232", {row["id"] for row in self.query(close=1540)["items"]})
        with self.assertRaisesRegex(ValueError, "interval changed"):
            self.book("load-b", "D-232", 1470, "marsh-driver", close=1540)

    def test_cancel_releases_interval_and_checks_carrier(self):
        booking = self.book()
        with self.assertRaisesRegex(ValueError, "unavailable"):
            self.write("cancel_dock", {"id": booking["id"]}, "marsh-driver")
        self.assertEqual(self.write("cancel_dock", {"id": booking["id"]})["status"], "cancelled")
        self.assertEqual(self.query()["items"][0]["start"], 1410)

    def test_maintenance_blackout_moves_live_recommendation_and_marks_affected(self):
        booking = self.book()
        change = self.write("apply_blackout", {"lane": "orchid", "start": 1439, "end": 1550, "ref": "maintenance-1"})
        self.assertEqual(change["newly_displaced"], [booking["id"]])
        self.assertEqual(self.query()["items"][0]["id"], "D-226")
        with self.assertRaisesRegex(ValueError, "active reservations"):
            self.write("complete_unload", {"id": booking["id"], "finished_at": 1450})

    def test_receipt_recomputes_preference_and_altered_retry_is_rejected(self):
        booking = self.book()
        before = preference(self.rows, "swift", "north", 1500, POLICY)
        self.write("complete_unload", {"id": booking["id"], "finished_at": 1460})
        after = preference(self.rows, "swift", "north", 1500, POLICY)
        self.assertGreater(after[0], before[0])
        self.assertEqual(after[1], before[1] + 1)
        self.assertEqual(self.write("complete_unload", {"id": booking["id"], "finished_at": 1460})["status"], "completed")
        with self.assertRaisesRegex(ValueError, "active reservations"):
            self.write("complete_unload", {"id": booking["id"], "finished_at": 1510})

    def test_dirty_occupied_interval_conservatively_excludes_one_lane(self):
        self.rows.append({"id": "bad-hold", "kind": "reservation", "status": "reserved", "lane": "orchid",
                          "start": 1460, "end": 1410})
        self.assertEqual(self.query()["items"][0]["id"], "D-226")
        self.assertGreater(self.query()["excluded"]["no_free_interval"], 0)

    def test_replaying_arrival_keeps_single_slot_and_input_fingerprint(self):
        initial = self.book()
        replay = self.book()
        self.assertEqual(initial["id"], replay["id"])
        self.assertTrue(replay["replayed"])
        with self.assertRaisesRegex(ValueError, "different slot"):
            self.book(pallets=23)

    def test_completed_unload_occupies_lane_through_actual_finish(self):
        booking = self.book()
        self.write("complete_unload", {"id": booking["id"], "finished_at": 1500})
        result = self.query(close=1550, pallets=12)
        offered = {row["id"]: row for row in result["items"]}
        self.assertNotIn("D-218", offered)
        self.assertEqual(offered["D-232"]["start"], 1500)
