from tests.support import ServiceTestCase, record_scenario


class CycleTestCase(ServiceTestCase):
    def open_cycle(self, *, initial=None, cycle_work=1, room='main', floor=1, ceiling=3):
        body = {'room': room, 'floor': floor, 'ceiling': ceiling,
                'initial': {'A': 1, 'B': 1} if initial is None else initial}
        if cycle_work is not None:
            body['cycle_work'] = cycle_work
        status, result = self.service.request('/rooms', body=body)
        self.assertEqual((status, result['status']), (200, 'open'), result)
        return result

    def promise(self, segment, work=1, due=1, room='main'):
        return self.service.request('/segments', body={'room': room, 'segment': segment,
                                                       'work': work, 'due': due})

    def tick(self, cycle, room='main'):
        return self.service.request('/tick', body={'room': room, 'cycle': cycle})

    def assignments(self, body, field):
        return {row['segment']: row['pool'] for row in body[field]}

    def assert_promised(self, response, segment, due):
        status, body = response
        self.assertEqual(status, 200, body)
        self.assertEqual(body['status'], 'promised')
        self.assertEqual((body['segment'], body['due']), (segment, due))
        return body


class CyclePromiseTests(CycleTestCase):
    def test_cycle_registration_is_part_of_identity(self):
        opened = self.open_cycle(cycle_work=2)
        self.assertEqual(opened['cycle_work'], 2)
        self.assertEqual(self.service.request('/rooms', body={
            'room': 'main', 'floor': 1, 'ceiling': 3, 'initial': {'A': 1, 'B': 1}, 'cycle_work': 2})[0], 200)
        self.assertEqual(self.service.request('/rooms', body={
            'room': 'main', 'floor': 1, 'ceiling': 3, 'initial': {'A': 1, 'B': 1}, 'cycle_work': 3})[0], 409)
        self.assertEqual(self.service.request('/rooms', body={
            'room': 'main', 'floor': 1, 'ceiling': 3, 'initial': {'A': 2, 'B': 0}, 'cycle_work': 2})[0], 409)
        self.assertEqual(self.service.request('/rooms', body={
            'room': 'main', 'floor': 1, 'ceiling': 3, 'initial': {'A': 1, 'B': 1}, 'cycle_work': True})[0], 400)
        self.assertEqual(self.service.request('/rooms', body={
            'room': 'main', 'floor': 1, 'ceiling': 3, 'initial': {'A': 1, 'B': 1}, 'cycle_work': 0})[0], 400)

    def test_promise_identity_and_validation(self):
        self.open_cycle()
        first = self.assert_promised(self.promise('L', 2, 2), 'L', 2)
        self.assertEqual(self.assert_promised(self.promise('L', 2, 2), 'L', 2), first)
        self.assertEqual(self.promise('L', 2, 3)[0], 409)
        self.assertEqual(self.promise('L', 3, 2)[0], 409)
        self.assertEqual(self.promise('L', 2, 2, room='missing')[0], 404)
        for due in (True, '2', 2.5, None):
            self.assertEqual(self.promise('bad-due', 1, due)[0], 400)
        for work in (True, 0, -1, '1'):
            self.assertEqual(self.promise('bad-work', work, 1)[0], 400)
        self.service.open_room(room='plain', floor=6, ceiling=10, initial={'A': 8, 'B': 0})
        self.assertEqual(self.service.request('/segments', body={
            'room': 'plain', 'segment': 'plain-1', 'work': 1, 'due': 2})[0], 400)
        self.assertEqual(self.service.request('/segments', body={
            'room': 'plain', 'segment': 'plain-1', 'work': 1})[0], 200)
        self.assertEqual(self.service.request('/segments', body={
            'room': 'main', 'segment': 'cycle-no-due', 'work': 1})[0], 400)

    def test_duration_rounds_up_against_the_clock(self):
        self.open_cycle(cycle_work=2)
        self.assert_promised(self.promise('long', 3, 2), 'long', 2)
        current = self.tick(0)
        self.assertEqual(set(self.assignments(current[1], 'started')), {'long'})
        self.assertEqual(self.assignments(current[1], 'completed'), {})
        current = self.tick(1)
        self.assertEqual(set(self.assignments(current[1], 'completed')), {'long'})
        # Boundary 1 is already behind the clock, so it can no longer be promised.
        self.assertEqual(self.promise('late', 1, 1)[0], 409)
        self.assert_promised(self.promise('soon', 1, 3), 'soon', 3)
        record_scenario('cycle_duration', {'work': 3, 'cycle_work': 2, 'due': 2}, 'promised', 'promised',
                        {'completes_at': 2}, {'completes_at': 2},
                        ['work/schedule.py', 'work/cycle.py', 'rooms/registration.py'],
                        'Three units at two per cycle need two cycles and finish on boundary two.')


