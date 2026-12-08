import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_t06_baseline as baseline_tests
import test_scope_bridge as scope_tests
import test_t06_batch as batch_tests
from scope_bridge import RigolScope
from asc_test.automation.t06_baseline import WaveformReadError, TwoPeriodTrace, _validate_legacy_csv, committed_capture, write_json
from asc_test.automation.threshold_encoding import THRESHOLD_ENCODING


class CaptureIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.folder = self.root / 'code_01_0008mV'
        self.folder.mkdir()
        self.metadata = {'code': 1, 'thresholdMillivolts': 8, 'folder': self.folder.name,
                         'thresholdEncoding': THRESHOLD_ENCODING,
                         'window': {'cycles': 2, 'pointsPerChannel': 2},
                         'scope': {'screenshotStatus': 'missing'},
                         'assessmentFile': 'assessment.json', 'assessmentStatus': 'ok'}
        for channel in range(1, 5):
            (self.folder / f'CH{channel}.csv').write_bytes(b'time_s,voltage_V\r\n0,0\r\n1e-9,1\r\n')
        (self.folder / 'assessment.json').write_text('{}')
        self.save()

    def save(self):
        (self.folder / 'capture.json').write_text(json.dumps(self.metadata))

    def read(self):
        return committed_capture(self.root, 1, THRESHOLD_ENCODING)

    def new_metadata(self):
        self.metadata.update(rawFileIntegrityVersion=1, rawFiles={
            f'CH{channel}.csv': {'bytes': (self.folder / f'CH{channel}.csv').stat().st_size, 'points': 2}
            for channel in range(1, 5)})
        self.save()

    def test_legacy_csv_is_validated_once_and_changed_version_cannot_use_cache(self):
        _validate_legacy_csv.cache_clear()
        self.assertEqual(self.read()['code'], 1)
        first = _validate_legacy_csv.cache_info()
        self.assertEqual(first.misses, 4)
        self.assertEqual(self.read()['code'], 1)
        self.assertEqual(_validate_legacy_csv.cache_info().misses, first.misses)
        (self.folder / 'CH1.csv').write_bytes(b'time_s,voltage_V\r\n')
        with self.assertRaisesRegex(ValueError, 'point count'):
            self.read()

    def test_legacy_header_and_exact_row_count_are_required(self):
        for content in (b'', b'other,header\n0,0\n1,1\n', b'time_s,voltage_V\n0,0\n',
                        b'time_s,voltage_V\n0,0\n1,1\n2,2\n'):
            with self.subTest(content=content):
                (self.folder / 'CH1.csv').write_bytes(content)
                with self.assertRaisesRegex(ValueError, 'CSV'):
                    self.read()

    def test_new_file_sizes_are_checked_without_scanning_all_csv_rows(self):
        self.new_metadata()
        with patch('asc_test.automation.t06_baseline._validate_legacy_csv', side_effect=AssertionError('Do not scan new CSVs')):
            self.assertEqual(self.read()['code'], 1)
        (self.folder / 'CH4.csv').write_bytes(b'time_s,voltage_V\r\n')
        with self.assertRaisesRegex(ValueError, 'size or point count'):
            self.read()

    def test_same_size_csv_edit_invalidates_legacy_cache(self):
        self.read()
        path = self.folder / 'CH1.csv'
        before = path.read_bytes()
        path.write_bytes(before.replace(b'time_s', b'TIME_S'))
        self.assertEqual(path.stat().st_size, len(before))
        with self.assertRaisesRegex(ValueError, 'header'):
            self.read()

    def test_new_file_metadata_cannot_hide_missing_channels_or_point_mismatch(self):
        self.new_metadata()
        self.metadata['rawFiles']['CH1.csv']['points'] = 1
        self.save()
        with self.assertRaisesRegex(ValueError, 'point count'):
            self.read()
        del self.metadata['rawFiles']['CH1.csv']
        self.save()
        with self.assertRaisesRegex(ValueError, 'metadata'):
            self.read()

    def test_new_commit_requires_explicit_screenshot_and_sampling_files(self):
        self.new_metadata()
        self.metadata.update(captureCommitVersion=1, samplingCheckFile='sampling_check.json',
            requiredFiles=[f'CH{channel}.csv' for channel in range(1, 5)] + ['assessment.json', 'sampling_check.json', 'scope.jpg'])
        self.metadata['scope'] = {'screenshotStatus': 'saved', 'screenshotFile': 'scope.jpg'}
        (self.folder / 'sampling_check.json').write_text('{}')
        (self.folder / 'scope.jpg').write_bytes(b'\xff\xd8\xffTEST')
        self.save()
        self.assertEqual(self.read()['screenshotStatus'], 'saved')
        for filename in ('scope.jpg', 'sampling_check.json', 'assessment.json'):
            path = self.folder / filename
            original = path.read_bytes()
            path.unlink()
            with self.subTest(filename=filename), self.assertRaisesRegex(ValueError, 'required.*file|assessment'):
                self.read()
            path.write_bytes(original)

    def test_incomplete_marker_prevents_capture_commit_recovery(self):
        (self.folder / 'INCOMPLETE.txt').write_text('not committed')
        self.assertIsNone(self.read())

    def test_json_fsync_failure_does_not_publish_success_file(self):
        target = self.folder / 'new_capture.json'
        with patch('asc_test.automation.t06_baseline.os.fsync', side_effect=OSError('External disk write failed')):
            with self.assertRaisesRegex(OSError, 'External disk write failed'):
                write_json(target, {'complete': True})
        self.assertFalse(target.exists())
        self.assertTrue(target.with_suffix('.tmp').exists())

    def test_raw_fsync_failure_closes_writer_and_propagates_before_commit(self):
        traces = TwoPeriodTrace(self.folder, 1000, .001, 100000)
        traces.writer = (self.folder / 'sync.csv').open('w')
        writer = traces.writer
        writer.write('time_s,voltage_V\n0,0\n')
        with patch('asc_test.automation.t06_baseline.os.fsync', side_effect=OSError('Delayed write failed')):
            with self.assertRaisesRegex(OSError, 'Delayed write failed'):
                traces.close()
        self.assertTrue(writer.closed)
        self.assertIsNone(traces.writer)


