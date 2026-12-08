"""Offline control-timeout regressions. Only mock sockets or localhost simulators."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import test_scope_bridge as scope_tests
import test_t06_baseline as baseline_tests
from scope_bridge import RigolScope
from asc_test.automation.t06_baseline import (ScopeControlError, T06_CONTROL_ATTEMPTS, WaveformReadError,
                          committed_capture, load_checkpoint, resume_info, scope_control, start_scope)
from asc_test.automation.threshold_encoding import LEGACY_THRESHOLD_ENCODING


class ScopeControlRetryTests(unittest.TestCase):
    def test_read_timeout_recovers_on_fresh_attempt_and_reports_retries(self):
        wanted = {'acquisition': {'identity': 'RIGOL,MHO5054,SIM,1', 'triggerStatus': 'RUN'}}
        scope = Mock()
        scope.acquisition.side_effect = [TimeoutError('first timeout'),
                                         ScopeControlError('second timeout'), wanted]
        notices = []
        with patch('asc_test.automation.t06_baseline.time.sleep') as sleep:
            actual = scope_control(scope, {'type': 'acquisition-read'},
                                   on_retry=lambda **fields: notices.append(fields))
        self.assertIs(actual, wanted)
        self.assertEqual(scope.acquisition.call_count, 3)
        self.assertEqual([n['attempt'] for n in notices], [2, 3])
        self.assertTrue(all(n['maxAttempts'] == T06_CONTROL_ATTEMPTS for n in notices))
        self.assertEqual(sleep.call_count, 2)
        self.assertTrue(all(call.args == ({'type': 'acquisition-read'},)
                            for call in scope.acquisition.call_args_list))

    def test_six_attempt_limit_keeps_specific_last_failure_and_does_not_loop(self):
        self.assertEqual(T06_CONTROL_ATTEMPTS, 6)
        scope = Mock()
        scope.acquisition.side_effect = TimeoutError('response to *IDN? timed out')
        notices = []
        with patch('asc_test.automation.t06_baseline.time.sleep'):
            with self.assertRaisesRegex(ScopeControlError, r'6 fresh connections.*\*IDN\?'):
                scope_control(scope, {'type': 'acquisition-read'},
                              on_retry=lambda **fields: notices.append(fields))
        self.assertEqual(scope.acquisition.call_count, 6)
        self.assertEqual([n['attempt'] for n in notices], [2, 3, 4, 5, 6])

    def test_identity_and_invalid_setting_errors_are_not_network_retried(self):
        for error in (ValueError('Expected RIGOL MHO5054, received wrong identity'),
                      ValueError('Invalid scope sample-rate readback'),
                      RuntimeError('Scope did not accept Auto sweep')):
            with self.subTest(error=str(error)):
                scope = Mock()
                scope.acquisition.side_effect = error
                with patch('asc_test.automation.t06_baseline.time.sleep') as sleep:
                    with self.assertRaises(type(error)) as caught:
                        scope_control(scope, {'type': 'acquisition-read'})
                self.assertIs(caught.exception, error)
                scope.acquisition.assert_called_once()
                sleep.assert_not_called()

    def test_run_stop_toggle_and_single_or_stop_are_not_blindly_retried(self):
        for action in ('run-stop', 'single', 'stop'):
            with self.subTest(action=action):
                scope = Mock()
                with self.assertRaises(ValueError):
                    scope_control(scope, {'type': action})
                scope.acquisition.assert_not_called()

    def test_explicit_auto_run_retry_preserves_target_and_depth_candidates(self):
        scope = Mock()
        wanted = {'identity': 'RIGOL,MHO5054,SIM,1', 'triggerStatus': 'RUN', 'memoryDepth': 100000}
        scope.acquisition.side_effect = [TimeoutError('RUN status timed out'), {'acquisition': wanted}]
        with patch('asc_test.automation.t06_baseline.time.sleep'):
            actual = start_scope(scope, (100000,))
        self.assertIs(actual, wanted)
        self.assertEqual(scope.acquisition.call_count, 2)
        for call in scope.acquisition.call_args_list:
            self.assertEqual(call.args, ({'type': 'acquisition-read'},))
            self.assertEqual(call.kwargs, {'auto_run': True, 'depth_candidates': (100000,)})


class AcquisitionFailureContextTests(unittest.TestCase):
    def test_tcp_connect_timeout_is_named(self):
        with patch('scope_bridge.socket.create_connection', side_effect=TimeoutError('connect timed out')):
            with self.assertRaisesRegex(ScopeControlError, r'acquisition-read.*TCP connect.*connect timed out'):
                RigolScope('127.0.0.1', 5025).acquisition({'type': 'acquisition-read'})

    def test_read_timeout_names_the_specific_query(self):
        identity = b'RIGOL TECHNOLOGIES,MHO5054,SIM,1.0\n'
        for prefix, command in (([], '*IDN?'),
                                ([identity], ':TRIGger:STATus?'),
                                ([identity, b'RUN\n'], ':ACQuire:SRATe?')):
            with self.subTest(command=command):
                connection = scope_tests.ScpiConnection(b'')
                replies = [*prefix, TimeoutError('timed out')]
                with patch.object(connection.responses, 'readline', side_effect=replies):
                    with patch('scope_bridge.socket.create_connection', return_value=connection):
                        with self.assertRaises(ScopeControlError) as caught:
                            RigolScope('127.0.0.1', 5025).acquisition({'type': 'acquisition-read'})
                self.assertIn('response to ' + command, str(caught.exception))
                self.assertIn('timed out', str(caught.exception))
                self.assertEqual(connection.commands[-1], command)

    def test_identity_mismatch_is_value_error_and_sends_no_control_write(self):
        connection = scope_tests.ScpiConnection(b'OTHER,WRONG,SIM,1.0\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            with self.assertRaisesRegex(ValueError, 'Expected RIGOL MHO5054'):
                RigolScope('127.0.0.1', 5025).acquisition({'type': 'acquisition-read'}, auto_run=True)
        self.assertEqual(connection.commands, ['*IDN?'])


class BaselineControlRecoveryTests(unittest.TestCase):
    def local_case(self):
        case = baseline_tests.T06BaselineTests('test_complete_sweep_reads_two_periods_and_configures_generator_once')
        self.addCleanup(case.doCleanups)
        return case

    def test_reacquisition_recovers_transient_control_timeout_at_same_threshold(self):
        case = self.local_case()
        original_capture = RigolScope.capture_stopped
        original_control = RigolScope.acquisition
        transfer_calls = []
        retry_controls = []
        transfer_failed = False

        def transfer(scope, **options):
            nonlocal transfer_failed
            transfer_calls.append(options)
            if len(transfer_calls) == 1:
                transfer_failed = True
                raise WaveformReadError('SCPI response failed at :WAVeform:POINts?: timed out')
            return original_capture(scope, **options)

        def acquisition(scope, command, **options):
            if transfer_failed and len(transfer_calls) == 1 and options.get('auto_run'):
                retry_controls.append((dict(command), dict(options)))
                if len(retry_controls) <= 2:
                    raise ScopeControlError('SCPI acquisition failed at response to *IDN?: timed out')
            return original_control(scope, command, **options)

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(RigolScope, 'capture_stopped', transfer), patch.object(RigolScope, 'acquisition', acquisition):
                path, messages, scope_commands, _ = case.capture(Path(tmp), [0], {'type': 'finish'}, last_code=0)
            self.assertEqual(messages[-1]['state'], 'complete', messages[-3:])
            self.assertEqual(len(transfer_calls), 2)
            self.assertEqual(len(retry_controls), 3)
            record = json.loads((path / 'run.json').read_text())
            self.assertEqual([c['code'] for c in record['captures']], [0])
            self.assertEqual(len(record['controlRetries']), 2)
            self.assertEqual(len(list((path / 'retry_attempts').iterdir())), 1)
            self.assertEqual(len([m for m in messages if m['state'] == 'saved']), 1)
            self.assertTrue(any(m.get('phase') == 'retrying-control' for m in messages))
            self.assertEqual([c for c in scope_commands if c == ':SINGle'], [])
            capture = committed_capture(path, 0, LEGACY_THRESHOLD_ENCODING)
            self.assertEqual(capture['window']['cycles'], 2)
            metadata = json.loads((path / capture['folder'] / 'capture.json').read_text())
            self.assertEqual(metadata['scope']['probeSetupReadback'], dict.fromkeys(('1', '2', '3', '4'), 10))

    def test_committed_capture_is_not_reacquired_when_restore_run_exhausts(self):
        case = self.local_case()
        original_capture = RigolScope.capture_stopped
        original_control = RigolScope.acquisition
        transfer_calls = []
        restore_failures = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def transfer(scope, **options):
                transfer_calls.append(options)
                return original_capture(scope, **options)

            def acquisition(scope, command, **options):
                manifests = list(root.glob('*_T06_CH1_baseline/run.json'))
                committed = bool(manifests and json.loads(manifests[0].read_text())['captures'])
                if options.get('auto_run') and committed:
                    restore_failures.append(command)
                    raise ScopeControlError('SCPI acquisition failed at response to :TRIGger:STATus?: timed out')
                return original_control(scope, command, **options)

            with patch.object(RigolScope, 'capture_stopped', transfer), patch.object(RigolScope, 'acquisition', acquisition):
                path, messages, *_ = case.capture(root, [0, 1], {'type': 'finish'}, last_code=1)
            self.assertEqual(messages[-1]['state'], 'error')
            self.assertEqual(messages[-1]['completed'], 1)
            self.assertIn('already saved', messages[-1]['message'])
            self.assertIn('next unsaved threshold', messages[-1]['message'])
            self.assertEqual(len(restore_failures), T06_CONTROL_ATTEMPTS)
            self.assertEqual(len(transfer_calls), 1, 'Committed code must not be sampled again')
            self.assertFalse((path / 'retry_attempts').exists(), 'Committed data must not be archived as a failed transfer')
            self.assertFalse((path / 'code_01_0016mV').exists())
            saved = committed_capture(path, 0, LEGACY_THRESHOLD_ENCODING)
            self.assertEqual(saved['code'], 0)
            _, checkpoint = load_checkpoint(root, path.name)
            self.assertEqual(resume_info(path, checkpoint)['nextCode'], 1)
            self.assertEqual([c['code'] for c in checkpoint['captures']], [0])
            first_file = path / 'code_00_0008mV' / 'CH1.csv'
            fingerprint = hashlib.sha256(first_file.read_bytes()).hexdigest()

            chip = checkpoint['configuredChip']
            resumed = case.resume_request([
                {'type': 'start', 'protocol': 8, 'resumeRun': path.name, 'chip': chip},
                {'type': 'configure-chip', **chip},
                {'type': 'capture', 'code': 1, **chip, 'ch1Ctrl': 0x010d},
                {'type': 'finish'},
            ])
            self.assertEqual(resumed[-1]['state'], 'complete', resumed)
            self.assertEqual([m['code'] for m in resumed if m['state'] == 'saved'], [1])
            final = json.loads((path / 'run.json').read_text())
            self.assertEqual([c['code'] for c in final['captures']], [0, 1])
            self.assertEqual(hashlib.sha256(first_file.read_bytes()).hexdigest(), fingerprint)


if __name__ == '__main__':
    unittest.main()
