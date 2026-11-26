from dataclasses import dataclass

from pools.quotas import QuotaConflict, apply_quota_change


class DeliveryUncertain(Exception):
    """The caller did not get a definitive result from the pool port."""


@dataclass(frozen=True)
class PoolCommand:
    room: str
    switch_id: str
    step_id: int
    pool: str
    slots: int


@dataclass(frozen=True)
class CommandOutcome:
    command: PoolCommand
    status: str


def _check_address(store, command):
    if command.pool != store.name or type(command.step_id) is not int or command.step_id < 1:
        raise QuotaConflict('Command has an invalid pool or step identity')
    if type(command.slots) is not int or command.slots < 0:
        raise QuotaConflict('Command has an invalid slot count')


def _read_outcome(db, command):
    row = db.execute('SELECT switch_id, slots FROM outcomes WHERE room = ? AND step_id = ?',
                     (command.room, command.step_id)).fetchone()
    if row is None:
        return None
    switch_id, slots = row
    if (switch_id, int(slots)) != (command.switch_id, command.slots):
        raise QuotaConflict('Step identity is bound to a different command')
    return CommandOutcome(command, 'committed')


def read_command_outcome(store, command):
    _check_address(store, command)
    with store.open() as db:
        return _read_outcome(db, command)


def submit_quota_command(store, command):
    _check_address(store, command)
    with store.write_transaction() as db:
        original = _read_outcome(db, command)
        if original is not None:
            return original
        row = db.execute('SELECT last_step FROM quotas WHERE room = ?', (command.room,)).fetchone()
        if row is None:
            raise QuotaConflict('Room has no established pool quota')
        if command.step_id <= row[0]:
            return CommandOutcome(command, 'superseded')
        apply_quota_change(db, command.room, command.slots)
        db.execute('UPDATE quotas SET last_step = ? WHERE room = ?', (command.step_id, command.room))
        db.execute('INSERT INTO outcomes (room, step_id, switch_id, slots) VALUES (?, ?, ?, ?)',
                   (command.room, command.step_id, command.switch_id, str(command.slots)))
    return CommandOutcome(command, 'committed')
