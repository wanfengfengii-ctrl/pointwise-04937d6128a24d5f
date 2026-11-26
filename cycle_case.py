import argparse
import json
from tempfile import TemporaryDirectory

from pools.commands import DeliveryUncertain
from tests.support import LocalService


ROOM = "main"
DUAL = {"A": 1, "B": 1}
TARGET = {"A": 0, "B": 1}


def equal(actual, expected):
    if actual != expected:
        raise AssertionError(f"Expected {expected!r}, got {actual!r}")


def show(event, value):
    print(json.dumps({"event": event, "result": value}, sort_keys=True))


def check(event, response, codes=(200,), **fields):
    code, body = response
    show(event, {"http": code, "body": body})
    if code not in codes:
        raise AssertionError(f"{event}: expected HTTP {codes}, got {code}")
    for name, expected in fields.items():
        equal(body[name], expected)
    return body


def submit(service, segment, work, due):
    return service.request("/segments", body={"room": ROOM, "segment": segment, "work": work, "due": due})


def tick(service, cycle, code=200):
    return check(f"tick-{cycle}", service.request("/tick", body={"room": ROOM, "cycle": cycle}), (code,))


def assignments(tick_result, field):
    rows = tick_result[field]
    by_id = {row["segment"]: row["pool"] for row in rows}
    equal(len(by_id), len(rows))
    if set(by_id.values()) - {"A", "B"}:
        raise AssertionError(f"Invalid pool in {rows!r}")
    return by_id


def finish_switch(service):
    result = check("resume", service.switch("drain", TARGET), status="completed", allocation=TARGET)
    equal(service.actual_pair(), (0, 1))
    equal(check("receipt", service.read_switch("drain")), result)
    return result


def replay(service, command):
    try:
        service.redeliver(command)
    except DeliveryUncertain:
        pass
    show("pool-after-redelivery", service.actual_pair())


def old_service(service):
    check("open-v1", service.open_room(initial=DUAL, floor=1, ceiling=3), status="open")
    service.lose_next("before")
    check("v1-unanswered", service.switch("drain", TARGET), (202,), status="pending")
    equal(service.actual_pair(), (1, 1))
    check("v1-L", service.segment("L", 2), status="admitted", pool="A")
    check("v1-U", service.segment("U"), status="admitted", pool="B")
    command, = service.held
    service.restart()
    replay(service, command)
    finish_switch(service)
    check("v1-original-pool", service.complete("L", "A"), status="completed", pool="A")


def cycle_service(service, case):
    fixed = case == "fixed-pool"
    initial = {"A": 1, "B": 0} if fixed else DUAL
    opening = {"room": ROOM, "floor": 1, "ceiling": 3, "initial": initial, "cycle_work": 1}
    check("open-cycle", service.request("/rooms", body=opening), status="open")
    service.commits.clear()
    command = None
    if case in ("lost-before", "lost-after"):
        service.lose_next(case.removeprefix("lost-"))
        check("unanswered", service.switch("drain", TARGET), (202,), status="pending")
        command, = service.held
        equal(service.actual_pair(), (1, 1) if case == "lost-before" else (0, 1))
        service.restart()

    check("promise-L", submit(service, "L", 2, 2), segment="L", due=2, status="promised")
    urgent = submit(service, "U", 1, 1)
    codes = {"protected": (200,), "lost-before": (200, 202), "lost-after": (409,), "fixed-pool": (409,)}
    check("request-U", urgent, codes[case])
    both = urgent[0] == 200
    if both:
        equal({name: urgent[1][name] for name in ("segment", "due", "status")},
              {"segment": "U", "due": 1, "status": "promised"})

    if case == "protected":
        check("wait-for-promises", service.switch("drain", TARGET), (202,), status="pending")
    if command is not None:
        replay(service, command)
    if both:
        equal(service.actual_pair(), (1, 1))
        equal([pair for _, pair in service.commits if pair != (1, 1)], [])

    current = tick(service, 0)
    started = assignments(current, "started")
    equal(set(started), {"L", "U"} if both else {"L"})
    if both:
        equal(set(started.values()), {"A", "B"})
    equal(assignments(current, "completed"), {"U": started["U"]} if both else {})
    check("no-manual-completion", service.complete("L", started["L"]), (409,))
    if fixed:
        equal(started["L"], "A")
        check("wait-for-original-pool", service.switch("drain", TARGET), (202,), status="pending")
        equal(service.actual_pair()[0], 1)

    service.restart()
    tick(service, 0, 409)
    current = tick(service, 1)
    equal(assignments(current, "started"), {})
    equal(assignments(current, "completed"), {"L": started["L"]})
    result = finish_switch(service)
    check("repeat-promise", submit(service, "L", 2, 2), segment="L", due=2, status="promised")
    check("conflicting-promise", submit(service, "L", 2, 4), (409,))
    if urgent[0] == 202:
        check("reuse-unbound-U", submit(service, "U", 2, 4), segment="U", due=4, status="promised")
    if command is not None:
        check("reverse", service.switch("return", DUAL), status="completed", allocation=DUAL)
        replay(service, command)
        equal(service.actual_pair(), (1, 1))
        equal(check("original-receipt", service.read_switch("drain")), result)


def main():
    parser = argparse.ArgumentParser(description="Caption service cycle scenarios")
    parser.add_argument("case", choices=("baseline", "protected", "lost-before", "lost-after", "fixed-pool"))
    case = parser.parse_args().case
    with TemporaryDirectory() as directory, LocalService(directory) as service:
        if case == "baseline":
            old_service(service)
        else:
            cycle_service(service, case)


if __name__ == "__main__":
    main()
