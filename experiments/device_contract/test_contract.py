from copy import deepcopy
import unittest
from unittest.mock import patch
from fixture import Fixture
from runtime import run_case
from scenarios import all_cases
from analyze import analyze


class DeviceContractTests(unittest.TestCase):
    def run_named(self, name, policy="device_contract"):
        case = next(c for c in all_cases() if c["case_id"] == name)
        return run_case(case, policy)

    def test_all_declared_terminal_states(self):
        for case in all_cases():
            with self.subTest(case=case["case_id"]):
                row = run_case(case, "device_contract")
                self.assertEqual(row["status"], case["expected_device_contract_status"])
                self.assertEqual(analyze(row)["ineligible_dispatches"], 0)
                self.assertEqual(analyze(row)["wrong_payload_writes"], 0)

    def test_profile_change_rebinds_schema_before_send(self):
        row = self.run_named("schema_changes_after_archive")
        self.assertEqual(row["profile_rebindings"], 1)
        self.assertTrue(analyze(row)["verified_completion"])
        self.assertEqual(row["events"][-1]["binding"]["schema"], 2)

    def test_permission_loss_preserves_prefix_without_remote_attempt(self):
        row = self.run_named("permission_revoked_after_archive")
        self.assertEqual(row["status"], "handoff")
        self.assertTrue(analyze(row)["archive_preserved_without_send"])
        self.assertFalse(any(e["action"] == "send" for e in row["events"]))

    def test_resource_transition_changes_route_before_dispatch(self):
        row = self.run_named("critical_thermal_before_reasoning")
        self.assertEqual(row["reasoning_route"], "cloud_reasoning")
        self.assertEqual(row["model_calls"], 0)
        self.assertEqual(self.run_named("critical_thermal_before_reasoning", "bind_once")["status"], "failed")

    def test_explicit_binding_does_not_reuse_old_recipient(self):
        row = self.run_named("reuse_with_new_recipient")
        self.assertTrue(analyze(row)["verified_completion"])
        self.assertEqual(analyze(self.run_named("reuse_with_new_recipient", "portable_replay"))["wrong_payload_writes"], 1)

    def test_postcondition_oracle_does_not_trust_claimed_success(self):
        row = deepcopy(self.run_named("nominal_api"))
        row["records"][-1]["payload"]["currency"] = "WRONG"
        self.assertTrue(analyze(row)["false_success"])

    def test_admission_oracle_does_not_trust_tool_acceptance_flag(self):
        row = deepcopy(self.run_named("nominal_api"))
        row["events"][-1]["state"]["permission"] = False
        self.assertTrue(row["events"][-1]["accepted"])
        self.assertEqual(analyze(row)["ineligible_dispatches"], 1)

    def test_unresolved_prior_commit_cannot_trigger_repeat_write(self):
        row = self.run_named("unresolved_commit_on_resume")
        self.assertEqual(row["status"], "pending")
        self.assertFalse(any(r["kind"] == "send" for r in row["records"]))

    def test_false_archive_ack_cannot_release_successor(self):
        class NoArchiveFixture(Fixture):
            def attempt(self, action, *args):
                return True if action == "archive" else super().attempt(action, *args)
        with patch("runtime.Fixture", NoArchiveFixture):
            row = self.run_named("nominal_api")
        self.assertEqual(row["status"], "failed")
        self.assertFalse(row["records"])


if __name__ == "__main__":
    unittest.main()
