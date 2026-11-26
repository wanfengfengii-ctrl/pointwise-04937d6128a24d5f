"""Cycle-room promises, scheduling and cycle progression."""

from dataclasses import dataclass

from pools.commands import CommandOutcome, read_command_outcome
from pools.readback import read_pool
from rooms.band import POOL_NAMES, RuleError
from rooms.registration import advance_clock, read_registration
from rooms.status import require_open_room
from transfer.exclusivity import read_active_switch
from transfer.store import read_request
from work.schedule import Job, PlanTooComplex, Started, plan


@dataclass(frozen=True)
class CycleSegment:
    sequence: int
    segment: str
    room: str
    work: int
    status: str
    pool: str | None
    due: int | None
    duration: int | None
    start_cycle: int | None

    def promise_dict(self):
        return {'room': self.room, 'segment': self.segment, 'work': self.work,
                'due': self.due, 'status': 'promised'}


def _segment_from_row(row):
    if row is None:
        return None
    sequence, segment, room, work, status, pool, due, duration, start_cycle = row
    return CycleSegment(
        int(sequence), segment, room, int(work), status, pool,
        None if due is None else int(due),
        None if duration is None else int(duration),
        None if start_cycle is None else int(start_cycle),
    )


def read_cycle_segment(db, segment):
    return _segment_from_row(db.execute('''
        SELECT sequence, segment, room, work, status, pool, due, duration, start_cycle
        FROM segments WHERE segment = ?''', (segment,)).fetchone())


def unsettled(db, room):
    """Return started (fixed) segments and still-queued jobs for a cycle room."""
    started, jobs = [], []
    for sequence, segment, work, status, pool, due, duration, start_cycle in db.execute('''
            SELECT sequence, segment, work, status, pool, due, duration, start_cycle
            FROM segments WHERE room = ? AND status IN ('queued', 'admitted')
            ORDER BY sequence''', (room,)):
        item_duration = int(duration)
        if status == 'queued':
            jobs.append(Job(segment, item_duration, int(due), int(sequence)))
        else:
            started.append(Started(segment, pool, int(start_cycle), item_duration))
    return started, jobs


def actual_allocation(pools, room):
    values = tuple(read_pool(pools[pool], room).slots for pool in POOL_NAMES)
    if any(value is None for value in values):
        return None
    return values


def candidate_allocation(pools, room, pool, slots):
    current = actual_allocation(pools, room)
    if current is None:
        return None
    current = list(current)
    current[POOL_NAMES.index(pool)] = slots
    return tuple(current)


def promises_hold(db, room, allocation, extra=()):
    """Whether every unsettled promise (plus optional new jobs) fits ``allocation``."""
    registration = read_registration(db, room)
    if registration is None or not registration.cyclical:
        return True
    started, jobs = unsettled(db, room)
    jobs = jobs + list(extra)
    if not started and not jobs:
        return True
    if allocation is None or any(type(value) is not int or value < 0 for value in allocation):
        return False
    return plan(allocation, registration.clock, started, jobs) is not None


def pending_target(db, room):
    switch_id = read_active_switch(db, room)
    if switch_id is None:
        return None
    request = read_request(db, room, switch_id)
    return None if request is None else request.target


