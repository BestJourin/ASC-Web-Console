"""Bounded, read-only instrument recovery; sockets are mocked or localhost only."""

import hashlib
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

import test_t06_baseline as baseline_tests
import test_scope_bridge as scope_tests
from scope_bridge import RigolGenerator, RigolScope, SiglentSupply
from asc_test.automation.t06_instrument_read import (INSTRUMENT_READ_ATTEMPTS, InstrumentReadError,
                                 retry_instrument_read)
from asc_test.automation.threshold_encoding import THRESHOLD_ENCODING


class InstrumentReadRetryTests(unittest.TestCase):
    def test_transient_transport_failures_recover_with_bounded_backoff(self):
        wanted = {'measurement': {'voltage': 4.999, 'current': .087}}
        read = Mock(side_effect=[TimeoutError('voltage timed out'),
                                 EOFError('connection closed'), wanted])
        notices = []
        with patch('asc_test.automation.t06_instrument_read.time.sleep') as sleep:
            actual = retry_instrument_read(read, operation='SPD3303X CH1 measurements',
                on_retry=lambda **fields: notices.append(fields))
        self.assertIs(actual, wanted)
        self.assertEqual(read.call_count, 3)
        self.assertEqual([item['attempt'] for item in notices], [2, 3])
        self.assertTrue(all(item['maxAttempts'] == INSTRUMENT_READ_ATTEMPTS for item in notices))
        self.assertTrue(all(item['operation'] == 'SPD3303X CH1 measurements' for item in notices))
        self.assertEqual(sleep.call_count, 2)
        self.assertTrue(all(0 < call.args[0] <= 1 for call in sleep.call_args_list))

    def test_persistent_failure_stops_after_six_attempts_and_names_instrument(self):
        self.assertEqual(INSTRUMENT_READ_ATTEMPTS, 6)
        read = Mock(side_effect=TimeoutError('response to MEASure:CURRent? CH1 timed out'))
        notices = []
        with patch('asc_test.automation.t06_instrument_read.time.sleep'):
            with self.assertRaises(InstrumentReadError) as caught:
                retry_instrument_read(read, operation='SPD3303X CH1 output measurements',
                    on_retry=lambda **fields: notices.append(fields))
        message = str(caught.exception)
        self.assertIn('SPD3303X CH1', message)
        self.assertIn('6 fresh connections', message)
        self.assertIn('MEASure:CURRent? CH1', message)
        self.assertIsInstance(caught.exception.__cause__, TimeoutError)
        self.assertEqual(read.call_count, 6)
        self.assertEqual([item['attempt'] for item in notices], [2, 3, 4, 5, 6])

    def test_invalid_values_settings_and_filesystem_errors_are_not_retried(self):
        for error in (ValueError('power setting changed'), RuntimeError('output is OFF'),
                      PermissionError('cannot save metadata')):
            with self.subTest(error=type(error).__name__):
                read = Mock(side_effect=error)
                with patch('asc_test.automation.t06_instrument_read.time.sleep') as sleep:
                    with self.assertRaises(type(error)) as caught:
                        retry_instrument_read(read, operation='SPD3303X output')
                self.assertIs(caught.exception, error)
                read.assert_called_once()
                sleep.assert_not_called()

    def test_callback_reconnects_and_closes_failed_generator_before_re_reading(self):
        made = []

        class Generator:
            def __init__(self):
                self.closed = False
                self.number = len(made)
                made.append(self)
            def snapshot(self):
                if not self.number:
                    raise TimeoutError('DG4102 response to *IDN? timed out')
                return {'fresh': self.number}
            def close(self):
                self.closed = True

        def read_once():
            with closing(Generator()) as generator:
                return generator.snapshot()

        with patch('asc_test.automation.t06_instrument_read.time.sleep'):
            result = retry_instrument_read(read_once, operation='DG4102 snapshot')
        self.assertEqual(result, {'fresh': 1})
        self.assertEqual(len(made), 2)
        self.assertIsNot(made[0], made[1])
        self.assertTrue(all(item.closed for item in made))


