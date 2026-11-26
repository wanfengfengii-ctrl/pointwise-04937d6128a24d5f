from dataclasses import dataclass

from rooms.band import POOL_NAMES, RoomBand, RuleError


def _ensure_column(db, table, name, declaration):
    columns = {row[1] for row in db.execute(f'PRAGMA table_info({table})')}
    if name not in columns:
        db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {declaration}')


@dataclass(frozen=True)
class RoomRegistration:
    room: str
    band: RoomBand
    initial: tuple[int, int]
    status: str
    cycle_work: int | None = None
    clock: int = 0

    @property
    def cyclical(self):
        return self.cycle_work is not None

    def as_dict(self):
        result = {
            'room': self.room,
            'floor': self.band.floor,
            'ceiling': self.band.ceiling,
            'initial': dict(zip(POOL_NAMES, self.initial)),
            'status': self.status,
        }
        if self.cyclical:
            result['cycle_work'] = self.cycle_work
        return result


def initialize_rooms(db):
    db.execute('''CREATE TABLE IF NOT EXISTS rooms (
        room TEXT PRIMARY KEY NOT NULL,
        floor TEXT NOT NULL,
        ceiling TEXT NOT NULL,
        initial_a TEXT NOT NULL,
        initial_b TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('opening', 'open'))
    )''')
    _ensure_column(db, 'rooms', 'cycle_work', 'TEXT')
    _ensure_column(db, 'rooms', 'clock', "TEXT NOT NULL DEFAULT '0'")


def read_registration(db, room):
    row = db.execute(
        'SELECT floor, ceiling, initial_a, initial_b, status, cycle_work, clock FROM rooms WHERE room = ?',
        (room,),
    ).fetchone()
    if row is None:
        return None
    floor, ceiling, initial_a, initial_b, status, cycle_work, clock = row
    rate = None if cycle_work is None else int(cycle_work)
    return RoomRegistration(room, RoomBand(int(floor), int(ceiling)),
                            (int(initial_a), int(initial_b)), status, rate, int(clock))


def register_room(db, room, band, initial, cycle_work=None):
    original = read_registration(db, room)
    if original is not None:
        if (original.band, original.initial) != (band, initial):
            raise RuleError(409, 'room_conflict', 'Room already has a different registration')
        if cycle_work is not None and cycle_work != original.cycle_work:
            raise RuleError(409, 'room_conflict', 'Room cycle registration cannot change')
        return original
    db.execute('''INSERT INTO rooms (room, floor, ceiling, initial_a, initial_b, status, cycle_work, clock)
                  VALUES (?, ?, ?, ?, ?, 'opening', ?, '0')''',
               (room, str(band.floor), str(band.ceiling), str(initial[0]), str(initial[1]),
                None if cycle_work is None else str(cycle_work)))
    return RoomRegistration(room, band, initial, 'opening', cycle_work, 0)


def opening_allocations(db):
    return {
        room: (int(a), int(b))
        for room, a, b in db.execute(
            "SELECT room, initial_a, initial_b FROM rooms WHERE status = 'opening'"
        )
    }


def activate_registration(db, room):
    db.execute("UPDATE rooms SET status = 'open' WHERE room = ? AND status = 'opening'", (room,))
    return read_registration(db, room)


def advance_clock(db, room, expected):
    row = db.execute('UPDATE rooms SET clock = ? WHERE room = ? AND clock = ?',
                     (str(expected + 1), room, str(expected)))
    return row.rowcount == 1
