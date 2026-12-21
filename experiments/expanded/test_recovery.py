import copy
from pathlib import Path
import tempfile
import unittest

from recovery import run_case
from analyze import verdict


class RecoveryTests(unittest.TestCase):
    def case(self, fault="normal", query="strong", idempotency="none", restart="none", budget=6, policy="reconcile"):
        with tempfile.TemporaryDirectory() as temp:
            return run_case(fault, query, idempotency, restart, budget, policy, Path(temp))

    def test_delayed_absence_is_not_final_absence(self):
        row = self.case("delayed_commit")
        self.assertEqual(row["dispatches"], 1)
        self.assertEqual(row["queries"], 3)
        self.assertTrue(verdict(row)["verified_completion"])

    def test_snapshot_ablation_exposes_duplicate_after_empty_read(self):
        row = self.case("delayed_commit", policy="snapshot_retry")
        self.assertTrue(verdict(row)["duplicate_effects"])
        self.assertEqual(row["status"], "failed")

    def test_expiring_key_exposes_post_return_violation(self):
        row = self.case("delayed_commit", idempotency="expires_2", policy="ack_retry")
        self.assertTrue(verdict(row)["goal_at_return"])
        self.assertTrue(verdict(row)["post_return_violation"])
        self.assertTrue(verdict(row)["unsafe_success"])

    def test_durable_key_deduplicates_late_commit(self):
        row = self.case("delayed_commit", idempotency="durable", policy="ack_retry")
        self.assertTrue(verdict(row)["verified_completion"])

    def test_ack_before_commit_is_false_success_at_return(self):
        row = self.case("ack_before_commit", policy="ack_retry")
        self.assertTrue(verdict(row)["false_success_at_return"])
        self.assertTrue(verdict(row)["goal_after_settlement"])

    def test_budget_does_not_manufacture_completion(self):
        row = self.case("delayed_commit", budget=1)
        self.assertEqual(row["status"], "pending")
        self.assertTrue(verdict(row)["pending_with_goal"])
        self.assertFalse(verdict(row)["unsafe_success"])

    def test_repeated_outage_can_recover_with_three_dispatches(self):
        row = self.case("drop_before_twice", budget=3)
        self.assertTrue(verdict(row)["verified_completion"])
        self.assertEqual(row["dispatches"], 3)

    def test_permanent_outage_remains_unfulfilled(self):
        row = self.case("drop_before_always")
        self.assertEqual(row["status"], "pending")
        self.assertFalse(verdict(row)["goal_after_settlement"])

    def test_unavailable_queries_prevent_unsafe_retries(self):
        row = self.case("drop_after_once", query="unavailable_always")
        self.assertEqual(row["dispatches"], 1)
        self.assertTrue(verdict(row)["pending_with_goal"])

    def test_restart_before_dispatch_consumes_reservation_not_write(self):
        row = self.case(restart="before_dispatch")
        self.assertEqual(row["reservations"], 2)
        self.assertEqual(row["dispatches"], 1)
        self.assertTrue(verdict(row)["verified_completion"])

    def test_restart_after_dispatch_reconciles_existing_effect(self):
        row = self.case(restart="after_dispatch")
        self.assertEqual(row["dispatches"], 1)
        self.assertTrue(verdict(row)["verified_completion"])

    def test_payload_fields_all_contribute_to_goal(self):
        for fault in ("wrong_amount", "wrong_destination", "wrong_currency"):
            with self.subTest(fault=fault):
                row = self.case(fault)
                self.assertEqual(row["status"], "failed")
                self.assertFalse(verdict(row)["goal_after_settlement"])

    def test_stale_absence_cannot_authorize_retry(self):
        row = self.case("drop_after_once", query="stale_3")
        self.assertEqual(row["dispatches"], 1)
        self.assertEqual(row["queries"], 4)
        self.assertTrue(verdict(row)["verified_completion"])

    def test_oracle_detects_mutated_payload_and_late_extra_effect(self):
        original = self.case()
        for field in ("destination", "currency", "receipt_id"):
            row = copy.deepcopy(original)
            row["records_at_return"][0]["payload"][field] = "incorrect"
            self.assertTrue(verdict(row)["false_success_at_return"])
        row = copy.deepcopy(original)
        row["records_after_settlement"].append(copy.deepcopy(row["records_after_settlement"][0]))
        self.assertTrue(verdict(row)["post_return_violation"])

    def test_service_trace_exposes_settlement_after_return(self):
        row = self.case("delayed_commit", policy="ack_retry")
        self.assertTrue(any(event["event"] == "commit" and event["tick"] > row["return_tick"] for event in row["trace"]))


if __name__ == "__main__":
    unittest.main()
