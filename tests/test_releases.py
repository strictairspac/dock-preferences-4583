from threading import Event, Thread

from app.access import Actor
from app import releases
from app.domain.contracts import POLICY, RECORDS
from app.errors import Conflict
from app.inventory import ingest
from app.policies import stage
from app.postings import lookup
from tests.support import CatalogCase, EDITOR, nonempty_example


class ReleaseTests(CatalogCase):
    def snapshot(self, generation):
        with self.catalog.store.transaction() as db:
            return {key: (sequence, body) for key, sequence, body in releases.checked_snapshot(
                db, releases.get_release(db, generation))}

    def test_ingested_draft_does_not_change_published_search(self):
        generation = self.seed()
        query, _ = nonempty_example()
        active = self.catalog.search(EDITOR, query)
        self.edit("ingest", {"events": [{"id": RECORDS[0]["id"], "sequence": 2, "withdrawn": True}]}, "withdraw")
        unchanged = self.catalog.search(EDITOR, query)
        self.assertEqual(unchanged["generation"], generation)
        self.assertEqual(unchanged, active)

    def test_publish_compare_and_swap_and_noop_generation(self):
        generation = self.seed()
        with self.assertRaises(Conflict):
            self.edit("publish", {"expected_generation": 0, "revision": 1}, "stale")
        same = self.edit("publish", {"expected_generation": generation, "revision": 1}, "no-change")
        self.assertEqual(same["generation"], generation)

    def test_rollback_preserves_current_withdrawals_and_record_values(self):
        initial = self.seed()
        key = RECORDS[0]["id"]
        second = RECORDS[1]
        events = [{"id": key, "sequence": 2, "withdrawn": True},
                  {"id": second["id"], "sequence": 2, "record": second}]
        with self.catalog.store.transaction(write=True) as db:
            ingest(db, events)
            updated = releases.publish(db, 1, initial, "test")
        rollback = self.edit("rollback", {"expected_generation": updated["generation"], "target_generation": initial}, "restore")
        self.assertIn(key, self.snapshot(initial))
        self.assertNotIn(key, self.snapshot(rollback["generation"]))
        self.assertEqual(self.snapshot(rollback["generation"])[second["id"]], (2, second))
        self.assertEqual(rollback["reason"], "rollback")

    def test_publication_checksum_detects_storage_divergence(self):
        generation = self.seed()
        with self.catalog.store.transaction(write=True) as db:
            db.execute("UPDATE release_documents SET sequence=sequence+1 WHERE generation=?", (generation,))
        with self.assertRaisesRegex(Conflict, "checksum"):
            self.snapshot(generation)

    def test_republication_indexes_the_mutated_document_only_for_new_release(self):
        ids = ["one", "two"]
        with self.catalog.store.transaction(write=True) as db:
            revision = stage(db, {}, "test")["revision"]
            ingest(db, [{"id": key, "sequence": 1, "record": {"title": "shared " + key}} for key in ids])
            first = releases.publish(db, revision, 0, "test")["generation"]
            ingest(db, [{"id": "one", "sequence": 2, "record": {"title": "unique"}}])
            second = releases.publish(db, revision, first, "test")["generation"]
            self.assertEqual(lookup(db, first, "shared"), ids)
            self.assertEqual(lookup(db, second, "shared"), ["two"])
            self.assertEqual(lookup(db, second, "unique"), ["one"])

    def zone_rates(self):
        viewer = Actor("new-team", "viewer")
        query = {**nonempty_example()[0]}
        result = self.catalog.search(viewer, query)
        return {item["zone"]: item["on_time_basis_points"] for item in result["items"]}

    def receipt(self, key, zone, on_time):
        lane = "orchid" if zone == "north" else "reed"
        return {"id": key, "sequence": 1, "record": {
            "id": key, "kind": "reservation", "lane": lane, "zone": zone, "carrier": "swift",
            "slot": key, "start": 1000, "end": 1040, "finished_at": 1020,
            "status": "completed", "on_time": on_time}}

    def test_new_carrier_reads_only_currently_published_receipts(self):
        generation = self.seed()
        baseline = self.zone_rates()
        self.assertNotEqual(baseline["north"], baseline["south"])
        # An unpublished draft is not evidence yet.
        self.edit("ingest", {"events": [self.receipt("draft-north", "north", False),
                                        self.receipt("draft-south", "south", True)]}, "draft-receipts")
        self.assertEqual(self.zone_rates(), baseline)
        # Publishing the draft makes it count.
        published = self.edit("publish", {"expected_generation": generation, "revision": 1}, "publish-receipts")
        self.assertNotEqual(self.zone_rates(), baseline)
        # Rolling back discards the reintroduced evidence instead of reusing the old numbers.
        self.edit("rollback", {"expected_generation": published["generation"],
                              "target_generation": generation}, "rollback-receipts")
        self.assertEqual(self.zone_rates(), baseline)

    def test_unfinished_concurrent_write_is_not_evidence(self):
        generation = self.seed()
        baseline = self.zone_rates()
        entered, release = Event(), Event()

        def writer():
            with self.catalog.store.transaction(write=True) as db:
                ingest(db, [self.receipt("in-flight", "north", False)])
                entered.set()
                release.wait(timeout=5)

        thread = Thread(target=writer, daemon=True)
        thread.start()
        self.assertTrue(entered.wait(timeout=5))
        # While the write is open and unpublished, concurrent reads keep the last published values.
        self.assertEqual(self.zone_rates(), baseline)
        release.set()
        thread.join(timeout=5)
        self.assertEqual(self.catalog.status()["generation"], generation)
        self.assertEqual(self.zone_rates(), baseline)

