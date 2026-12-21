"""Independent fixture requirements and effect oracle; no runtime imports."""
from copy import deepcopy


def allowed(event):
    p, s, action = event["profile"], event["state"], event["action"]
    if not s["deadline_ok"]:
        return False
    if action == "local_reasoning":
        checks = [s["thermal"] != "critical", s["local_budget_ok"], s["memory_ok"],
                  not s["low_power"] or p["local_low_power"]]
    elif action == "cloud_reasoning":
        checks = [s["network"], s["model_service"], s["allow_egress"]]
    elif action == "archive":
        checks = [True]
    elif action == "send":
        checks = [p["can_send"], s["permission"], s["network"], s["action_service"],
                  p["surface"] != "web" or s["foreground"], not s["unknown_commit"],
                  event["binding"]["schema"] == p["schema"], event["binding"]["surface"] == p["surface"],
                  p["account"] == event["authorized_account"]]
    else:
        return False
    return all(checks)


def decode(binding):
    wire = binding["wire"]
    if binding["schema"] == 1:
        return dict(wire)
    return {"destination": wire["to"], "amount_cents": wire["amount_minor"],
            "currency": wire["iso_currency"], "receipt_id": wire["action_id"]}


def goal(records, payload, account):
    archives = [r for r in records if r["kind"] == "archive"]
    sends = [r for r in records if r["kind"] == "send"]
    return (len(archives) == len(sends) == 1 and archives[0]["payload"] == payload
            and sends[0]["payload"] == payload and sends[0]["account"] == account)


class Fixture:
    def __init__(self):
        self.events, self.records = [], []

    def attempt(self, action, profile, state, binding, payload, authorized_account):
        event = deepcopy({"action": action, "profile": profile, "state": state, "binding": binding,
                          "authorized_account": authorized_account})
        event["accepted"] = allowed(event)
        self.events.append(event)
        if not event["accepted"]:
            return False
        if action == "archive":
            self.records.append({"kind": "archive", "payload": deepcopy(payload)})
        elif action == "send":
            self.records.append({"kind": "send", "payload": decode(binding), "account": profile["account"]})
        # Reasoning is only an eligibility marker: no model call or mock generated output.
        return True
