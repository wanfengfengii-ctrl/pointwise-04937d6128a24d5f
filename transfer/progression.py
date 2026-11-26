from handover.receipts import write_receipt
from handover.replay import read_switch
from pools.commands import PoolCommand
from pools.readback import read_pool
from rooms.band import POOL_NAMES
from rooms.status import require_open_room
from transfer.exclusivity import read_active_switch, release_active_switch
from transfer.store import (
    mark_switch_completed, read_outstanding_step, read_request, record_step, record_step_outcome,
)
from work.admission import dispatch_waiting
from work.cycle import promises_hold
from work.schedule import PlanTooComplex


def _adjustments(band, current, target):
    for index, pool in enumerate(POOL_NAMES):
        other = current[1 - index]
        candidate = max(band.floor - other, min(band.ceiling - other, target[index]))
        if candidate != current[index]:
            yield pool, candidate


def choose_next_adjustment(db, room, band, current, target):
    """Return the next step only when it keeps every unsettled cycle promise feasible."""
    try:
        for pool, candidate in _adjustments(band, current, target):
            alternative = list(current)
            alternative[POOL_NAMES.index(pool)] = candidate
            if promises_hold(db, room, tuple(alternative)):
                return pool, candidate
    except PlanTooComplex:
        return None
    return None


def _actual_allocation(pools, room):
    return tuple(read_pool(pools[pool], room).slots for pool in POOL_NAMES)


def confirm_switch(db, pools, request):
    if read_outstanding_step(db, request.room, request.switch_id) is not None:
        return False
    if _actual_allocation(pools, request.room) != request.target:
        return False
    if read_active_switch(db, request.room) != request.switch_id:
        raise RuntimeError('Switch lost its position before confirmation')
    mark_switch_completed(db, request)
    write_receipt(db, request.room, request.switch_id, request.target)
    release_active_switch(db, request)
    return True


def _as_command(step):
    return PoolCommand(step.room, step.switch_id, step.step_id, step.pool, step.slots)


def advance_switch(runtime, room, switch_id, recover):
    while True:
        with runtime.transaction(write=True) as db:
            request = read_request(db, room, switch_id)
            if request is None or request.status == 'completed':
                return read_switch(db, room, switch_id)
            if read_active_switch(db, room) != switch_id:
                raise RuntimeError('Pending switch does not own the active position')
            step = read_outstanding_step(db, room, switch_id)
            is_new = step is None
            if is_new:
                actual = _actual_allocation(runtime.pools, room)
                if None in actual:
                    return read_switch(db, room, switch_id)
                if actual == request.target:
                    confirm_switch(db, runtime.pools, request)
                    return read_switch(db, room, switch_id)
                band = require_open_room(db, room).band
                if not band.contains(sum(actual)):
                    raise RuntimeError('Current allocation violates the room service band')
                adjustment = choose_next_adjustment(db, room, band, actual, request.target)
                if adjustment is None:
                    # No step preserves every promise; leave the request pending.
                    return read_switch(db, room, switch_id)
                step = record_step(db, request, *adjustment)

        command = _as_command(step)
        # Never hold the application writer transaction across a delivery or its reply.
        outcome = runtime.send_command(command) if is_new else recover(runtime, command)
        if outcome is None or outcome.status == 'deferred':
            with runtime.transaction() as db:
                return read_switch(db, room, switch_id)
        if outcome.command != command or outcome.status != 'committed':
            raise RuntimeError('Pool did not confirm the outstanding step')
        with runtime.transaction(write=True) as db:
            record_step_outcome(db, step)
            dispatch_waiting(db, runtime.pools, room)
