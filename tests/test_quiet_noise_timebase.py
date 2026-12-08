"""Offline regressions: explicit scope timebase is authoritative, never rounded."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from asc_test.automation.quiet_noise import CAPABILITIES, _requested_timebase, serve_quiet_noise, validate_settings
from test_quiet_noise import FakeBridge, FakeClient, FakeScope, vout_command
from test_quiet_noise_pga import gain_chip, group


def command_for(scale=.000123, *, sweep=False):
    command = vout_command(channel=1, sample_pd=1)
    command['settings'].update(blocks=3, windowSeconds=scale * 10,
        inputCondition='periodic-input', inputFrequencyHz=1000, inputAmplitudeVpp=1)
    command['scope']['timebaseSeconds'] = scale
    command['operatorConfirmation'] = {'inputConditionConfirmed': True, 'triggerLevelVolts': 2.7}
    if sweep:
        command['pgaSweep'] = {'gainCodes': list(range(16)), 'settleSeconds': 0}
    return command


class ExactTimebaseScope(FakeScope):
    wrong_initial = False
    wrong_verification = False

    def configure(self, command, **options):
        result = super().configure(command, **options)
        self.scale = command['timebaseSeconds']
        self.dt = self.scale * 10 / 10000
        if (self.wrong_initial and not options.get('verify_only')) or (self.wrong_verification and options.get('verify_only')):
            result['settings']['timebaseSeconds'] = self.scale * 2
        return result

    def capture_stopped(self, emit, **options):
        def forward(event):
            if event.get('state') == 'capture-start':
                event['capture']['timebaseSeconds'] = self.scale
            emit(event)
        result = super().capture_stopped(forward, **options)
        result['timebaseSeconds'] = self.scale
        return result


class ExplicitTimebaseTests(unittest.TestCase):
    def setUp(self):
        ExactTimebaseScope.instances = []
        ExactTimebaseScope.mode = 'NORM'
        ExactTimebaseScope.missing_image = ExactTimebaseScope.mismatch = ExactTimebaseScope.fail_second = False
        ExactTimebaseScope.wrong_initial = ExactTimebaseScope.wrong_verification = False

    def serve(self, root, command, tail):
        client, bridge = FakeClient([command, *tail]), FakeBridge(root)
        with (patch('asc_test.automation.quiet_noise.time.sleep'),
              patch('asc_test.automation.quiet_noise.capture_save_policy', return_value={'requireScreenshot': False}),
              patch('asc_test.automation.quiet_noise.preflight_storage') as preflight,
              patch('asc_test.automation.quiet_noise.request_archive') as single_archive,
              patch('asc_test.automation.quiet_noise_pga.request_archive') as parent_archive):
            serve_quiet_noise(client, bridge, ExactTimebaseScope, 'offline-explicit-timebase')
        self.assertTrue(client.closed)
        self.assertFalse(any(lock.locked() for lock in (bridge.scope_control_lock, bridge.generator_control_lock, bridge.supply_control_lock)))
        roots = list(Path(root).glob('*/run.json'))
        path = roots[0].parent if roots else None
        return client, path, preflight, single_archive, parent_archive

    def test_legacy_missing_field_retains_window_rounding_and_capability_is_explicit(self):
        self.assertTrue(CAPABILITIES['quietNoiseExplicitTimebaseSupported'])
        settings = validate_settings(command_for()['settings'])
        value, source = _requested_timebase({}, settings)
        self.assertEqual(source, 'legacy-window-derived')
        self.assertNotEqual(value, .000123)
        exact, source = _requested_timebase({'timebaseSeconds': .000123}, settings)
        self.assertEqual(exact, .000123)
        self.assertEqual(source, 'operator-scope-settings')

    def test_single_capture_preserves_200us_and_nonstandard_123us_exactly(self):
        for scale in (.0002, .000123):
            with self.subTest(scale=scale), tempfile.TemporaryDirectory() as root:
                command = command_for(scale)
                tail = [{'type': 'capture', 'index': index, 'chip': command['chip']} for index in range(1, 4)] + [{'type': 'finish'}]
                client, path, _, archive, parent_archive = self.serve(root, command, tail)
                self.assertEqual(client.responses[-1]['state'], 'complete', client.responses[-1])
                manifest = json.loads((path / 'run.json').read_text(encoding='utf-8'))
                self.assertEqual(manifest['scopeSetup']['timebaseSeconds'], scale)
                self.assertEqual(manifest['scopeMeasurementPolicy']['requestedTimebaseSource'], 'operator-scope-settings')
                self.assertEqual(len(manifest['captures']), 3)
                for file in path.glob('第*块*/capture.json'):
                    saved = json.loads(file.read_text(encoding='utf-8'))
                    self.assertEqual(saved['scope']['timebaseSeconds'], scale)
                    self.assertEqual(saved['scopeSettingsReadback']['timebaseSeconds'], scale)
                archive.assert_called_once_with(path)
                parent_archive.assert_not_called()

    def test_all_16_gains_and_3_records_keep_one_explicit_timebase(self):
        command = command_for(sweep=True)
        tail = [item for code in range(16) for item in group(command, code)]
        tail.append({'type': 'finish', 'restoration': {'status': 'restored', 'chip': command['chip']}})
        with tempfile.TemporaryDirectory() as root:
            client, path, _, single_archive, parent_archive = self.serve(root, command, tail)
            self.assertEqual(client.responses[-1]['state'], 'complete', client.responses[-1])
            manifest = json.loads((path / 'run.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['pgaSweep']['completedGains'], 16)
            self.assertEqual(manifest['scopeSetup']['timebaseSeconds'], .000123)
            self.assertEqual(manifest['scopeMeasurementPolicy']['requestedTimebaseSource'], 'operator-scope-settings')
            children = list(path.glob('第*档*/run.json'))
            records = list(path.glob('第*档*/第*块*/capture.json'))
            self.assertEqual(len(children), 16)
            self.assertEqual(len(records), 48)
            for file in children:
                child = json.loads(file.read_text(encoding='utf-8'))
                self.assertEqual(child['scopeMeasurementPolicy']['requestedTimebaseSource'], 'operator-scope-settings')
                self.assertEqual(child['scopeSetup']['timebaseSeconds'], .000123)
            for file in records:
                self.assertEqual(json.loads(file.read_text(encoding='utf-8'))['scope']['timebaseSeconds'], .000123)
            calls = ExactTimebaseScope.instances[-1].calls
            self.assertTrue(all(entry[1]['timebaseSeconds'] == .000123 for entry in calls if entry[0] == 'configure'))
            single_archive.assert_not_called()
            parent_archive.assert_called_once_with(path)

    def test_invalid_explicit_timebase_rejected_before_storage_or_scope(self):
        invalid = [None, True, False, '0.001', 0, -1, float('nan'), float('inf'), 1e-7, .100001]
        commands = []
        for value in invalid:
            command = command_for(); command['scope']['timebaseSeconds'] = value; commands.append(command)
        command = command_for(); command['settings']['windowSeconds'] = .002; commands.append(command)
        quiet = vout_command(sample_pd=1); quiet['scope']['timebaseSeconds'] = .002; commands.append(quiet)
        for command in commands:
            with self.subTest(value=command['scope']['timebaseSeconds']), tempfile.TemporaryDirectory() as root:
                client, path, preflight, single_archive, parent_archive = self.serve(root, command, [])
                self.assertEqual(client.responses[-1]['state'], 'error')
                self.assertIsNone(path)
                self.assertEqual(list(Path(root).iterdir()), [])
                self.assertFalse(ExactTimebaseScope.instances)
                preflight.assert_not_called(); single_archive.assert_not_called(); parent_archive.assert_not_called()

    def test_silent_instrument_rounding_and_between_capture_changes_are_not_accepted(self):
        for sweep in (False, True):
            with self.subTest(sweep=sweep), tempfile.TemporaryDirectory() as root:
                ExactTimebaseScope.wrong_initial = True
                command = command_for(sweep=sweep)
                client, path, _, archive, parent_archive = self.serve(root, command, [])
                self.assertEqual(client.responses[-1]['state'], 'error')
                self.assertIn('timebase readback differs', client.responses[-1]['message'])
                self.assertFalse(any(call[0] == 'capture_stopped' for call in ExactTimebaseScope.instances[-1].calls))
                archive.assert_not_called(); parent_archive.assert_not_called()
        ExactTimebaseScope.wrong_initial = False
        ExactTimebaseScope.wrong_verification = True
        with tempfile.TemporaryDirectory() as root:
            command = command_for()
            client, path, _, archive, parent_archive = self.serve(root, command, [{'type': 'capture', 'index': 1, 'chip': command['chip']}])
            self.assertEqual(client.responses[-1]['state'], 'error')
            self.assertIn('timebase readback differs', client.responses[-1]['message'])
            self.assertFalse(list(path.rglob('CH*.csv')))
            archive.assert_not_called(); parent_archive.assert_not_called()


if __name__ == '__main__':
    unittest.main()
