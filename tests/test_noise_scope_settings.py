"""Offline regressions for the noise panel's explicit scope read/apply."""

import io
import unittest
from unittest.mock import patch

from scope_bridge import RigolScope


IDENTITY = b'RIGOL TECHNOLOGIES,MHO5054,SIM,1.0\n'


class ScopeConnection:
    def __init__(self, responses):
        self.responses = io.BytesIO(responses)
        self.commands = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def settimeout(self, _timeout):
        pass

    def sendall(self, value):
        self.commands.append(value.decode('ascii').strip())

    def makefile(self, _mode):
        return self.responses

    def shutdown(self, _how):
        pass


class NoiseScopeSettingsTests(unittest.TestCase):
    def test_default_read_keeps_legacy_shape_and_only_queries(self):
        connection = ScopeConnection(b'.001\n' + b'.1\n-2.7\n' * 4)
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            result = RigolScope('127.0.0.1', 5025).configure({'type': 'read'})
        self.assertEqual(len(connection.commands), 9)
        self.assertTrue(all(command.endswith('?') for command in connection.commands))
        self.assertFalse(any('PROBe' in command for command in connection.commands))
        self.assertEqual([item['channel'] for item in result['settings']['channels']], [1, 2, 3, 4])
        self.assertTrue(all('probeRatio' not in item for item in result['settings']['channels']))

    def test_noise_read_queries_probe_ratio_for_all_four_channels(self):
        connection = ScopeConnection(b'.002\n' + b'.05\n-2.45\n10\n' * 4)
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            result = RigolScope('127.0.0.1', 5025).configure({'type': 'read', 'includeProbeRatios': True})
        self.assertTrue(all(command.endswith('?') for command in connection.commands))
        self.assertEqual(len(connection.commands), 13)
        self.assertEqual(result['settings']['timebaseSeconds'], .002)
        self.assertEqual([item['probeRatio'] for item in result['settings']['channels']], [10] * 4)
        for channel in range(1, 5):
            self.assertIn(f':CHANnel{channel}:PROBe?', connection.commands)

    def test_apply_probe_first_and_verify_on_fresh_connection_without_replay(self):
        for channel in range(1, 5):
            with self.subTest(channel=channel):
                writer = ScopeConnection(IDENTITY)
                reader = ScopeConnection(IDENTITY + b'.002\n.05\n-2.45\n1\n')
                command = {'type': 'apply', 'channel': channel, 'probeRatio': 1,
                           'scaleVolts': .05, 'offsetVolts': -2.45}
                with (patch('scope_bridge.socket.create_connection', side_effect=[writer, reader]) as connect,
                      patch('scope_bridge.time.sleep')):
                    result = RigolScope('127.0.0.1', 5025).configure(command)
                self.assertEqual(connect.call_count, 2)
                self.assertEqual(writer.commands, ['*IDN?', f':CHANnel{channel}:PROBe 1',
                                                   f':CHANnel{channel}:SCALe 0.05',
                                                   f':CHANnel{channel}:OFFSet -2.45'])
                self.assertTrue(all(value.endswith('?') for value in reader.commands))
                self.assertEqual(result['settings']['channels'], [
                    {'channel': channel, 'probeRatio': 1, 'scaleVolts': .05, 'offsetVolts': -2.45}])
                self.assertEqual(result['mismatches'], [])

    def test_rounded_or_refused_settings_return_actual_values_and_warning(self):
        writer = ScopeConnection(IDENTITY)
        reader = ScopeConnection(IDENTITY + b'.002\n.05\n-2.46\n10\n')
        with (patch('scope_bridge.socket.create_connection', side_effect=[writer, reader]),
              patch('scope_bridge.time.sleep')):
            result = RigolScope('127.0.0.1', 5025).configure(
                {'type': 'apply', 'channel': 3, 'probeRatio': 1, 'scaleVolts': .07, 'offsetVolts': -2.45})
        self.assertEqual(result['settings']['channels'], [
            {'channel': 3, 'probeRatio': 10, 'scaleVolts': .05, 'offsetVolts': -2.46}])
        self.assertEqual(len(result['mismatches']), 3)
        self.assertTrue(any('probeRatio' in warning for warning in result['mismatches']))
        self.assertEqual(writer.commands.count(':CHANnel3:PROBe 1'), 1)

    def test_optional_ratio_and_read_flag_validated_before_network_io(self):
        with patch('scope_bridge.socket.create_connection') as connect:
            for ratio in (None, True, False, '1', '10', 1.0, 2, 0, -1, float('nan')):
                with self.subTest(ratio=ratio), self.assertRaises(ValueError):
                    RigolScope('127.0.0.1', 5025).configure(
                        {'type': 'apply', 'channel': 3, 'probeRatio': ratio, 'scaleVolts': .05, 'offsetVolts': 0})
            for flag in (None, 0, 1, 'true', [], {}):
                with self.subTest(flag=flag), self.assertRaises(ValueError):
                    RigolScope('127.0.0.1', 5025).configure({'type': 'read', 'includeProbeRatios': flag})
            connect.assert_not_called()

    def test_invalid_probe_readback_never_produces_success(self):
        for ratio in (b'0\n', b'nan\n', b'inf\n', b'invalid\n', b''):
            with self.subTest(ratio=ratio):
                connection = ScopeConnection(b'.002\n.05\n-2.45\n' + ratio)
                with patch('scope_bridge.socket.create_connection', return_value=connection):
                    with self.assertRaises((ValueError, ConnectionError)):
                        RigolScope('127.0.0.1', 5025).configure(
                            {'type': 'read', 'includeProbeRatios': True})

    def test_probe_apply_read_connection_retry_does_not_replay_writes(self):
        writer = ScopeConnection(IDENTITY)
        reader = ScopeConnection(IDENTITY + b'.002\n.05\n-2.45\n10\n')
        with (patch('scope_bridge.socket.create_connection', side_effect=[writer, TimeoutError('busy'), reader]) as connect,
              patch('scope_bridge.time.sleep')):
            result = RigolScope('127.0.0.1', 5025).configure(
                {'type': 'apply', 'channel': 3, 'probeRatio': 10, 'scaleVolts': .05, 'offsetVolts': -2.45})
        self.assertEqual(connect.call_count, 3)
        self.assertEqual(writer.commands.count(':CHANnel3:PROBe 10'), 1)
        self.assertEqual(result['mismatches'], [])

    def test_selected_read_queries_only_requested_channel_and_actual_ratio(self):
        connection = ScopeConnection(b'.002\n.05\n-2.45\n1\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            result = RigolScope('127.0.0.1', 5025).configure(
                {'type': 'read', 'channel': 3, 'includeProbeRatios': True})
        self.assertEqual(connection.commands, [':TIMebase:MAIN:SCALe?', ':CHANnel3:SCALe?',
                                               ':CHANnel3:OFFSet?', ':CHANnel3:PROBe?'])
        self.assertEqual(result['settings']['channels'], [
            {'channel': 3, 'probeRatio': 1, 'scaleVolts': .05, 'offsetVolts': -2.45}])

    def test_wrong_identity_blocks_probe_scale_and_offset_writes(self):
        connection = ScopeConnection(b'RIGOL TECHNOLOGIES,DS1054Z,SIM,1.0\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            with self.assertRaisesRegex(ValueError, 'Expected RIGOL MHO5054'):
                RigolScope('127.0.0.1', 5025).configure(
                    {'type': 'apply', 'channel': 3, 'probeRatio': 1, 'scaleVolts': .05, 'offsetVolts': -2.45})
        self.assertEqual(connection.commands, ['*IDN?'])


if __name__ == '__main__':
    unittest.main()