class CycleTickTests(CycleTestCase):
    def test_tick_rejects_stale_repeat_ordinary_and_invalid(self):
        self.open_cycle()
        self.assertEqual(self.tick(1)[0], 409)
        self.assertEqual(self.tick(-1)[0], 400)
        self.assertEqual(self.tick(True)[0], 400)
        self.assertEqual(self.tick('0')[0], 400)
        self.assertEqual(self.tick(0, room='missing')[0], 404)
        self.service.open_room(room='plain', floor=6, ceiling=10, initial={'A': 8, 'B': 0})
        self.assertEqual(self.tick(0, room='plain')[0], 409)
        self.assertEqual(self.tick(0)[0], 200)
        self.assertEqual(self.tick(0)[0], 409)
        self.assertEqual(self.tick(2)[0], 409)
        self.assertEqual(self.service.request('/tick', body={'room': 'main'})[0], 400)

    def test_manual_completion_is_refused(self):
        self.open_cycle()
        self.assert_promised(self.promise('L', 2, 2), 'L', 2)
        self.assertEqual(self.service.complete('L', 'A')[0], 409)
        current = self.tick(0)
        started = self.assignments(current[1], 'started')
        self.assertEqual(self.service.complete('L', started['L'])[0], 409)
        self.assertEqual(self.service.complete('unknown', 'A')[0], 404)

    def test_empty_tick_advances_the_clock(self):
        self.open_cycle()
        first = self.tick(0)[1]
        self.assertEqual((first['cycle'], first['started'], first['completed']), (0, [], []))
        self.assertEqual(self.tick(1)[0], 200)
        self.assert_promised(self.promise('now', 1, 3), 'now', 3)


class CycleDispatchTests(CycleTestCase):
    def test_started_segments_hold_their_original_pool(self):
        self.open_cycle(initial={'A': 1, 'B': 0})
        self.assert_promised(self.promise('L', 2, 2), 'L', 2)
        current = self.tick(0)
        self.assertEqual(self.assignments(current[1], 'started'), {'L': 'A'})
        status, pending = self.service.switch('drain', {'A': 0, 'B': 1})
        self.assertEqual((status, pending['status']), (202, 'pending'))
        # The surplus pool may grow, but L's slot in A must stay until its boundary.
        self.assertEqual(self.service.actual_pair()[0], 1)
        self.assertEqual(self.service.switch('drain', {'A': 0, 'B': 1})[0], 202)
        current = self.tick(1)
        self.assertEqual(self.assignments(current[1], 'completed'), {'L': 'A'})
        status, receipt = self.service.switch('drain', {'A': 0, 'B': 1})
        self.assertEqual((status, receipt['allocation']), (200, {'A': 0, 'B': 1}))
        self.assertEqual(self.service.actual_pair(), (0, 1))
        record_scenario('fixed_pool', {'initial': [1, 0], 'target': [0, 1], 'started': 'L'},
                        [1, 0], [1, 0],
                        {'pool': 'A', 'receipt': True}, {'pool': 'A', 'receipt': bool(receipt['receipt'])},
                        ['work/schedule.py', 'work/cycle.py', 'transfer/progression.py'],
                        'A started segment keeps its slot in A until its own boundary.')

    def test_promise_protects_all_unsettled_deadlines(self):
        self.open_cycle()
        self.assert_promised(self.promise('L', 2, 2), 'L', 2)
        self.assert_promised(self.promise('U', 1, 1), 'U', 1)
        status, pending = self.service.switch('drain', {'A': 0, 'B': 1})
        self.assertEqual((status, pending['status']), (202, 'pending'))
        self.assertEqual(self.service.actual_pair(), (1, 1))
        current = self.tick(0)
        started = self.assignments(current[1], 'started')
        self.assertEqual(set(started), {'L', 'U'})
        self.assertEqual(set(started.values()), {'A', 'B'})
        self.assertEqual(self.assignments(current[1], 'completed'), {'U': started['U']})
        current = self.tick(1)
        self.assertEqual(self.assignments(current[1], 'completed'), {'L': started['L']})
        self.assertEqual(self.service.actual_pair(), (1, 1))
        status, receipt = self.service.switch('drain', {'A': 0, 'B': 1})
        self.assertEqual((status, receipt['allocation']), (200, {'A': 0, 'B': 1}))
        self.assertEqual(self.service.actual_pair(), (0, 1))
        self.service.restart()
        self.assertEqual(self.service.read_switch('drain'), (200, receipt))
        self.assertEqual(self.promise('L', 2, 2)[0], 200)
        self.assertEqual(self.promise('L', 2, 3)[0], 409)
        record_scenario('protected', {'promises': [['L', 2, 2], ['U', 1, 1]], 'target': [0, 1]},
                        'deferred', status, {'started': ['L', 'U'], 'completed': ['U']},
                        {'started': sorted(started), 'completed': ['U']},
                        ['work/schedule.py', 'work/cycle.py', 'transfer/progression.py'],
                        'Both promises stay schedulable, so the reduction waits until they clear.')

    def test_deferred_promise_does_not_bind_the_number(self):
        self.open_cycle(initial={'A': 0, 'B': 1})
        self.service.lose_next('before')
        status, pending = self.service.switch('drain', {'A': 1, 'B': 1})
        self.assertEqual((status, pending['status']), (202, 'pending'))
        self.assertEqual(self.service.actual_pair(), (0, 1))
        self.assert_promised(self.promise('P', 1, 1), 'P', 1)
        # Two one-cycle jobs cannot share the single B slot today, but the extra A slot will allow it.
        status, deferred = self.promise('Q', 1, 1)
        self.assertEqual((status, deferred['status']), (202, 'deferred'), deferred)
        command, = self.service.held
        self.service.redeliver(command)
        self.assertEqual(self.service.actual_pair(), (1, 1))
        self.assert_promised(self.promise('Q', 1, 1), 'Q', 1)
        self.assert_promised(self.promise('P', 1, 1), 'P', 1)
        current = self.tick(0)
        self.assertEqual(set(self.assignments(current[1], 'started')), {'P', 'Q'})
        self.assertEqual(set(self.assignments(current[1], 'completed')), {'P', 'Q'})
        # Q was never bound while deferred, so its number stays free for other parameters.
        self.assert_promised(self.promise('R', 2, 4), 'R', 4)