class InstrumentFailureContextTests(unittest.TestCase):
    def test_generator_tcp_connect_failure_names_instrument_and_endpoint(self):
        with patch('scope_bridge.socket.create_connection', side_effect=TimeoutError('timed out')) as connect:
            with self.assertRaisesRegex(ConnectionError, r'DG4102 TCP connect 127[.]0[.]0[.]1:5555.*timed out'):
                RigolGenerator('127.0.0.1', 5555)
        connect.assert_called_once()

    def test_generator_query_failure_names_exact_command_without_replaying(self):
        connection = scope_tests.GeneratorConnection(b'')
        command = ':SOURce1:FREQuency?'
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            generator = RigolGenerator('127.0.0.1')
        with patch.object(connection, 'recv', side_effect=TimeoutError('timed out')):
            with self.assertRaises(TimeoutError) as caught:
                generator.query(command)
        self.assertIn('DG4102', str(caught.exception))
        self.assertIn(command, str(caught.exception))
        self.assertEqual(connection.commands, [command])

    def test_supply_measured_current_failure_names_query_and_sends_only_queries(self):
        connection = scope_tests.ScpiConnection(b'')
        replies = [b'SIGLENT,SPD3303X,SIM,1\n', b'5\n', b'.5\n', b'0x0024\n',
                   b'4.999\n', TimeoutError('timed out')]
        with patch.object(connection.responses, 'readline', side_effect=replies), \
             patch('scope_bridge.socket.create_connection', return_value=connection):
            with self.assertRaises(TimeoutError) as caught:
                SiglentSupply('127.0.0.1').configure({'type': 'read', 'channel': 2})
        self.assertIn('SPD3303X', str(caught.exception))
        self.assertIn('MEASure:CURRent? CH2', str(caught.exception))
        self.assertEqual(connection.commands, ['*IDN?', 'CH2:VOLTage?', 'CH2:CURRent?',
            'SYSTem:STATus?', 'MEASure:VOLTage? CH2', 'MEASure:CURRent? CH2'])

    def test_supply_write_acknowledgement_failure_is_not_replayed(self):
        connection = scope_tests.ScpiConnection(b'')
        replies = [b'SIGLENT,SPD3303X,SIM,1\n', b'0x0014\n', b'.1\n', TimeoutError('timed out')]
        with patch.object(connection.responses, 'readline', side_effect=replies), \
             patch('scope_bridge.socket.create_connection', return_value=connection):
            with self.assertRaises(TimeoutError) as caught:
                SiglentSupply('127.0.0.1').configure({'type': 'apply', 'channel': 1, 'voltage': 5, 'current': .1})
        self.assertIn('CH1:VOLTage?', str(caught.exception))
        self.assertEqual(connection.commands.count('CH1:CURRent 0.1'), 1)
        self.assertEqual(connection.commands.count('CH1:VOLTage 5'), 1)
        self.assertFalse(any(command.startswith('OUTPut') for command in connection.commands))


