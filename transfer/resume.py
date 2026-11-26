import sqlite3

from pools.commands import read_command_outcome
from pools.storage import is_unavailable
from transfer.progression import advance_switch


def recover_outstanding_step(runtime, command):
    try:
        outcome = read_command_outcome(runtime.pools[command.pool], command)
    except sqlite3.OperationalError as error:
        if not is_unavailable(error):
            raise
        return None
    if outcome is not None:
        return outcome
    # The original durable identity is safe to send even if its first delivery is still in flight.
    return runtime.send_command(command)


def resume_switch(runtime, room, switch_id):
    return advance_switch(runtime, room, switch_id, recover_outstanding_step)