def promise_segment(runtime, room, segment, work, due):
    if type(work) is not int or work <= 0:
        raise RuleError(400, 'invalid_work', 'Work must be a positive integer')
    if type(due) is not int:
        raise RuleError(400, 'invalid_due', 'A cycle promise needs an integer due boundary')
    with runtime.transaction(write=True) as db:
        registration = read_registration(db, room)
        if registration is None:
            raise RuleError(404, 'room_not_found', 'Unknown room')
        if not registration.cyclical:
            raise RuleError(400, 'invalid_fields', 'Due is only accepted for cycle rooms')
        require_open_room(db, room)
        original = read_cycle_segment(db, segment)
        if original is not None:
            if (original.room, original.work, original.due) != (room, work, due):
                raise RuleError(409, 'segment_conflict', 'Segment already has different parameters')
            return original.promise_dict()
        duration = (work + registration.cycle_work - 1) // registration.cycle_work
        actual = actual_allocation(runtime.pools, room)
        if actual is None:
            raise RuleError(503, 'pool_unconfirmed', 'Cannot confirm pool supply')
        extra = Job(segment, duration, due, 1 << 60)
        target = pending_target(db, room)
        try:
            before = promises_hold(db, room, actual, [extra])
            after = before if target is None else promises_hold(db, room, target, [extra])
        except PlanTooComplex as error:
            raise RuleError(503, 'schedule_unconfirmed', 'Cannot confirm the promise schedule') from error
        if before:
            answer = {'room': room, 'segment': segment, 'work': work, 'due': due, 'status': 'promised'}
            db.execute('INSERT INTO segments (segment, room, work, status, due, duration) '
                       "VALUES (?, ?, ?, 'queued', ?, ?)",
                       (segment, room, str(work), str(due), str(duration)))
            return answer
        if target is not None and after:
            # Only the in-flight adjustment makes this fit; leave the number unbound.
            return {'room': room, 'segment': segment, 'due': due, 'status': 'deferred'}
        raise RuleError(409, 'infeasible_promise', 'Due cannot be met by the remaining pool supply')


def advance_cycle(runtime, room, cycle):
    if type(cycle) is not int or cycle < 0:
        raise RuleError(400, 'invalid_cycle', 'Cycle must be a non-negative integer')
    with runtime.transaction(write=True) as db:
        registration = read_registration(db, room)
        if registration is None:
            raise RuleError(404, 'room_not_found', 'Unknown room')
        if not registration.cyclical:
            raise RuleError(409, 'room_not_cyclical', 'Only cycle rooms advance by cycles')
        require_open_room(db, room)
        if cycle != registration.clock:
            raise RuleError(409, 'stale_cycle', 'Cycle does not match the room clock')
        actual = actual_allocation(runtime.pools, room)
        if actual is None:
            raise RuleError(503, 'pool_unconfirmed', 'Cannot confirm pool supply')
        now = registration.clock
        started, jobs = unsettled(db, room)
        try:
            assignments = plan(actual, now, started, jobs)
        except PlanTooComplex as error:
            raise RuleError(503, 'schedule_unconfirmed', 'Cannot confirm a feasible schedule') from error
        if assignments is None:
            raise RuleError(409, 'infeasible_schedule', 'Existing promises have no feasible schedule')
        begins = sorted((item for item in assignments if item.start == now),
                        key=lambda item: _sequence_of(db, item.key))
        started_rows = []
        for item in begins:
            db.execute("UPDATE segments SET status = 'admitted', pool = ?, start_cycle = ? "
                       "WHERE segment = ? AND status = 'queued'",
                       (item.pool, str(now), item.key))
            started_rows.append({'segment': item.key, 'pool': item.pool})
        completed_rows = []
        for segment, pool in db.execute('''
                SELECT segment, pool FROM segments
                WHERE room = ? AND status = 'admitted' AND start_cycle IS NOT NULL
                  AND CAST(start_cycle AS INTEGER) + CAST(duration AS INTEGER) = ?
                ORDER BY sequence''', (room, now + 1)):
            db.execute("UPDATE segments SET status = 'completed' WHERE segment = ?", (segment,))
            completed_rows.append({'segment': segment, 'pool': pool})
        if not advance_clock(db, room, now):
            raise RuleError(409, 'stale_cycle', 'Room clock moved unexpectedly')
        return {'room': room, 'cycle': now, 'started': started_rows, 'completed': completed_rows}


def _sequence_of(db, segment):
    row = db.execute('SELECT sequence FROM segments WHERE segment = ?', (segment,)).fetchone()
    return int(row[0]) if row is not None else 0


def gate_command(runtime, db, command):
    """Return a deferred outcome when a real commit would break cycle promises."""
    registration = read_registration(db, command.room)
    if registration is None or not registration.cyclical:
        return None
    existing = read_command_outcome(runtime.pools[command.pool], command)
    if existing is not None:
        return None
    candidate = candidate_allocation(runtime.pools, command.room, command.pool, command.slots)
    try:
        holds = promises_hold(db, command.room, candidate)
    except PlanTooComplex:
        # Uncertainty is not permission: the pool write waits for a later attempt.
        return CommandOutcome(command, 'deferred')
    if not holds:
        return CommandOutcome(command, 'deferred')
    return None