class CaptureTransportRetryTests(unittest.TestCase):
    def test_required_screenshot_stops_without_advancing_and_preserves_raw(self):
        case = baseline_tests.T06BaselineTests('test_complete_sweep_reads_two_periods_and_configures_generator_once')
        self.addCleanup(case.doCleanups)
        with tempfile.TemporaryDirectory() as tmp, \
                patch('asc_test.automation.t06_baseline.capture_save_policy', return_value={'version': 1, 'requireScreenshot': True}), \
                patch('asc_test.automation.t06_baseline.SCOPE_SCREENSHOT_TIMEOUT_SECONDS', .1):
            path, messages, *_ = case.capture(Path(tmp), [0], {'type': 'finish'}, last_code=0, screenshot_timeouts=4)
            self.assertEqual(messages[-1]['state'], 'error')
            self.assertEqual(messages[-1]['completed'], 0)
            self.assertIn('required screenshot is missing', messages[-1]['message'])
            folder = path / 'code_00_0008mV'
            self.assertEqual(len(list(folder.glob('CH*.csv'))), 4)
            self.assertTrue((folder / 'assessment.json').is_file())
            self.assertTrue((folder / 'INCOMPLETE.txt').exists())
            self.assertFalse((folder / 'scope.jpg').exists())
            record = json.loads((folder / 'capture.json').read_text())
            self.assertFalse(record['complete'])
            self.assertTrue(record['captureSavePolicy']['requireScreenshot'])
            self.assertIn('scope.jpg', record['requiredFiles'])
            self.assertNotIn('scope.jpg', record['files'])
            run = json.loads((path / 'run.json').read_text())
            self.assertEqual(run['status'], 'failed')
            self.assertEqual(run['captures'], [])
            self.assertTrue(run['lastIncompleteCapture']['rawDataPreserved'])
            self.assertIsNone(committed_capture(path, 0))

    def test_adaptive_query_send_timeout_is_classified_as_retryable(self):
        connection = scope_tests.ScpiConnection(b'')
        with patch.object(connection, 'sendall', side_effect=TimeoutError('send timed out')):
            with patch('scope_bridge.socket.create_connection', return_value=connection):
                with self.assertRaisesRegex(WaveformReadError, r'SCPI send failed at \*IDN\?'):
                    RigolScope('127.0.0.1', 5025).capture_stopped(adaptive_chunks=True)

    def test_adaptive_metadata_query_timeout_is_classified_as_retryable(self):
        connection = scope_tests.ScpiConnection(b'')
        with patch.object(connection.responses, 'read', side_effect=TimeoutError('timed out')):
            with patch('scope_bridge.socket.create_connection', return_value=connection):
                with self.assertRaisesRegex(WaveformReadError, r'SCPI response failed at \*IDN\?'):
                    RigolScope('127.0.0.1', 5025).capture_stopped(adaptive_chunks=True)

    def test_adaptive_connection_failure_is_classified_as_retryable(self):
        with patch('scope_bridge.socket.create_connection', side_effect=TimeoutError('connect timed out')):
            with self.assertRaisesRegex(WaveformReadError, 'capture connection failed'):
                RigolScope('127.0.0.1', 5025).capture_stopped(adaptive_chunks=True)

    def test_network_connection_failure_reacquires_with_existing_four_attempt_limit(self):
        case = baseline_tests.T06BaselineTests('test_complete_sweep_reads_two_periods_and_configures_generator_once')
        self.addCleanup(case.doCleanups)
        original = RigolScope.capture_stopped
        calls = []

        def transient(scope, **options):
            calls.append(options)
            if len(calls) <= 3:
                with patch('scope_bridge.socket.create_connection', side_effect=TimeoutError('connect timed out')):
                    return original(scope, **options)
            return original(scope, **options)

        with tempfile.TemporaryDirectory() as tmp, patch.object(RigolScope, 'capture_stopped', transient):
            path, messages, *_ = case.capture(Path(tmp), [0], {'type': 'finish'}, last_code=0)
            self.assertEqual(messages[-1]['state'], 'complete', messages[-3:])
            self.assertEqual(len(calls), 4)
            self.assertEqual(len(list((path / 'retry_attempts').iterdir())), 3)
            record = json.loads((path / 'code_00_0008mV' / 'capture.json').read_text())
            self.assertEqual(record['rawFileIntegrityVersion'], 1)
            for name, proof in record['rawFiles'].items():
                self.assertEqual(proof['bytes'], (path / 'code_00_0008mV' / name).stat().st_size)
                self.assertEqual(proof['points'], record['window']['pointsPerChannel'])

    def test_disk_write_error_is_not_retried_as_network_failure(self):
        case = baseline_tests.T06BaselineTests('test_complete_sweep_reads_two_periods_and_configures_generator_once')
        self.addCleanup(case.doCleanups)
        original = RigolScope.capture_stopped
        calls = []

        def count(scope, **options):
            calls.append(1)
            return original(scope, **options)

        with tempfile.TemporaryDirectory() as tmp:
            with patch('asc_test.automation.t06_baseline.TwoPeriodTrace.write', side_effect=OSError('Disk full')):
                with patch.object(RigolScope, 'capture_stopped', count):
                    path, messages, *_ = case.capture(Path(tmp), [0], {'type': 'finish'}, last_code=0)
            self.assertEqual(len(calls), 1)
            self.assertEqual(messages[-1]['state'], 'error')
            self.assertIn('Disk full', messages[-1]['message'])
            self.assertFalse((path / 'retry_attempts').exists())
            self.assertTrue((path / 'code_00_0008mV' / 'INCOMPLETE.txt').is_file())
            self.assertFalse((path / 'code_00_0008mV' / 'capture.json').exists())
            self.assertEqual(messages[-1]['completed'], 0)


class BatchRawIntegrityTests(unittest.TestCase):
    def test_truncated_legacy_raw_csv_cannot_advance_batch_job(self):
        case = batch_tests.BatchTests('test_cartesian_product_has_96_jobs_and_exact_six_inputs')
        case.setUp()
        self.addCleanup(case.doCleanups)
        batch = case.create(profile='pga-comparison-v1', gainCodes=list(range(16)))
        case.reserve(batch)
        child, run = case.child(batch, complete=True, status='aborted', include_files=True, capture_count=62)
        case.store.command({'type': 'link-job', 'protocol': 1, 'batchId': batch['id'],
                            'jobId': 'job_001', 'runName': child.name})
        target = child / run['captures'][0]['folder'] / 'CH1.csv'
        target.write_bytes(b'time_s,voltage_V\n')
        run['status'] = 'complete'
        (child / 'run.json').write_text(json.dumps(run))
        with self.assertRaisesRegex(ValueError, 'point count'):
            case.store.command({'type': 'finish-job', 'protocol': 1,
                                'batchId': batch['id'], 'jobId': 'job_001'})
        _, saved = case.store.load(batch['id'])
        self.assertNotEqual(saved['jobs'][0]['status'], 'complete')


if __name__ == '__main__':
    unittest.main()
