from dataclasses import dataclass


@dataclass(frozen=True)
class SwitchRequest:
    room: str
    switch_id: str
    target: tuple[int, int]
    status: str


@dataclass(frozen=True)
class SwitchStep:
    step_id: int
    room: str
    switch_id: str
    pool: str
    slots: int


def initialize_switch_store(db):
    db.execute('''CREATE TABLE IF NOT EXISTS switches (
        room TEXT NOT NULL REFERENCES rooms(room),
        switch_id TEXT NOT NULL,
        target_a TEXT NOT NULL,
        target_b TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('pending', 'completed')),
        PRIMARY KEY (room, switch_id)
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS active_switches (
        room TEXT PRIMARY KEY NOT NULL,
        switch_id TEXT NOT NULL,
        FOREIGN KEY (room, switch_id) REFERENCES switches(room, switch_id)
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS switch_steps (
        step_id INTEGER PRIMARY KEY AUTOINCREMENT,
        room TEXT NOT NULL,
        switch_id TEXT NOT NULL,
        pool TEXT NOT NULL CHECK (pool IN ('A', 'B')),
        slots TEXT NOT NULL,
        settled INTEGER NOT NULL DEFAULT 0 CHECK (settled IN (0, 1)),
        FOREIGN KEY (room, switch_id) REFERENCES switches(room, switch_id)
    )''')
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS one_outstanding_switch_step
                  ON switch_steps(room, switch_id) WHERE settled = 0''')


def create_request(db, room, switch_id, target):
    db.execute("INSERT INTO switches VALUES (?, ?, ?, ?, 'pending')",
               (room, switch_id, str(target[0]), str(target[1])))
    return SwitchRequest(room, switch_id, target, 'pending')


def read_request(db, room, switch_id):
    row = db.execute('SELECT target_a, target_b, status FROM switches WHERE room = ? AND switch_id = ?',
                     (room, switch_id)).fetchone()
    if row is None:
        return None
    a, b, status = row
    return SwitchRequest(room, switch_id, (int(a), int(b)), status)


def active_targets(db):
    return {
        room: (int(a), int(b))
        for room, a, b in db.execute('''
            SELECT s.room, s.target_a, s.target_b FROM switches AS s
            JOIN active_switches AS a ON a.room = s.room AND a.switch_id = s.switch_id
        ''')
    }


def read_outstanding_step(db, room, switch_id):
    row = db.execute('''SELECT step_id, pool, slots FROM switch_steps
                        WHERE room = ? AND switch_id = ? AND settled = 0''', (room, switch_id)).fetchone()
    if row is None:
        return None
    step_id, pool, slots = row
    return SwitchStep(step_id, room, switch_id, pool, int(slots))


def record_step(db, request, pool, slots):
    row = db.execute('INSERT INTO switch_steps (room, switch_id, pool, slots) VALUES (?, ?, ?, ?)',
                     (request.room, request.switch_id, pool, str(slots)))
    return SwitchStep(row.lastrowid, request.room, request.switch_id, pool, slots)


def record_step_outcome(db, step):
    db.execute('UPDATE switch_steps SET settled = 1 WHERE step_id = ? AND settled = 0', (step.step_id,))


def mark_switch_completed(db, request):
    row = db.execute("UPDATE switches SET status = 'completed' WHERE room = ? AND switch_id = ? AND status = 'pending'",
                     (request.room, request.switch_id))
    if row.rowcount != 1:
        raise RuntimeError('Expected one pending switch during confirmation')
