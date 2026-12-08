import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from asc_test.automation.t06_batch import BatchStore, serve_t06_batch, validate_batch_child
from asc_test.automation.t06_cooldown import (POLICY, cooldown_command, cooldown_status, ensure_cooldown,
                          release_cooldown_lease, require_cooldown_complete)
from test_t06_batch import CHIP, SCOPE, GENERATOR


class FakeTimer:
    def __init__(self, seconds, callback, args=()):
        self.seconds, self.callback, self.args = seconds, callback, args
        self.daemon, self.cancelled = False, False
    def start(self): pass
    def cancel(self): self.cancelled = True


class CooldownTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = BatchStore(Path(self.tmp.name))
        self.bridge = SimpleNamespace(runs_directory=Path(self.tmp.name), scope_control_lock=threading.Lock(),
                                      generator_control_lock=threading.Lock())
        self.time = 1000.0
        self.mono = 200.0
        self.output = 'ON'
        self.refuse_off = False
        self.calls = []
        self.addCleanup(lambda: [release_cooldown_lease(self.bridge, key) for key in list(getattr(self.bridge, 't06_cooldown_leases', {}))])
        for name, value in [('time.time', lambda: self.time), ('time.monotonic', lambda: self.mono), ('threading.Timer', FakeTimer)]:
            mocked = patch('asc_test.automation.t06_cooldown.' + name, value); mocked.start(); self.addCleanup(mocked.stop)
        owner = self
        class Generator:
            def __init__(self, ip, port): owner.calls.append(('connect', ip, port))
            def set_output(self, channel, enabled):
                owner.calls.append(('output', channel, enabled))
                if not owner.refuse_off: owner.output = 'ON' if enabled else 'OFF'
                return owner.output
            def query(self, command): owner.calls.append(('query', command)); return owner.output
            def close(self): owner.calls.append(('close',))
        self.generator = Generator
        self.batch = self.create()

    def create(self, **options):
        return self.store.command({'type': 'create', 'protocol': 1, 'gainCodes': list(range(8)),
                                   'chip': CHIP, 'scope': SCOPE, 'generator': GENERATOR, **options})[1]['batch']

    def advance(self, completed, *, all_done=False):
        path, manifest = self.store.load(self.batch['id'])
        for index, job in enumerate(manifest['jobs']):
            job['status'] = 'complete' if index < completed or all_done else 'planned'
        self.store.save(path, manifest)
        return path, manifest

    def request(self, action):
        return cooldown_command(self.bridge, self.store, {'type': action, 'protocol': 1,
                                                        'batchId': self.batch['id']}, self.generator)

    def test_five_completed_create_pending_and_block_next_job_and_child(self):
        self.advance(5)
        _, response = self.store.command({'type': 'status', 'protocol': 1, 'batchId': self.batch['id']})
        self.assertEqual(response['batch']['cooldown'], {'afterCompletedJobs': 5, 'state': 'pending'})
        self.assertEqual(response['batch']['cooldownPolicy'], POLICY)
        with self.assertRaisesRegex(ValueError, 'cooldown required'):
            self.store.command({'type': 'reserve-job', 'protocol': 1, 'batchId': self.batch['id'], 'jobId': 'job_006', 'chip': CHIP})
        with self.assertRaisesRegex(ValueError, 'cooldown required'):
            validate_batch_child(self.store.root, {'batchId': self.batch['id'], 'jobId': 'job_006'}, CHIP,
                                 self.batch['jobs'][5]['settings'], 1, 255)

    def test_finish_fifth_condition_commits_pending_before_next_reservation(self):
        path, manifest = self.advance(4)
        manifest['jobs'][4]['status']='active'
        self.store.save(path,manifest)
        with patch.object(self.store,'verify_complete',return_value={'captures':[{'code':1}]}):
            state,response=self.store.command({'type':'finish-job','protocol':1,'batchId':self.batch['id'],'jobId':'job_005'})
        self.assertEqual(state,'job-finished')
        self.assertEqual(response['batch']['cooldown'],{'afterCompletedJobs':5,'state':'pending'})
        # A missing finish response is recovered from this persisted state.
        _,saved=self.store.load(self.batch['id'])
        self.assertEqual(saved['cooldown']['state'],'pending')

    def test_status_is_instrument_read_only_and_prepare_endpoint_cannot_bypass(self):
        self.advance(5);self.request('cooldown-start');before=len(self.calls)
        _,response=self.request('cooldown-status')
        self.assertEqual(len(self.calls),before)
        self.assertFalse(response['cooldownStatus']['continuityUnverified'])
        class Client:
            def __init__(inner):
                inner.connection=inner;inner.messages=[]
                inner.frames=iter([(1,json.dumps({'type':'prepare-job','protocol':1,'batchId':self.batch['id'],'jobId':'job_006'}).encode()),(8,b'')])
            def settimeout(inner,value):pass
            def read_frame(inner):return next(inner.frames)
            def send_json(inner,value):inner.messages.append(value)
            def close(inner):pass
        client=Client()
        serve_t06_batch(client,self.bridge,prepare_job=lambda *_:self.fail('Preparation bypassed cooldown'))
        self.assertEqual(client.messages[0]['state'],'error')
        self.assertIn('cooldown required',client.messages[0]['message'])

    def test_off_is_verified_then_full_deadline_required_and_never_turns_on(self):
        self.advance(5)
        state, response = self.request('cooldown-start')
        self.assertEqual(state, 'cooldown-started')
        self.assertEqual(self.output, 'OFF')
        self.assertEqual(response['batch']['cooldown']['readyAtUnixSeconds'], 1120)
        self.assertEqual(response['cooldownStatus']['remainingSeconds'], 120)
        self.assertTrue(self.bridge.scope_control_lock.locked()); self.assertTrue(self.bridge.generator_control_lock.locked())
        self.time += 119; self.mono += 119
        with self.assertRaisesRegex(ValueError, 'full 120 seconds'): self.request('cooldown-finish')
        self.assertTrue(self.bridge.generator_control_lock.locked())
        self.time += 1; self.mono += 1
        state, response = self.request('cooldown-finish')
        self.assertEqual(state, 'cooldown-finished')
        self.assertEqual(response['batch']['cooldown']['state'], 'complete')
        self.assertFalse(self.bridge.scope_control_lock.locked()); self.assertFalse(self.bridge.generator_control_lock.locked())
        self.assertFalse(any(call[0]=='output' and call[2] for call in self.calls))
        before = len(self.calls)
        self.assertEqual(self.request('cooldown-finish')[0], 'cooldown-finished')
        self.assertEqual(self.request('cooldown-start')[0], 'cooldown-started')
        self.assertEqual(len(self.calls), before)
        self.store.command({'type': 'reserve-job', 'protocol': 1, 'batchId': self.batch['id'], 'jobId': 'job_006', 'chip': CHIP})

    def test_live_resume_keeps_deadline_but_lost_lease_restarts(self):
        self.advance(5); self.request('cooldown-start')
        self.time += 30; self.mono += 30
        _, response = self.request('cooldown-start')
        self.assertEqual(response['batch']['cooldown']['readyAtUnixSeconds'], 1120)
        release_cooldown_lease(self.bridge, self.batch['id'])
        _, response = self.request('cooldown-start')
        self.assertEqual(response['batch']['cooldown']['readyAtUnixSeconds'], 1150)
        self.assertEqual(response['cooldownStatus']['remainingSeconds'], 120)

    def test_off_failure_leaves_pending_and_releases_both_locks(self):
        self.advance(5); self.refuse_off = True
        with self.assertRaisesRegex(RuntimeError, 'confirm output OFF'): self.request('cooldown-start')
        _, manifest = self.store.load(self.batch['id'])
        self.assertEqual(manifest['cooldown']['state'], 'pending')
        self.assertEqual(manifest['events'][-1]['type'], 'cooldown-error')
        self.assertFalse(self.bridge.scope_control_lock.locked()); self.assertFalse(self.bridge.generator_control_lock.locked())

    def test_scope_lock_is_released_when_generator_is_busy(self):
        self.advance(5); self.bridge.generator_control_lock.acquire()
        try:
            with self.assertRaisesRegex(RuntimeError, 'busy'): self.request('cooldown-start')
            self.assertFalse(self.bridge.scope_control_lock.locked())
        finally: self.bridge.generator_control_lock.release()

    def test_clock_jump_cannot_shortcut_monotonic_duration(self):
        self.advance(5); self.request('cooldown-start')
        self.time += 500
        self.assertEqual(self.request('cooldown-status')[1]['cooldownStatus']['remainingSeconds'],120)
        with self.assertRaisesRegex(ValueError, 'full 120 seconds'): self.request('cooldown-finish')

    def test_ten_completed_requires_new_rest_and_final_condition_does_not(self):
        path, manifest = self.advance(10)
        manifest['cooldown'] = {'afterCompletedJobs': 5, 'state': 'complete', 'startedAtUnixSeconds': 100, 'readyAtUnixSeconds': 220}
        self.store.save(path, manifest)
        _, response = self.store.command({'type':'status', 'protocol':1, 'batchId':self.batch['id']})
        self.assertEqual(response['batch']['cooldown'], {'afterCompletedJobs':10, 'state':'pending'})
        path, manifest = self.advance(96)
        manifest.pop('cooldown', None); self.store.save(path, manifest)
        _, response = self.store.command({'type':'status', 'protocol':1, 'batchId':self.batch['id']})
        self.assertNotIn('cooldown', response['batch'])

    def test_skipped_conditions_do_not_count_and_pga_comparison_has_no_rest(self):
        manifest = copy.deepcopy(self.batch)
        for job in manifest['jobs'][:4]: job['status'] = 'complete'
        manifest['jobs'][4]['status'] = 'skipped'
        self.assertFalse(ensure_cooldown(manifest))
        comparison = self.create(profile='pga-comparison-v1', gainCodes=list(range(16)))
        self.assertNotIn('cooldownPolicy', comparison)
        self.batch = comparison
        with self.assertRaisesRegex(ValueError, 'large T06 campaign'): self.request('cooldown-start')

    def test_old_batch_gets_default_in_summary_without_load_rewriting(self):
        path, manifest = self.store.load(self.batch['id']); manifest.pop('cooldownPolicy'); self.store.save(path, manifest)
        before = (path/'batch.json').read_bytes()
        _, loaded = self.store.load(self.batch['id'])
        self.assertEqual(self.store.summary(path, loaded)['cooldownPolicy'], POLICY)
        self.assertEqual((path/'batch.json').read_bytes(), before)

    def test_tampered_policy_and_deadline_are_rejected(self):
        path, manifest = self.store.load(self.batch['id'])
        manifest['cooldownPolicy']['durationSeconds'] = 1; self.store.save(path, manifest)
        with self.assertRaisesRegex(ValueError, 'policy is fixed'): self.store.load(self.batch['id'])

    def test_boolean_protocol_is_rejected_before_instrument_access(self):
        with self.assertRaisesRegex(ValueError,'protocol 1'):
            cooldown_command(self.bridge,self.store,{'type':'cooldown-start','protocol':True,'batchId':self.batch['id']},self.generator)
        self.assertEqual(self.calls,[])

    def test_future_completed_count_cannot_bypass_a_rest(self):
        path, manifest = self.advance(5)
        manifest['cooldown'] = {'afterCompletedJobs':10,'state':'complete','startedAtUnixSeconds':100,'readyAtUnixSeconds':220}
        self.store.save(path,manifest)
        with self.assertRaisesRegex(ValueError,'Invalid campaign cooldown state'):self.store.load(self.batch['id'])

    def test_expiring_abandoned_lease_releases_locks_and_resume_stays_off(self):
        self.advance(5); self.request('cooldown-start')
        lease = self.bridge.t06_cooldown_leases[self.batch['id']]
        self.assertEqual(lease['timer'].seconds, 180)
        lease['timer'].callback()
        self.assertFalse(self.bridge.scope_control_lock.locked()); self.assertFalse(self.bridge.generator_control_lock.locked())
        self.assertEqual(self.output, 'OFF')
        self.assertTrue(self.request('cooldown-status')[1]['cooldownStatus']['continuityUnverified'])
        self.time += 180; self.mono += 180
        _, response = self.request('cooldown-start')
        self.assertEqual(response['batch']['cooldown']['readyAtUnixSeconds'], 1300)

    def test_abort_releases_lease_and_resume_waits_again(self):
        self.advance(5); self.request('cooldown-start')
        class Client:
            def __init__(inner):
                inner.connection=inner; inner.messages=[]
                inner.frames=iter([(1,json.dumps({'type':'abort','protocol':1,'batchId':self.batch['id']}).encode()),(8,b'')])
            def settimeout(inner, value):pass
            def read_frame(inner):return next(inner.frames)
            def send_json(inner, value):inner.messages.append(value)
            def close(inner):pass
        client=Client(); serve_t06_batch(client,self.bridge)
        self.assertEqual(client.messages[0]['batch']['cooldown']['state'],'pending')
        self.assertFalse(self.bridge.scope_control_lock.locked()); self.assertFalse(self.bridge.generator_control_lock.locked())
        self.assertEqual(self.output,'OFF')
        self.time += 10; self.mono += 10
        _,response=self.request('cooldown-start')
        self.assertEqual(response['batch']['cooldown']['readyAtUnixSeconds'],1130)


if __name__ == '__main__': unittest.main()
