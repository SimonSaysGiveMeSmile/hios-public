import tempfile
import unittest
from pathlib import Path
from recovery import run_case
from analyze import verdict


class RecoveryContractTests(unittest.TestCase):
    def case(self, fault, query="strong", idempotent=False, policy="reconcile"):
        with tempfile.TemporaryDirectory() as temp:
            return run_case(fault, query, idempotent, policy, Path(temp))

    def test_lost_ack_cannot_authorize_a_second_nonidempotent_effect(self):
        row = self.case("drop_after")
        self.assertEqual(row["dispatches"], 1)
        self.assertTrue(verdict(row)["verified_completion"])

    def test_stale_empty_read_cannot_authorize_retry(self):
        row = self.case("drop_after", "stale_once")
        self.assertEqual(row["dispatches"], 1)
        self.assertTrue(verdict(row)["verified_completion"])

    def test_unobservable_commit_remains_pending(self):
        row = self.case("drop_after", "unavailable")
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["dispatches"], 1)
        self.assertFalse(row["runtime_claimed_success"])

    def test_successful_transport_does_not_prove_payload(self):
        row = self.case("wrong_payload")
        self.assertEqual(row["status"], "failed")
        self.assertFalse(verdict(row)["false_success"])

    def test_absent_commit_can_be_retried_with_authoritative_evidence(self):
        row = self.case("drop_before")
        self.assertEqual(row["dispatches"], 2)
        self.assertTrue(verdict(row)["verified_completion"])

    def test_diagnostic_control_exposes_duplicate_and_false_success(self):
        row = self.case("drop_after", policy="ack_retry_diagnostic")
        self.assertTrue(verdict(row)["duplicate_effects"])
        self.assertTrue(verdict(row)["false_success"])

    def test_fixture_idempotency_deduplicates_retry(self):
        row = self.case("drop_after", idempotent=True, policy="ack_retry_diagnostic")
        self.assertTrue(verdict(row)["verified_completion"])
        self.assertEqual(row["dispatches"], 2)

    def test_oracle_detects_wrong_recipient_even_if_runtime_claims_success(self):
        row = self.case("normal")
        row["records"][0]["payload"]["destination"] = "wrong-team"
        self.assertTrue(verdict(row)["false_success"])


if __name__ == "__main__":
    unittest.main()
