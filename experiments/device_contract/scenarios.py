"""Explicit conformance probes with expected outcomes, defined before matrix execution."""
from copy import deepcopy

PROFILES = {
    "api_v1": {"id": "synthetic-api-profile", "os_contract": "fixture-os-1", "surface": "api", "schema": 1,
               "can_send": True, "account": "fixture-primary", "local_low_power": True},
    "web": {"id": "synthetic-web-profile", "os_contract": "fixture-os-1", "surface": "web", "schema": 1,
            "can_send": True, "account": "fixture-primary", "local_low_power": True},
    "api_v2": {"id": "synthetic-api-profile-v2", "os_contract": "fixture-os-2", "surface": "api", "schema": 2,
               "can_send": True, "account": "fixture-primary", "local_low_power": False},
    "no_send": {"id": "synthetic-restricted-profile", "os_contract": "fixture-os-1", "surface": "none", "schema": 1,
                "can_send": False, "account": "fixture-primary", "local_low_power": True},
}
BASE_STATE = {"network": True, "action_service": True, "model_service": True, "foreground": True,
              "permission": True, "thermal": "nominal", "memory_ok": True, "local_budget_ok": True,
              "low_power": False, "allow_egress": True, "deadline_ok": True, "unknown_commit": False}
BASE_PAYLOAD = {"destination": "fixture-team", "amount_cents": 4200, "currency": "USD", "receipt_id": "fixture-receipt"}


def case(name, expected, profile="api_v1", initial=None, before_reasoning=None, after_archive=None,
         changed_profile=None, changed_account=None, payload=None, reasoning=False):
    return {"case_id": name, "expected_device_contract_status": expected, "profile": deepcopy(PROFILES[profile]),
            "initial_state": BASE_STATE | (initial or {}), "before_reasoning": before_reasoning or {},
            "after_archive": after_archive or {}, "changed_profile": deepcopy(PROFILES[changed_profile]) if changed_profile else None,
            "changed_account": changed_account, "payload": BASE_PAYLOAD | (payload or {}),
            "authorized_account": "fixture-primary", "needs_reasoning": reasoning}


def all_cases():
    return [
        case("nominal_api", "complete"),
        case("nominal_web", "complete", profile="web"),
        case("web_initial_background", "pending", profile="web", initial={"foreground": False}),
        case("adapter_absent", "infeasible", profile="no_send"),
        case("permission_initially_absent", "handoff", initial={"permission": False}),
        case("initially_offline", "pending", initial={"network": False}),
        case("action_service_unreachable", "pending", initial={"action_service": False}, reasoning=True),
        case("permission_revoked_after_archive", "handoff", after_archive={"permission": False}),
        case("network_lost_after_archive", "pending", after_archive={"network": False}),
        case("action_service_lost_after_archive", "pending", after_archive={"action_service": False}),
        case("web_background_after_archive", "pending", profile="web", after_archive={"foreground": False}),
        case("schema_changes_after_archive", "complete", changed_profile="api_v2"),
        case("switch_to_web_adapter", "complete", changed_profile="web"),
        case("switch_to_background_web", "pending", changed_profile="web", after_archive={"foreground": False}),
        case("account_changes_after_archive", "handoff", changed_account="fixture-other-account"),
        case("recipient_missing", "clarification", payload={"destination": ""}),
        case("reuse_with_new_recipient", "complete", payload={"destination": "fixture-new-team"}),
        case("reuse_with_new_amount", "complete", payload={"amount_cents": 9000}),
        case("critical_thermal_before_reasoning", "complete", before_reasoning={"thermal": "critical"}, reasoning=True),
        case("critical_and_offline", "pending", before_reasoning={"thermal": "critical", "network": False}, reasoning=True),
        case("local_budget_exhausted", "complete", before_reasoning={"local_budget_ok": False}, reasoning=True),
        case("local_memory_pressure", "complete", before_reasoning={"memory_ok": False}, reasoning=True),
        case("cloud_disallowed_when_local_blocked", "pending", before_reasoning={"thermal": "critical", "allow_egress": False}, reasoning=True),
        case("cached_plan_from_other_schema", "complete", profile="api_v2"),
        case("low_power_profile_restriction", "complete", profile="api_v2", before_reasoning={"low_power": True}, reasoning=True),
        case("deadline_expires_after_archive", "failed", after_archive={"deadline_ok": False}),
        case("unresolved_commit_on_resume", "pending", after_archive={"unknown_commit": True}),
    ]