class CycleSwitchTests(CycleTestCase):
    def test_lost_reply_before_commit_keeps_promises(self):
        self.open_cycle()
        self.service.lose_next('before')
        status, pending = self.service.switch('drain', {'A': 0, 'B': 1})
        self.assertEqual((status, pending['status']), (202, 'pending'))
        command, = self.service.held
        self.service.restart()
        self.assert_promised(self.promise('L', 2, 2), 'L', 2)
        self.assert_promised(self.promise('U', 1, 1), 'U', 1)
        # The delayed step arrives after both promises exist; it must not land.
        self.service.redeliver(command)
        self.assertEqual(self.service.actual_pair(), (1, 1))
        current = self.tick(0)
        started = self.assignments(current[1], 'started')
        self.assertEqual(set(started), {'L', 'U'})
        self.assertEqual(self.assignments(current[1], 'completed'), {'U': started['U']})
        current = self.tick(1)
        self.assertEqual(self.assignments(current[1], 'completed'), {'L': started['L']})
        status, receipt = self.service.switch('drain', {'A': 0, 'B': 1})
        self.assertEqual((status, receipt['allocation']), (200, {'A': 0, 'B': 1}))
        self.assertEqual(self.service.actual_pair(), (0, 1))
        status, reverse = self.service.switch('return', {'A': 1, 'B': 1})
        self.assertEqual((status, reverse['allocation']), (200, {'A': 1, 'B': 1}))
        self.service.redeliver(command)
        self.assertEqual(self.service.actual_pair(), (1, 1))
        self.assertEqual(self.service.read_switch('drain'), (200, receipt))
        record_scenario('lost_before', {'loss': 'before_commit', 'command': 'A->0'},
                        [1, 1], [1, 1],
                        {'pool_after_redelivery': [1, 1]},
                        {'pool_after_redelivery': list(self.service.actual_pair())},
                        ['transfer/resume.py', 'work/cycle.py', 'pools/commands.py'],
                        'The delayed reduction cannot land while two promises still need both slots.')

    def test_lost_reply_after_commit_uses_the_new_supply(self):
        self.open_cycle()
        self.service.lose_next('after', lambda command: command.pool == 'A')
        status, pending = self.service.switch('drain', {'A': 0, 'B': 1})
        self.assertEqual((status, pending['status']), (202, 'pending'))
        self.assertEqual(self.service.actual_pair(), (0, 1))
        command, = self.service.held
        self.service.restart()
        self.assert_promised(self.promise('L', 2, 2), 'L', 2)
        status, rejected = self.promise('U', 1, 1)
        self.assertEqual((status, rejected['error']), (409, 'infeasible_promise'))
        current = self.tick(0)
        self.assertEqual(self.assignments(current[1], 'started'), {'L': 'B'})
        self.assertEqual(self.assignments(current[1], 'completed'), {})
        current = self.tick(1)
        self.assertEqual(self.assignments(current[1], 'completed'), {'L': 'B'})
        status, receipt = self.service.switch('drain', {'A': 0, 'B': 1})
        self.assertEqual(status, 200)
        self.service.redeliver(command)
        self.assertEqual(self.service.actual_pair(), (0, 1))
        self.assertEqual(self.service.read_switch('drain'), (200, receipt))
