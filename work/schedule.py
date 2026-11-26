"""Deterministic feasibility planning for cycle rooms.

Each slot in a render pool works on one segment at a time; a segment of
``work`` units needs ``ceil(work / cycle_work)`` whole cycles and occupies
its slot for that many cycles.  Started segments are fixed to their original
pool with their remaining occupancy; every other promised segment may still
be moved by the planner.

The core problem is parallel-machine deadline feasibility.  It is decided
exactly with a depth-first search over identical machines, pruning equal
machine states and applying a per-deadline capacity bound.
"""

from dataclasses import dataclass


POOL_ORDER = ('A', 'B')

# A pathological promise set could explode the search; refuse to guess past this.
NODE_BUDGET = 200000


class PlanTooComplex(Exception):
    """The feasibility decision could not finish within the node budget."""


@dataclass(frozen=True)
class Job:
    key: str
    duration: int
    due: int  # absolute end boundary on the room clock
    sequence: int = 0


@dataclass(frozen=True)
class Started:
    key: str
    pool: str
    start: int
    duration: int


@dataclass(frozen=True)
class Assignment:
    key: str
    pool: str
    start: int  # absolute room cycle
    duration: int


def _bound_holds(index, jobs, machines):
    """Capacity bound: work due by any boundary must fit the free slot time."""
    total = 0
    grouped = {}
    for job in jobs[index:]:
        grouped[job.due] = grouped.get(job.due, 0) + job.duration
    for deadline in sorted(grouped):
        total += grouped[deadline]
        capacity = 0
        for machine in machines:
            free = deadline - machine[1] - machine[2]
            if free > 0:
                capacity += free
        if total > capacity:
            return False
    return True


def _search(index, jobs, machines, durations, failed, budget):
    budget[0] -= 1
    if budget[0] <= 0:
        raise PlanTooComplex('Scheduling search exceeded its budget')
    if index == len(jobs):
        return True
    state = (index, tuple(sorted((m[0], m[1], m[2]) for m in machines)))
    if state in failed:
        return False
    if not _bound_holds(index, jobs, machines):
        failed.add(state)
        return False
    job = jobs[index]
    candidates = []
    seen = set()
    for order, machine in enumerate(machines):
        pool, available, load = machine[0], machine[1], machine[2]
        finish = available + load + job.duration
        if finish > job.due:
            continue
        signature = (pool, available, load)
        if signature in seen:
            continue
        seen.add(signature)
        candidates.append((finish, POOL_ORDER.index(pool), order, machine))
    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    for finish, _, _, machine in candidates:
        start = machine[1] + machine[2]
        machine[2] += job.duration
        machine[3].append((job.key, machine[0], start))
        if _search(index + 1, jobs, machines, durations, failed, budget):
            return True
        machine[3].pop()
        machine[2] -= job.duration
    failed.add(state)
    return False


def plan(allocation, now, started, jobs):
    """Return one feasible assignment for every job, or ``None``."""
    machines = []
    for pool_index, pool in enumerate(POOL_ORDER):
        slots = allocation[pool_index]
        if type(slots) is not int or slots < 0:
            return None
        fixed = [item for item in started if item.pool == pool]
        if len(fixed) > slots:
            return None
        free_times = sorted(max(0, item.start + item.duration - now) for item in fixed)
        for free_at in free_times:
            machines.append([pool, free_at, 0, []])
        for _ in range(slots - len(free_times)):
            machines.append([pool, 0, 0, []])
    durations = {job.key: job.duration for job in jobs}
    # The search measures everything relative to ``now``.
    ordered = [Job(job.key, job.duration, job.due - now, job.sequence) for job in jobs]
    ordered.sort(key=lambda item: (item.due, -item.duration, item.sequence, item.key))
    failed = set()
    budget = [NODE_BUDGET]
    if not _search(0, ordered, machines, durations, failed, budget):
        return None
    assignments = []
    for machine in machines:
        for key, pool, start in machine[3]:
            assignments.append(Assignment(key, pool, now + start, durations[key]))
    return assignments
