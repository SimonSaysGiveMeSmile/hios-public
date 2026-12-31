"""Two adapters for the same calendar. One overstates what it knows; the checker catches it.

Run from the repository root: PYTHONPATH=. python3 examples/check_my_adapter.py
"""
from hios import Action, Adapter, Done, Record, Seen
from hios.testing import check_adapter

ADD = Action("add_event", {"calendar": "string", "title": "string"}, effect=True, sensitive=("calendar",))


class Calendar:
    """A service that drops repeats of a request id, if you send one."""
    def __init__(self):
        self.events = []

    def add(self, key, args, request_id=None):
        if request_id is None or all(e["request_id"] != request_id for e in self.events):
            self.events.append({"key": key, "args": dict(args), "request_id": request_id})


class Overconfident(Adapter):
    """Says "settled" because it looked. A request still on its way proves it wrong."""
    action, name = "add_event", "calendar-naive"

    def __init__(self, service):
        self.service = service

    def perform(self, key, args):
        self.service.add(key, args)
        return Done()

    def lookup(self, key, args):
        return Seen(tuple(Record(e["args"]) for e in self.service.events if e["key"] == key), settled=True)


class Honest(Overconfident):
    """Sends the run's key as the request id, so repeats are harmless, and claims only that."""
    name, idempotent = "calendar", True

    def perform(self, key, args):
        self.service.add(key, args, request_id=key)
        return Done()

    def lookup(self, key, args):
        return Seen(super().lookup(key, args).records, settled=False)


def build(kind):
    def fresh():
        service = Calendar()
        return ADD, kind(service), lambda: [e["args"] for e in service.events]
    return fresh


if __name__ == "__main__":
    args = {"calendar": "team", "title": "Design review"}
    for kind in (Overconfident, Honest):
        print(kind.__name__)
        print(check_adapter(build(kind), args), "\n")