class BaselineInstrumentReadRecoveryTests(unittest.TestCase):
    def local_case(self):
        case = baseline_tests.T06BaselineTests('test_complete_sweep_reads_two_periods_and_configures_generator_once')
        self.addCleanup(case.doCleanups)
        return case

    def campaign_capture(self, case, root, codes):
        settings = {'gainCode': 4, 'vrhMode': 0, 'frequencyHz': 1000, 'amplitudeVpp': 1,
                    'powerLevels': dict.fromkeys(('pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp'), 3)}
        return case.capture(root, codes, {'type': 'abort'}, amplitude=1, settings=settings,
            protocol=12, start_code=1, last_code=255, encoding=THRESHOLD_ENCODING,
            sampling_policy='two-cycles-target-points-v1', dynamic_sampling=True,
            batch_mode=True, campaign_job_index=4)

    def test_generator_timeout_recovers_same_paused_record_with_fresh_connection(self):
        case = self.local_case()
        original_capture = RigolScope.capture_stopped
        original_snapshot = RigolGenerator.snapshot
        state = {'capturing': False, 'transfers': 0}
        generators = []

        def capture(scope, **options):
            state['capturing'] = True
            state['transfers'] += 1
            try:
                return original_capture(scope, **options)
            finally:
                state['capturing'] = False

        def snapshot(generator):
            if state['capturing']:
                generators.append(generator)
                if len(generators) == 1:
                    raise TimeoutError('DG4102 response to :SOURce1:FREQuency? timed out')
            return original_snapshot(generator)

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(RigolScope, 'capture_stopped', capture), \
                 patch.object(RigolGenerator, 'snapshot', snapshot), \
                 patch('asc_test.automation.t06_instrument_read.time.sleep'):
                path, messages, _, commands = case.capture(Path(tmp), [0], {'type': 'finish'}, last_code=0)
            self.assertEqual(messages[-1]['state'], 'complete', messages[-3:])
            self.assertEqual(state['transfers'], 1, 'Read retry must preserve the already paused record')
            self.assertEqual(len(generators), 2)
            self.assertIsNot(generators[0], generators[1])
            self.assertEqual(generators[0].connection.fileno(), -1)
            self.assertEqual(len([message for message in messages if message['state'] == 'saved']), 1)
            self.assertTrue(any(message.get('phase') == 'retrying-read' for message in messages))
            manifest = json.loads((path / 'run.json').read_text())
            self.assertEqual(len(manifest['captures']), 1)
            self.assertEqual(len(manifest['instrumentReadRetries']), 1)
            self.assertFalse((path / 'retry_attempts').exists())
            self.assertEqual(len([command for command in commands if command == ':OUTPut1:STATe ON']), 1,
                             'A read retry must not re-enable or toggle the generator')

    def test_supply_timeout_recovers_and_saves_fresh_measurement_at_each_threshold(self):
        case = self.local_case()
        original_capture = RigolScope.capture_stopped
        state = {'capturing': False, 'transfers': 0, 'reads': 0, 'failures': 0}

        def capture(scope, **options):
            state['capturing'] = True
            state['transfers'] += 1
            try:
                return original_capture(scope, **options)
            finally:
                state['capturing'] = False

        def read(read_once, *, operation, on_retry=None):
            if state['capturing'] and ('SPD3303X' in operation or 'supply' in operation.lower()):
                def supply_once():
                    state['reads'] += 1
                    if state['failures'] == 0:
                        state['failures'] += 1
                        raise TimeoutError('SPD3303X response to MEASure:CURRent? CH2 timed out')
                    result = read_once()
                    # Distinct, valid simulated measurements prove snapshots are not reused.
                    manifest_file, = root.glob('*_T06_CH1_baseline/run.json')
                    committed = len(json.loads(manifest_file.read_text())['captures'])
                    result['measurement']['measuredCurrentAmps'] = .12 + (committed + 1) / 1000
                    return result
                return retry_instrument_read(supply_once, operation=operation, on_retry=on_retry)
            return retry_instrument_read(read_once, operation=operation, on_retry=on_retry)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(RigolScope, 'capture_stopped', capture), \
                 patch('asc_test.automation.t06_baseline.retry_instrument_read', read), \
                 patch('asc_test.automation.t06_instrument_read.time.sleep'):
                path, messages, _, _ = self.campaign_capture(case, Path(tmp), [1, 2])
            self.assertEqual(messages[-1]['state'], 'aborted', messages[-3:])
            self.assertGreaterEqual(state['transfers'], 2)
            self.assertEqual(state['reads'], state['transfers'] + 1)
            manifest = json.loads((path / 'run.json').read_text())
            self.assertEqual([entry['code'] for entry in manifest['captures']], [1, 2])
            self.assertEqual(len(manifest['instrumentReadRetries']), 1)
            measurements = []
            for entry in manifest['captures']:
                record = json.loads((path / entry['folder'] / 'capture.json').read_text())
                measurements.append(record['supplyMeasurement']['measuredCurrentAmps'])
                self.assertEqual(entry['supplyMeasurement'], record['supplyMeasurement'])
            self.assertAlmostEqual(measurements[0], .121)
            self.assertAlmostEqual(measurements[1], .122)
            self.assertTrue(all(command['type'] == 'read' for command in case.supply_reads))
            self.assertFalse((path / 'retry_attempts').exists())

    def test_exhausted_supply_read_retains_committed_files_and_next_unsaved_code(self):
        case = self.local_case()
        original_capture = RigolScope.capture_stopped
        state = {'capturing': False, 'transfers': 0, 'failures': 0}
        first_fingerprint = {}

        def capture(scope, **options):
            state['capturing'] = True
            state['transfers'] += 1
            try:
                return original_capture(scope, **options)
            finally:
                state['capturing'] = False

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def read(read_once, *, operation, on_retry=None):
                manifest_files = list(root.glob('*_T06_CH1_baseline/run.json'))
                committed = json.loads(manifest_files[0].read_text())['captures'] if manifest_files else []
                if state['capturing'] and committed and ('SPD3303X' in operation or 'supply' in operation.lower()):
                    first, = root.glob('*_T06_CH1_baseline/code_01_0008mV/CH1.csv')
                    first_fingerprint.setdefault('before', hashlib.sha256(first.read_bytes()).hexdigest())
                    def failed_read():
                        state['failures'] += 1
                        raise TimeoutError('SPD3303X response to MEASure:VOLTage? CH2 timed out')
                    return retry_instrument_read(failed_read, operation=operation, on_retry=on_retry)
                return retry_instrument_read(read_once, operation=operation, on_retry=on_retry)

            with patch.object(RigolScope, 'capture_stopped', capture), \
                 patch('asc_test.automation.t06_baseline.retry_instrument_read', read), \
                 patch('asc_test.automation.t06_instrument_read.time.sleep'):
                path, messages, _, _ = self.campaign_capture(case, root, [1, 2])
            self.assertEqual(messages[-1]['state'], 'error', messages[-3:])
            self.assertEqual(messages[-1]['completed'], 1)
            self.assertIn('SPD3303X', messages[-1]['message'])
            self.assertIn('MEASure:VOLTage? CH2', messages[-1]['message'])
            self.assertIn('6 fresh connections', messages[-1]['message'])
            self.assertEqual(state['failures'], 6)
            self.assertGreaterEqual(state['transfers'], 2)
            manifest = json.loads((path / 'run.json').read_text())
            self.assertEqual([entry['code'] for entry in manifest['captures']], [1])
            self.assertEqual(manifest['lastFailure']['nextCode'], 2)
            self.assertEqual(len(manifest['instrumentReadRetries']), 5)
            self.assertFalse((path / 'code_02_0016mV' / 'capture.json').exists())
            first = path / 'code_01_0008mV' / 'CH1.csv'
            self.assertEqual(first_fingerprint['before'], hashlib.sha256(first.read_bytes()).hexdigest())
            self.assertEqual(len([message for message in messages if message['state'] == 'saved']), 1)


if __name__ == '__main__':
    unittest.main()
