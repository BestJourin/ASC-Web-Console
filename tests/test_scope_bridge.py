import io
import json
import socket
import struct
import threading
import tempfile
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from scope_bridge import BridgeState, RigolScope, RigolGenerator, ScopeBridgeHandler, SiglentSupply, ScopeCaptureStore, CAPTURE_CHUNK_POINTS, DEFAULT_RUNS_DIRECTORY, UpstreamWebSocket


class ScpiConnection:
    def __init__(self, responses):
        self.responses = io.BytesIO(responses)
        self.commands = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def settimeout(self, _timeout):
        pass

    def setsockopt(self, *_args):
        pass

    def makefile(self, _mode):
        return self.responses

    def sendall(self, value):
        self.commands.append(value.decode('ascii').strip())

    def close(self):
        self.responses.close()


class GeneratorConnection(ScpiConnection):
    def recv(self, length):
        return self.responses.read(length)

    def close(self):
        pass


class GeneratorSettingsTests(unittest.TestCase):
    def apply(self, responses, waveform='triangle', channel=1):
        connection = GeneratorConnection(responses)
        self.last_connection = connection
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            generator = RigolGenerator('127.0.0.1')
            result = generator.apply(channel, waveform, 1, 1000, 'INF', True)
        return result, connection.commands

    def replies(self, shape='RAMP', symmetry='50'):
        return (f'1\nRIGOL TECHNOLOGIES,DG4102,SIM,1.0\n{shape}\n1\n1000\nOFF\nINF\n'
                + (f'{symmetry}\n' if shape == 'RAMP' else '') + '1\nON\n').encode()

    def test_triangle_selects_shape_and_checks_symmetry_before_enabling_either_channel(self):
        for channel in (1, 2):
            with self.subTest(channel=channel):
                result, commands = self.apply(self.replies(), channel=channel)
                self.assertIn(f':SOURce{channel}:FUNCtion:SHAPe RAMP', commands)
                self.assertNotIn(f':SOURce{channel}:FUNCtion:RAMP', commands)
                self.assertIn(f':SOURce{channel}:FUNCtion:RAMP:SYMMetry 50', commands)
                self.assertLess(commands.index(f':SOURce{channel}:FUNCtion:SHApe?'), commands.index(f':OUTPut{channel}:STATe ON'))
                self.assertLess(commands.index(f':SOURce{channel}:FUNCtion:RAMP:SYMMetry?'), commands.index(f':OUTPut{channel}:STATe ON'))
                self.assertFalse(any(f':SOURce{3-channel}:' in command or f':OUTPut{3-channel}:' in command for command in commands))
                self.assertEqual(result['waveform'], 'RAMP')
                self.assertEqual(result['symmetryPercent'], 50)
                self.assertEqual(result['output'], 'ON')

    def test_all_other_waveforms_use_shape_parameter_and_keep_readback_checks(self):
        for waveform, argument, reply in [('sine', 'SINusoid', 'SIN'), ('square', 'SQUare', 'SQU'), ('pulse', 'PULSe', 'PULS')]:
            with self.subTest(waveform=waveform):
                result, commands = self.apply(self.replies(shape=reply), waveform=waveform)
                self.assertIn(f':SOURce1:FUNCtion:SHAPe {argument}', commands)
                self.assertEqual(result['waveform'], reply)
                self.assertEqual(result['output'], 'ON')

    def test_still_sine_is_an_error_and_never_sends_output_on(self):
        with self.assertRaisesRegex(RuntimeError, 'requested RAMP, received SIN'):
            self.apply(self.replies(shape='SIN'))
        self.assertNotIn(':OUTPut1:STATe ON', self.last_connection.commands)

    def test_wrong_or_invalid_symmetry_never_enables_output(self):
        for symmetry in ('20', 'nan', 'invalid'):
            with self.subTest(symmetry=symmetry), self.assertRaises((ValueError, RuntimeError)):
                self.apply(self.replies(symmetry=symmetry))
            self.assertNotIn(':OUTPut1:STATe ON', self.last_connection.commands)

    def test_invalid_amplitude_readback_never_enables_output(self):
        replies = self.replies().replace(b'RAMP\n1\n1000', b'RAMP\n2\n1000')
        with self.assertRaisesRegex(RuntimeError, 'Amplitude readback mismatch'):
            self.apply(replies)
        self.assertNotIn(':OUTPut1:STATe ON', self.last_connection.commands)

    def test_offline_grammar_reproduces_old_command_and_accepts_shape_command(self):
        from instrument_simulator import GeneratorSimulator
        simulator = GeneratorSimulator()
        simulator.execute(':SOURce1:FUNCtion:RAMP')
        self.assertEqual(simulator.execute(':SOURce1:FUNCtion:SHApe?'), 'SIN')
        simulator.execute(':SOURce1:FUNCtion:SHAPe RAMP')
        self.assertEqual(simulator.execute(':SOURce1:FUNCtion:SHApe?'), 'RAMP')


class ScopeSettingsTests(unittest.TestCase):
    def invoke(self, command, responses):
        connection = ScpiConnection(responses)
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            result = RigolScope('127.0.0.1', 5025).configure(command)
        return result, connection.commands

    def test_read_all_is_query_only_and_includes_four_channels(self):
        result, commands = self.invoke({'type': 'read'}, b'1e-6\n' + b'0.1\n-0.02\n' * 4)
        self.assertEqual([item['channel'] for item in result['settings']['channels']], [1, 2, 3, 4])
        self.assertEqual(result['settings']['timebaseSeconds'], 1e-6)
        self.assertTrue(all(command.endswith('?') for command in commands))
        self.assertEqual(len(commands), 9)

    def test_apply_changes_only_selected_channel_and_keeps_signed_offset(self):
        for channel in range(1, 5):
            with self.subTest(channel=channel):
                result, commands = self.invoke(
                    {'type': 'apply', 'channel': channel, 'scaleVolts': 0.02, 'offsetVolts': -0.035},
                    b'1\n1e-6\n0.02\n-0.035\n',
                )
                self.assertEqual(commands[:2], [f':CHANnel{channel}:SCALe 0.02', f':CHANnel{channel}:OFFSet -0.035'])
                self.assertFalse(any(':TIMebase' in text and not text.endswith('?') for text in commands))
                self.assertEqual(result['settings']['channels'][0]['channel'], channel)
                self.assertEqual(result['mismatches'], [])

    def test_timebase_is_one_shared_setting_without_channel_writes(self):
        result, commands = self.invoke({'type': 'timebase', 'timebaseSeconds': 2e-6}, b'1\n2e-6\n')
        self.assertEqual(commands, [':TIMebase:MAIN:SCALe 2e-06', '*OPC?', ':TIMebase:MAIN:SCALe?'])
        self.assertEqual(result['settings'], {'timebaseSeconds': 2e-6, 'channels': []})

    def test_ch1_probe_writes_only_ch1_then_verifies_on_new_connection(self):
        identity = b'RIGOL TECHNOLOGIES,MHO5054,SIM,1.0\n'
        for requested, actual in ((1, 1), (10, 10), (10, 1)):
            with self.subTest(requested=requested, actual=actual):
                writer = ScpiConnection(identity)
                reader = ScpiConnection(identity + f'{actual}\n'.encode())
                with (patch('scope_bridge.socket.create_connection', side_effect=[writer, reader]),
                      patch.object(writer, 'shutdown', create=True), patch('scope_bridge.time.sleep')):
                    result = RigolScope('127.0.0.1', 5025).configure({'type': 'ch1-probe', 'probeRatio': requested})
                self.assertEqual(writer.commands, ['*IDN?', f':CHANnel1:PROBe {requested}'])
                self.assertEqual(reader.commands, ['*IDN?', ':CHANnel1:PROBe?'])
                self.assertEqual(result['settings'], {'channel': 1, 'probeRatio': actual})
                self.assertEqual(bool(result['mismatches']), requested != actual)

    def test_scope_write_readback_retries_without_replaying_the_write(self):
        identity = b'RIGOL TECHNOLOGIES,MHO5054,SIM,1.0\n'
        command = {'type': 'ch1-probe', 'probeRatio': 10}
        for eventually_connected in (True, False):
            with self.subTest(eventually_connected=eventually_connected):
                writer = ScpiConnection(identity)
                reader = ScpiConnection(identity + b'10\n')
                final_connection = reader if eventually_connected else TimeoutError('unavailable')
                connections = [writer, *[TimeoutError('unavailable') for _ in range(5)], final_connection]
                with (patch('scope_bridge.socket.create_connection', side_effect=connections) as connect,
                      patch.object(writer, 'shutdown', create=True), patch('scope_bridge.time.sleep')):
                    scope = RigolScope('127.0.0.1', 5025)
                    if eventually_connected:
                        self.assertEqual(scope.configure(command)['mismatches'], [])
                        self.assertEqual(reader.commands, ['*IDN?', ':CHANnel1:PROBe?'])
                    else:
                        with self.assertRaisesRegex(TimeoutError, 'unavailable'):
                            scope.configure(command)
                self.assertEqual(writer.commands, ['*IDN?', ':CHANnel1:PROBe 10'])
                self.assertEqual(connect.call_count, 7)

    def test_ch3_probe_action_targets_only_ch3_and_checks_readback(self):
        identity = b'RIGOL TECHNOLOGIES,MHO5054,SIM,1.0\n'
        for actual in (1, 10):
            with self.subTest(actual=actual):
                writer = ScpiConnection(identity)
                reader = ScpiConnection(identity + f'{actual}\n'.encode())
                with (patch('scope_bridge.socket.create_connection', side_effect=[writer, reader]),
                      patch.object(writer, 'shutdown', create=True), patch('scope_bridge.time.sleep')):
                    result = RigolScope('127.0.0.1', 5025).configure(
                        {'type': 'channel-probe', 'channel': 3, 'probeRatio': 10})
                self.assertEqual(writer.commands, ['*IDN?', ':CHANnel3:PROBe 10'])
                self.assertEqual(reader.commands, ['*IDN?', ':CHANnel3:PROBe?'])
                self.assertEqual(result['settings'], {'channel': 3, 'probeRatio': actual})
                self.assertEqual(bool(result['mismatches']), actual != 10)

    def test_t06_fine_timebase_is_written_once_and_verified_on_fresh_connection(self):
        identity = b'RIGOL TECHNOLOGIES,MHO5054,SIM,1.0\n'
        for vernier_reply, matches in ((b'1\n', True), (b'0\n', False)):
            with self.subTest(vernier_reply=vernier_reply):
                writer = ScpiConnection(identity)
                reader = ScpiConnection(identity + b'8e-5\n' + vernier_reply)
                with (patch('scope_bridge.socket.create_connection', side_effect=[writer, reader]),
                      patch.object(writer, 'shutdown', create=True), patch('scope_bridge.time.sleep')):
                    result = RigolScope('127.0.0.1', 5025).configure(
                        {'type': 'timebase', 'timebaseSeconds': 80e-6, 'vernierTimebase': True}, t06=True)
                self.assertEqual(writer.commands, ['*IDN?', ':TIMebase:VERNier ON', ':TIMebase:MAIN:SCALe 8e-05'])
                self.assertEqual(reader.commands, ['*IDN?', ':TIMebase:MAIN:SCALe?', ':TIMebase:VERNier?'])
                self.assertEqual(not result['mismatches'], matches)

    def t06_probe_command(self, ratios=(10, 10, 1, 1)):
        return {'type': 't06-setup', 'timebaseSeconds': 80e-6,
                'channels': [{'channel': number, 'scaleVolts': .5 if number < 3 else 1,
                              'offsetVolts': -2.7 if number < 3 else -2.6,
                              **({'probeRatio': ratios[number - 1]} if ratios is not None else {})}
                             for number in range(1, 5)],
                'trigger': {'sourceChannel': 1, 'slope': 'rising', 'levelVolts': 2.7}}

    def t06_probe_replies(self, ratios=(10, 10, 1, 1)):
        replies = ['RIGOL TECHNOLOGIES,MHO5054,SIM,1.0', '8e-5', '1', '1', '1', '1']
        for number, ratio in enumerate(ratios, 1):
            replies += [str(.5 if number < 3 else 1), str(-2.7 if number < 3 else -2.6), str(ratio)]
        replies += ['CHAN1', 'POS', 'EDGE', 'DC', '2.7']
        return ('\n'.join(replies) + '\n').encode('ascii')

    def test_t06_setup_supports_independent_probe_ratios_and_records_actual_values(self):
        identity = b'RIGOL TECHNOLOGIES,MHO5054,SIM,1.0\n'
        writer = ScpiConnection(identity)
        reader = ScpiConnection(self.t06_probe_replies())
        command = self.t06_probe_command()
        with patch('scope_bridge.socket.create_connection', side_effect=[writer, reader]), \
                patch.object(writer, 'shutdown', create=True), patch('scope_bridge.time.sleep'):
            result = RigolScope('127.0.0.1', 5025).configure(command, t06=True)
        self.assertEqual(result['mismatches'], [])
        self.assertEqual([channel['probeRatio'] for channel in result['settings']['channels']], [10, 10, 1, 1])
        for number, ratio in enumerate((10, 10, 1, 1), 1):
            probe = f':CHANnel{number}:PROBe {ratio}'
            scale = f':CHANnel{number}:SCALe {0.5 if number < 3 else 1:g}'
            self.assertEqual(writer.commands.count(probe), 1)
            self.assertLess(writer.commands.index(probe), writer.commands.index(scale))
        self.assertTrue(all(text.endswith('?') for text in reader.commands))
        self.assertEqual(command['channels'][2]['probeRatio'], 1)

    def test_t06_setup_omitted_probe_ratios_keep_legacy_times_ten_default(self):
        identity = b'RIGOL TECHNOLOGIES,MHO5054,SIM,1.0\n'
        writer = ScpiConnection(identity)
        reader = ScpiConnection(self.t06_probe_replies((10, 10, 10, 10)))
        command = self.t06_probe_command(None)
        with patch('scope_bridge.socket.create_connection', side_effect=[writer, reader]), \
                patch.object(writer, 'shutdown', create=True), patch('scope_bridge.time.sleep'):
            result = RigolScope('127.0.0.1', 5025).configure(command, t06=True)
        self.assertEqual(result['mismatches'], [])
        for number in range(1, 5):
            self.assertIn(f':CHANnel{number}:PROBe 10', writer.commands)
        self.assertNotIn('probeRatio', command['channels'][0])

    def test_vout_setup_disables_unused_channel_and_verifies_exact_enabled_set(self):
        identity = b'RIGOL TECHNOLOGIES,MHO5054,SIM,1.0\n'
        for actual_fourth in ('0', '1'):
            with self.subTest(actual_fourth=actual_fourth):
                command = self.t06_probe_command()
                command['channels'] = command['channels'][:3]
                command['enabledChannels'] = [1, 2, 3]
                replies = ['RIGOL TECHNOLOGIES,MHO5054,SIM,1.0', '8e-5', '1', '1', '1', actual_fourth]
                for number in (1, 2, 3):
                    replies += [str(.5 if number < 3 else 1), str(-2.7 if number < 3 else -2.6), str(10 if number < 3 else 1)]
                replies += ['CHAN1', 'POS', 'EDGE', 'DC', '2.7']
                writer = ScpiConnection(identity)
                reader = ScpiConnection(('\n'.join(replies) + '\n').encode())
                with (patch('scope_bridge.socket.create_connection', side_effect=[writer, reader]),
                      patch.object(writer, 'shutdown', create=True), patch('scope_bridge.time.sleep')):
                    result = RigolScope('127.0.0.1', 5025).configure(command, t06=True)
                self.assertIn(':CHANnel4:DISPlay OFF', writer.commands)
                self.assertNotIn(':CHANnel4:DISPlay ON', writer.commands)
                self.assertEqual([entry['channel'] for entry in result['settings']['channels']], [1, 2, 3])
                self.assertNotIn(':CHANnel4:PROBe?', reader.commands)
                self.assertEqual(bool(result['mismatches']), actual_fourth == '1')

    def test_explicit_enabled_channels_reject_mismatched_or_ambiguous_set_before_io(self):
        for enabled in ([1, 2, 3], [1, 1, 2, 3], [3, 2, 1, 4], [True, 2, 3, 4], []):
            with self.subTest(enabled=enabled), patch('scope_bridge.socket.create_connection') as connect:
                command = self.t06_probe_command()
                command['enabledChannels'] = enabled
                with self.assertRaisesRegex(ValueError, 'Enabled scope channels'):
                    RigolScope('127.0.0.1', 5025).configure(command, t06=True)
                connect.assert_not_called()

    def test_t06_probe_settle_retries_readback_without_replaying_writes(self):
        identity = b'RIGOL TECHNOLOGIES,MHO5054,SIM,1.0\n'
        writer = ScpiConnection(identity)
        first = ScpiConnection(self.t06_probe_replies((10, 10, 10, 1)))
        second = ScpiConnection(self.t06_probe_replies((10, 10, 1, 1)))
        with patch('scope_bridge.socket.create_connection', side_effect=[writer, first, second]) as connect, \
                patch.object(writer, 'shutdown', create=True), patch('scope_bridge.time.sleep') as settle:
            result = RigolScope('127.0.0.1', 5025).configure(self.t06_probe_command(), t06=True)
        self.assertEqual(result['mismatches'], [])
        self.assertEqual(connect.call_count, 3)
        self.assertEqual(writer.commands.count(':CHANnel3:PROBe 1'), 1)
        self.assertEqual(settle.call_count, 2)
        self.assertTrue(all(command.endswith('?') for command in first.commands + second.commands))

    def test_t06_refused_probe_ratio_stops_after_configured_attempt_count(self):
        import scope_bridge
        identity = b'RIGOL TECHNOLOGIES,MHO5054,SIM,1.0\n'
        writer = ScpiConnection(identity)
        readers = [ScpiConnection(self.t06_probe_replies((10, 10, 10, 1)))
                   for _ in range(scope_bridge.SCOPE_CONFIG_VERIFY_ATTEMPTS)]
        with patch('scope_bridge.socket.create_connection', side_effect=[writer, *readers]) as connect, \
                patch.object(writer, 'shutdown', create=True), patch('scope_bridge.time.sleep'):
            result = RigolScope('127.0.0.1', 5025).configure(self.t06_probe_command(), t06=True)
        self.assertEqual(connect.call_count, 1 + scope_bridge.SCOPE_CONFIG_VERIFY_ATTEMPTS)
        self.assertEqual(result['settings']['channels'][2]['probeRatio'], 10)
        self.assertIn('CH3 probe ratio requested ×1, read ×10 (oscilloscope input channel)', result['mismatches'])
        self.assertEqual(writer.commands.count(':CHANnel3:PROBe 1'), 1)

    def test_t06_invalid_probe_ratio_is_rejected_before_scope_connection(self):
        with patch('scope_bridge.socket.create_connection') as connect:
            for ratio in (None, 0, 2, 20, True, 1.0, '10'):
                command = self.t06_probe_command((10, 10, ratio, 10))
                with self.subTest(ratio=ratio), self.assertRaisesRegex(ValueError, 'CH3 probe ratio'):
                    RigolScope('127.0.0.1', 5025).configure(command, t06=True)
            connect.assert_not_called()

    def test_instrument_rounding_is_reported_with_actual_values(self):
        result, _ = self.invoke(
            {'type': 'apply', 'channel': 2, 'scaleVolts': 0.023, 'offsetVolts': 0},
            b'1\n1e-3\n0.02\n0\n',
        )
        self.assertEqual(result['settings']['channels'][0]['scaleVolts'], 0.02)
        self.assertEqual(len(result['mismatches']), 1)

    def test_invalid_input_is_rejected_before_connecting(self):
        commands = [
            {'type': 'apply', 'channel': channel, 'scaleVolts': 1, 'offsetVolts': 0}
            for channel in [0, 5, True, 1.5, '1', '1;*RST']
        ]
        commands += [
            {'type': 'apply', 'channel': 1, 'scaleVolts': scale, 'offsetVolts': 0}
            for scale in [None, 0, -1, float('nan'), float('inf'), True, '1;*RST']
        ]
        commands += [
            {'type': 'apply', 'channel': 1, 'scaleVolts': 1, 'offsetVolts': value}
            for value in [None, float('nan'), float('inf'), False, '0;*RST']
        ]
        commands += [{'type': 'ch1-probe', 'probeRatio': ratio} for ratio in (None, 0, 20, True, '10')]
        commands += [{'type': 'timebase', 'timebaseSeconds': 0}, {'type': 'reset'}]
        with patch('scope_bridge.socket.create_connection') as connect:
            for command in commands:
                with self.subTest(command=command):
                    with self.assertRaises(ValueError):
                        RigolScope('127.0.0.1', 5025).configure(command)
            connect.assert_not_called()

    def test_invalid_readback_never_becomes_success(self):
        for response in [b'nan\n', b'0\n', b'', b'not-a-number\n', b'inf\n']:
            with self.subTest(response=response):
                with self.assertRaises((ValueError, ConnectionError)):
                    self.invoke({'type': 'read'}, response)

    def test_failed_completion_stops_readback(self):
        with self.assertRaisesRegex(RuntimeError, 'operation complete'):
            self.invoke({'type': 'timebase', 'timebaseSeconds': 0.001}, b'0\n')

    def test_empty_line_before_valid_readback_is_tolerated(self):
        result, _ = self.invoke({'type': 'read', 'channel': 4}, b'\r\n1e-3\n0.1\n0\n')
        self.assertEqual(result['settings']['channels'][0]['channel'], 4)

    def test_scope_total_deadline_stops_further_commands(self):
        connection = ScpiConnection(b'0.001\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            with patch('scope_bridge.time.monotonic', side_effect=[0, 0, 0, 0, 13]):
                with self.assertRaisesRegex(TimeoutError, 'timed out'):
                    RigolScope('127.0.0.1', 5025).configure({'type': 'read'})
        self.assertEqual(connection.commands, [':TIMebase:MAIN:SCALe?'])


class ScopeAcquisitionTests(unittest.TestCase):
    identity = b'RIGOL TECHNOLOGIES,MHO5054,SIM,1.0\n'

    def invoke(self, action, replies, **options):
        self.connection = ScpiConnection(self.identity + replies)
        with patch('scope_bridge.socket.create_connection', return_value=self.connection):
            return RigolScope('127.0.0.1', 5025).acquisition({'type': action, **options})

    def test_read_status_does_not_change_acquisition(self):
        result = self.invoke('acquisition-read', b'WAIT\n5e7\n')
        self.assertEqual(result['acquisition']['triggerStatus'], 'WAIT')
        self.assertEqual(result['acquisition']['sampleRate'], 50_000_000)
        self.assertEqual(self.connection.commands, ['*IDN?', ':TRIGger:STATus?', ':ACQuire:SRATe?'])

    def test_run_stop_uses_actual_state_for_both_directions(self):
        for before in ('STOP', 'RUN', 'TD', 'WAIT', 'AUTO'):
            after = 'RUN' if before == 'STOP' else 'STOP'
            result = self.invoke('run-stop', f'{before}\n{after}\n5e7\n'.encode())
            sent = ':RUN' if before == 'STOP' else ':STOP'
            self.assertEqual(result['acquisition']['triggerStatus'], after)
            self.assertEqual(result['acquisition']['command'], sent)
            self.assertEqual(result['acquisition']['sampleRate'], 50_000_000)
            self.assertEqual(self.connection.commands, ['*IDN?', ':TRIGger:STATus?', sent, ':TRIGger:STATus?', ':ACQuire:SRATe?'])

    def test_single_accepts_waiting_or_fast_completed_trigger_without_opc_wait(self):
        for after in ('WAIT', 'STOP', 'RUN', 'TD', 'AUTO'):
            result = self.invoke('single', f'STOP\n{after}\nSING\n5e7\n'.encode())
            self.assertEqual(result['acquisition']['triggerStatus'], after)
            self.assertIn(':SINGle', self.connection.commands)
            self.assertNotIn('*OPC?', self.connection.commands)
            self.assertNotIn(':RUN', self.connection.commands)
            self.assertEqual(result['acquisition']['sampleRate'], 50_000_000)

    def test_point_count_is_set_and_verified_before_new_run_or_single(self):
        for action, before, after, sent in (('run-stop', 'STOP', 'RUN', ':RUN'),
                                          ('single', 'STOP', 'WAIT', ':SINGle'),
                                          ('single', 'RUN', 'STOP', ':SINGle')):
            for depth in (10000, 100000, 1000000):
                with self.subTest(action=action, before=before, depth=depth):
                    replies = f'{before}\n1\n{depth:.3E}\n{after}\n' + ('SING\n' if action == 'single' else '') + '5e7\n'
                    result = self.invoke(action, replies.encode(), memoryDepth=depth)
                    commands = self.connection.commands
                    self.assertEqual(result['acquisition']['memoryDepth'], depth)
                    self.assertLess(commands.index(f':ACQuire:MDEPth {depth}'), commands.index(':ACQuire:MDEPth?'))
                    self.assertLess(commands.index(':ACQuire:MDEPth?'), commands.index(sent))
                    self.assertNotIn('*OPC?', commands[commands.index(sent) + 1:])
                    self.assertEqual(result['acquisition']['sampleRate'], 50_000_000)
                    self.assertGreater(commands.index(':ACQuire:SRATe?'), commands.index(sent))

    def test_stopping_or_reading_does_not_resize_existing_record(self):
        for action, replies in (('run-stop', b'RUN\nSTOP\n5e7\n'), ('stop', b'WAIT\nSTOP\n5e7\n'),
                                ('acquisition-read', b'STOP\n5e7\n')):
            result = self.invoke(action, replies, memoryDepth=10000)
            self.assertIsNone(result['acquisition']['memoryDepth'])
            self.assertFalse(any('MDEPth' in value for value in self.connection.commands))
            self.assertEqual(result['acquisition']['sampleRate'], 50_000_000)

    def test_invalid_sample_rate_is_not_reported_as_valid_acquisition_metadata(self):
        for rate in ('0', '-1', 'nan', 'inf', 'invalid'):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                self.invoke('acquisition-read', f'STOP\n{rate}\n'.encode())
            self.assertTrue(all(command.endswith('?') for command in self.connection.commands))

    def test_invalid_depth_is_rejected_without_opening_connection(self):
        for depth in (0, 1000, 10000.0, True, '10000', 500000000):
            with self.subTest(depth=depth), patch('scope_bridge.socket.create_connection') as connect:
                with self.assertRaisesRegex(ValueError, 'memory depth'):
                    RigolScope('127.0.0.1', 5025).acquisition({'type': 'single', 'memoryDepth': depth})
                connect.assert_not_called()

    def test_rejected_or_bad_depth_never_starts_new_acquisition(self):
        for action in ('run-stop', 'single'):
            for reply in (b'0\n', b'1\n1000000\n', b'1\nnan\n', b'1\ninvalid\n'):
                with self.subTest(action=action, reply=reply), self.assertRaises((ValueError, RuntimeError)):
                    self.invoke(action, b'STOP\n' + reply, memoryDepth=10000)
                self.assertNotIn(':RUN', self.connection.commands)
                self.assertNotIn(':SINGle', self.connection.commands)

    def test_wrong_identity_is_rejected_before_write(self):
        connection = ScpiConnection(b'RIGOL,DG4102,SIM,1.0\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            with self.assertRaisesRegex(ValueError, 'Expected RIGOL MHO5054'):
                RigolScope('127.0.0.1', 5025).acquisition({'type': 'run-stop'})
        self.assertEqual(connection.commands, ['*IDN?'])

    def test_failed_or_invalid_readback_is_not_reported_as_success(self):
        for replies in (b'invalid\n', b'RUN\ninvalid\n', b'RUN\n'):
            with self.subTest(replies=replies), self.assertRaises(ValueError):
                self.invoke('run-stop', replies)
        with self.assertRaisesRegex(RuntimeError, 'Single trigger mode'):
            self.invoke('single', b'STOP\nWAIT\nAUTO\n')
        with patch('scope_bridge.time.sleep'):
            for before in ('RUN', 'STOP'):
                with self.assertRaisesRegex(RuntimeError, 'did not confirm'):
                    self.invoke('run-stop', (f'{before}\n' * 21).encode())


class GeneratorSnapshotTests(unittest.TestCase):
    def test_snapshot_reads_both_channels_in_actual_units_without_any_writes(self):
        replies = (b'RIGOL TECHNOLOGIES,DG4102,SIM,1.0\n'
                   b'RAMP\nVPP\n1.25\n1000\n-0.1\nON\nINF\n50\n'
                   b'SQU\nVRMS\n0.2\n2000\n0.3\nOFF\n50\n25\n')
        connection = GeneratorConnection(replies)
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            generator = RigolGenerator('127.0.0.1')
            snapshot = generator.snapshot()
        first, second = snapshot['channels']
        self.assertEqual(first['amplitudeVpp'], 1.25)
        self.assertEqual(first['offsetVolts'], -0.1)
        self.assertEqual(first['symmetryPercent'], 50)
        self.assertEqual(second['amplitudeUnit'], 'VRMS')
        self.assertNotIn('amplitudeVpp', second)
        self.assertEqual(second['dutyCyclePercent'], 25)
        self.assertTrue(all(text.endswith('?') for text in connection.commands))

    def test_invalid_snapshot_never_returns_fabricated_settings(self):
        for replies in (b'SIGLENT,SPD3303X,SIM,1\n', b'RIGOL,DG4102,SIM,1\nSIN\ninvalid\n',
                        b'RIGOL,DG4102,SIM,1\nSIN\nVPP\nnan\n'):
            connection = GeneratorConnection(replies)
            with patch('scope_bridge.socket.create_connection', return_value=connection):
                with self.assertRaises(ValueError):
                    RigolGenerator('127.0.0.1').snapshot()


class VideoConnectionTests(unittest.TestCase):
    def upstream(self, frames=b''):
        connection = ScpiConnection(b'HTTP/1.1 101 Switching Protocols\r\n\r\n' + frames)
        connection.settimeout = unittest.mock.Mock()
        connection.setsockopt = unittest.mock.Mock()
        connection.shutdown = unittest.mock.Mock()
        connection.close = unittest.mock.Mock()
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            upstream = UpstreamWebSocket('127.0.0.1', 9001)
        connection.sendall = unittest.mock.Mock()
        return upstream, connection

    def test_idle_video_has_no_eight_second_read_timeout(self):
        upstream, connection = self.upstream()
        self.addCleanup(upstream.close)
        self.assertEqual(connection.settimeout.call_args_list[-1].args, (None,))
        connection.setsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)

    def test_masked_pong_goes_back_to_upstream_with_identical_payload(self):
        upstream, connection = self.upstream(b'\x89\x04ping')
        self.addCleanup(upstream.close)
        self.assertEqual(upstream.read_frame(), (9, b'ping'))
        with patch('scope_bridge.os.urandom', return_value=b'ABCD'):
            upstream.send_frame(10, b'ping')
        encoded = connection.sendall.call_args.args[0]
        self.assertEqual(encoded[:2], b'\x8a\x84')
        self.assertEqual(bytes(value ^ b'ABCD'[i % 4] for i, value in enumerate(encoded[6:])), b'ping')

    def test_ping_interleaved_with_fragmented_video_preserves_frame(self):
        upstream, _ = self.upstream(b'\x02\x02ab\x89\x02hi\x80\x02cd')
        self.addCleanup(upstream.close)
        self.assertEqual(upstream.read_frame(), (9, b'hi'))
        self.assertEqual(upstream.read_frame(), (2, b'abcd'))

    def test_close_unblocks_reader_before_closing_buffer(self):
        upstream, connection = self.upstream()
        upstream.close()
        upstream.close()
        connection.shutdown.assert_called_once_with(socket.SHUT_RDWR)
        connection.close.assert_called_once()


class SupplySettingsTests(unittest.TestCase):
    identity = b'Siglent Technologies,SPD3303X,SPD12345,1.0,V3.0\n'

    def invoke(self, command, responses):
        connection = ScpiConnection(self.identity + responses)
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            result = SiglentSupply('127.0.0.1').configure(command)
        return result, connection.commands

    def test_read_is_query_only(self):
        result, commands = self.invoke({'type': 'read', 'channel': 2},
            b'3.3\n0.1\n0x0024\n3.281\n0.087\n')
        self.assertEqual(result['settings'], {'channel': 2, 'voltage': 3.3, 'current': 0.1, 'output': True})
        self.assertEqual(result['readbackKind'], 'programmed-setpoints')
        self.assertEqual(result['measurement']['channel'], 2)
        self.assertEqual(result['measurement']['measuredVoltageVolts'], 3.281)
        self.assertEqual(result['measurement']['measuredCurrentAmps'], .087)
        self.assertEqual(result['measurement']['outputEnabled'], True)
        self.assertEqual(result['measurement']['readbackKind'], 'measured-output')
        self.assertEqual(commands, ['*IDN?', 'CH2:VOLTage?', 'CH2:CURRent?', 'SYSTem:STATus?',
                                    'MEASure:VOLTage? CH2', 'MEASure:CURRent? CH2'])

    def test_read_rejects_invalid_actual_measurement_without_writing(self):
        for value in (b'nan', b'-0.1', b'33'):
            with self.subTest(value=value):
                connection = ScpiConnection(self.identity + b'5\n0.5\n0x0014\n' + value + b'\n0.1\n')
                with patch('scope_bridge.socket.create_connection', return_value=connection):
                    with self.assertRaises(ValueError):
                        SiglentSupply('127.0.0.1').configure({'type': 'read', 'channel': 1})
                self.assertTrue(all(command.endswith('?') or command.startswith('MEASure:') for command in connection.commands))

    def test_apply_sets_current_limit_before_voltage_on_selected_channel_only(self):
        for channel in (1, 2):
            with self.subTest(channel=channel):
                result, commands = self.invoke(
                    {'type': 'apply', 'channel': channel, 'voltage': 3.3, 'current': 0.1},
                    b'0x0004\n0.1\n3.3\n0.1\n0x0004\n',
                )
                self.assertEqual(commands, [
                    '*IDN?', 'SYSTem:STATus?', f'CH{channel}:CURRent 0.1',
                    f'CH{channel}:CURRent?', f'CH{channel}:VOLTage 3.3', f'CH{channel}:VOLTage?', f'CH{channel}:CURRent?', 'SYSTem:STATus?',
                ])
                self.assertEqual(result['mismatches'], [])
                self.assertFalse(any('OUTP' in command.upper() for command in commands))

    def test_batch_voltage_changes_only_selected_voltage_and_preserves_current_and_outputs(self):
        for channel in (1, 2):
            for voltage in (3, 5, 5.5):
                with self.subTest(channel=channel, voltage=voltage):
                    result, commands = self.invoke(
                        {'type': 'batch-voltage', 'channel': channel, 'voltage': voltage, 'expectedCurrent': .12},
                        f'0x0034\n5\n0.12\n{voltage}\n0.12\n0x0034\n'.encode())
                    self.assertEqual([command for command in commands if not command.endswith('?')],
                                     [f'CH{channel}:VOLTage {voltage:g}'])
                    self.assertEqual(result['settings'], {'channel': channel, 'voltage': voltage,
                                                         'current': .12, 'output': True})
                    self.assertEqual(result['previousSettings']['voltage'], 5)
                    self.assertEqual(result['mismatches'], [])
                    self.assertEqual(result['readbackKind'], 'programmed-setpoints')
                    self.assertTrue(result['voltageOnly'])
                    self.assertFalse(any(f'CH{3-channel}:' in command for command in commands))

    def test_batch_voltage_restore_uses_explicit_saved_voltage_without_current_write(self):
        result, commands = self.invoke(
            {'type': 'batch-voltage', 'channel': 1, 'voltage': 4.78, 'expectedCurrent': .12, 'restoreVoltage': True},
            b'0x0014\n5.5\n0.12\n4.78\n0.12\n0x0014\n')
        self.assertEqual([command for command in commands if not command.endswith('?')], ['CH1:VOLTage 4.78'])
        self.assertTrue(result['restoreVoltage'])
        self.assertEqual(result['mismatches'], [])

    def test_batch_voltage_rejects_off_output_mode_timer_and_current_drift_before_writing(self):
        cases = ((1, b'0x0004\n'), (2, b'0x0014\n'),
                 (1, b'0x0018\n'), (1, b'0x0054\n'), (2, b'0x00b4\n'),
                 (1, b'0x0014\n5\n0.5\n'))
        for channel, replies in cases:
            with self.subTest(channel=channel, replies=replies):
                connection = ScpiConnection(self.identity + replies)
                with patch('scope_bridge.socket.create_connection', return_value=connection):
                    with self.assertRaises(ValueError):
                        SiglentSupply('127.0.0.1').configure(
                            {'type': 'batch-voltage', 'channel': channel, 'voltage': 3, 'expectedCurrent': .12})
                self.assertTrue(all(command.endswith('?') for command in connection.commands))

    def test_batch_voltage_reports_voltage_or_current_mismatch_without_restoring_or_toggling(self):
        for actual_voltage, actual_current, mismatch in ((4.9, .12, 'voltage'), (5, .2, 'current')):
            with self.subTest(mismatch=mismatch):
                result, commands = self.invoke(
                    {'type': 'batch-voltage', 'channel': 1, 'voltage': 5, 'expectedCurrent': .12},
                    f'0x0014\n3\n0.12\n{actual_voltage}\n{actual_current}\n0x0014\n'.encode())
                self.assertEqual(result['mismatches'], [mismatch])
                self.assertEqual([command for command in commands if not command.endswith('?')], ['CH1:VOLTage 5'])

    def test_batch_voltage_post_write_state_drift_aborts_without_replaying(self):
        for status in (0x0004, 0x0034, 0x0018, 0x0054):
            with self.subTest(status=status):
                connection = ScpiConnection(self.identity + f'0x0014\n3\n0.12\n5\n0.12\n{status:#x}\n'.encode())
                with patch('scope_bridge.socket.create_connection', return_value=connection) as connect:
                    with self.assertRaisesRegex(RuntimeError, 'state changed'):
                        SiglentSupply('127.0.0.1').configure(
                            {'type': 'batch-voltage', 'channel': 1, 'voltage': 5, 'expectedCurrent': .12})
                connect.assert_called_once()
                self.assertEqual([command for command in connection.commands if not command.endswith('?')], ['CH1:VOLTage 5'])

    def test_batch_voltage_lost_readback_does_not_replay_write(self):
        connection = ScpiConnection(self.identity + b'0x0014\n3\n0.12\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection) as connect:
            with self.assertRaises(ConnectionError):
                SiglentSupply('127.0.0.1').configure(
                    {'type': 'batch-voltage', 'channel': 1, 'voltage': 5, 'expectedCurrent': .12})
        connect.assert_called_once()
        self.assertEqual([command for command in connection.commands if not command.endswith('?')], ['CH1:VOLTage 5'])

    def test_batch_voltage_rejects_invalid_targets_and_missing_current_before_connecting(self):
        invalid = [{'voltage': value, 'expectedCurrent': .12} for value in (0, 3.1, 6, None, True, float('nan'))]
        invalid += [{'voltage': 5, 'expectedCurrent': value} for value in (None, True, -.1, 3.3, float('inf'))]
        invalid += [{'voltage': value, 'expectedCurrent': .12, 'restoreVoltage': True} for value in (-.01, 6.01)]
        invalid += [{'voltage': 5, 'expectedCurrent': .12, 'restoreVoltage': 1}]
        with patch('scope_bridge.socket.create_connection') as connect:
            for options in invalid:
                with self.subTest(options=options), self.assertRaises(ValueError):
                    SiglentSupply('127.0.0.1').configure({'type': 'batch-voltage', 'channel': 1, **options})
            connect.assert_not_called()

    def test_tracking_and_active_channel_timer_prevent_writes(self):
        for channel, status in [(1, '0x0008'), (1, '0x000c'), (1, '0x0044'), (2, '0x0084')]:
            connection = ScpiConnection(self.identity + f'{status}\n'.encode())
            with self.subTest(channel=channel, status=status):
                with patch('scope_bridge.socket.create_connection', return_value=connection):
                    with self.assertRaises(ValueError):
                        SiglentSupply('127.0.0.1').configure({'type': 'apply', 'channel': channel, 'voltage': 3, 'current': 0.1})
                self.assertTrue(all(command.endswith('?') for command in connection.commands))

    def test_invalid_input_prevents_connection(self):
        invalid = [
            {'type': 'apply', 'channel': 1, 'voltage': value, 'current': 0.1}
            for value in [None, -1, 33, True, float('nan'), float('inf'), '3;*RST']
        ] + [
            {'type': 'apply', 'channel': 1, 'voltage': 3, 'current': value}
            for value in [None, -0.1, 3.201, False, float('inf')]
        ] + [{'type': 'read', 'channel': value} for value in [0, 3, True, '1']]
        with patch('scope_bridge.socket.create_connection') as connect:
            for command in invalid:
                with self.subTest(command=command), self.assertRaises(ValueError):
                    SiglentSupply('127.0.0.1').configure(command)
            connect.assert_not_called()

    def test_wrong_instrument_is_not_written(self):
        connection = ScpiConnection(b'RIGOL,DG4102,123,1.0\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            with self.assertRaisesRegex(ValueError, 'Expected SIGLENT'):
                SiglentSupply('127.0.0.1').configure({'type': 'apply', 'channel': 1, 'voltage': 3, 'current': 0.1})
        self.assertEqual(connection.commands, ['*IDN?'])

    def test_readback_rounding_and_zero_values(self):
        result, _ = self.invoke({'type': 'apply', 'channel': 1, 'voltage': 3.3001, 'current': 0}, b'0x0004\n0\n3.3\n0\n0x0004\n')
        self.assertEqual(result['mismatches'], ['voltage'])
        self.assertEqual(result['settings']['current'], 0)

    def test_unaccepted_current_limit_does_not_change_voltage(self):
        connection = ScpiConnection(self.identity + b'0x0004\n0.5\n1.2\n0x0004\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            result = SiglentSupply('127.0.0.1').configure({'type': 'apply', 'channel': 1, 'voltage': 5, 'current': 0.1})
        self.assertNotIn('CH1:VOLTage 5', connection.commands)
        self.assertEqual(result['settings']['voltage'], 1.2)
        self.assertIn('current', result['mismatches'])

    def test_supply_total_deadline_stops_before_writing(self):
        connection = ScpiConnection(self.identity)
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            with patch('scope_bridge.time.monotonic', side_effect=[0, 0, 0, 0, 11]):
                with self.assertRaisesRegex(TimeoutError, 'timed out'):
                    SiglentSupply('127.0.0.1').configure({'type': 'apply', 'channel': 1, 'voltage': 3.3, 'current': 0.1})
        self.assertEqual(connection.commands, ['*IDN?'])

    def test_output_is_explicit_isolated_and_keeps_all_setpoints(self):
        for channel in (1, 2):
            for enabled in (True, False):
                with self.subTest(channel=channel, enabled=enabled):
                    other_bit = 1 << ((3 - channel) + 3)
                    before = 4 | other_bit | (0 if enabled else 1 << (channel + 3))
                    after = 4 | other_bit | (1 << (channel + 3) if enabled else 0)
                    result, commands = self.invoke(
                        {'type': 'output', 'channel': channel, 'enabled': enabled, 'voltage': 31, 'current': 3},
                        f'{before:#x}\n1.8\n0.05\n{after:#x}\n'.encode(),
                    )
                    self.assertEqual(result['settings']['output'], enabled)
                    self.assertEqual(result['mismatches'], [])
                    expected_command = f'OUTPut CH{channel},' + ('ON' if enabled else 'OFF')
                    self.assertEqual([command for command in commands if not command.endswith('?')], [expected_command])
                    self.assertEqual(result['settings']['voltage'], 1.8)
                    self.assertEqual(result['settings']['current'], 0.05)

    def test_output_rejected_by_instrument_returns_actual_state_and_warning(self):
        result, _ = self.invoke({'type': 'output', 'channel': 1, 'enabled': True}, b'0x0004\n3.3\n0.1\n' + b'0x0004\n' * 5)
        self.assertEqual(result['settings']['output'], False)
        self.assertIn('output', result['mismatches'])

    def test_output_rejects_non_boolean_before_connecting(self):
        with patch('scope_bridge.socket.create_connection') as connect:
            for value in (None, 0, 1, 'ON', 'false', [], {}):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    SiglentSupply('127.0.0.1').configure({'type': 'output', 'channel': 1, 'enabled': value})
            connect.assert_not_called()

    def test_output_guards_tracking_timer_and_invalid_status_before_writing(self):
        for channel, status in [(1, '0x0008'), (2, '0x000c'), (1, '0x0044'), (2, '0x0084'), (1, '-1'), (2, 'invalid')]:
            connection = ScpiConnection(self.identity + f'{status}\n'.encode())
            with self.subTest(channel=channel, status=status), patch('scope_bridge.socket.create_connection', return_value=connection):
                with self.assertRaises(ValueError):
                    SiglentSupply('127.0.0.1').configure({'type': 'output', 'channel': channel, 'enabled': True})
                self.assertTrue(all(command.endswith('?') for command in connection.commands))

    def test_output_detects_other_channel_change(self):
        with self.assertRaisesRegex(RuntimeError, 'other channel'):
            self.invoke({'type': 'output', 'channel': 1, 'enabled': True}, b'0x0004\n3.3\n0.1\n0x0034\n')

    def test_output_write_then_disconnect_is_not_success_or_retry(self):
        connection = ScpiConnection(self.identity + b'0x0004\n3.3\n0.1\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            with self.assertRaises(ConnectionError):
                SiglentSupply('127.0.0.1').configure({'type': 'output', 'channel': 1, 'enabled': True})
        self.assertEqual(connection.commands.count('OUTPut CH1,ON'), 1)


class ScopeCaptureTests(unittest.TestCase):
    def setUp(self):
        self.image = patch.object(RigolScope, 'capture_image', return_value=b'\xff\xd8\xffTEST').start()
        self.addCleanup(patch.stopall)

    @staticmethod
    def full_record(points=25003, fault=''):
        def block(data):
            count = str(len(data)).encode()
            return b'#' + str(len(count)).encode() + count + data + b'\r\n'
        prefix = (
            b'RIGOL,MHO5054,SIM,1.0\nRUN\n1\nSTOP\n1\n0\n0\n0\n'
            + f'{points}\n1e6\nNORM\n1e-3\n'.encode()
            + b'CHAN1\nNORM\nBYTE\n1\n1000\n1000\nRAW\nASC\n'
        )
        data = prefix + f'{points}\n2,2,{points},1,1e-6,-4e-6,0,0.01,0,0\n0.1\n-0.02\n'.encode()
        for start in range(1, points + 1, CAPTURE_CHUNK_POINTS):
            stop = min(start + CAPTURE_CHUNK_POINTS - 1, points)
            data += f'STOP\n1\n{start}\n{stop}\n{stop - start + 1}\n'.encode()
            values = ','.join(f'{index * 0.001:.9E}' for index in range(start - 1, stop)).encode()
            if fault == 'short' and start > 1:
                data += block(b'1')
                for _ in range(5):
                    data += b'CHAN1\nRAW\nASC\n' + f'STOP\n1\n{start}\n{stop}\n{stop - start + 1}\n'.encode() + block(b'1')
                data += b'1\n'
                return data
            data += block(values)
        return data + b'1\nSTOP\n'

    def test_full_memory_stream_keeps_every_point_and_does_not_run_or_resize(self):
        connection = ScpiConnection(self.full_record())
        events = []
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            result = RigolScope('127.0.0.1', 5025).capture_stopped(emit=lambda event: events.append(json.loads(json.dumps(event))))
        chunks = [event for event in events if event['state'] == 'capture-chunk']
        self.assertEqual([event['start'] for event in chunks], [1, 10001, 20001])
        self.assertEqual([event['points'] for event in chunks], [10000, 10000, 5003])
        rows = ''.join(event['csv'] for event in chunks).splitlines()
        self.assertEqual(len(rows), 25003)
        self.assertEqual(float(rows[-1].split(',')[1]), 25.002)
        self.assertAlmostEqual(float(rows[-1].split(',')[0]), 25002e-6 - 4e-6)
        self.assertIn('2.500200000E+01', rows[-1])
        self.assertEqual(result['mode'], 'raw')
        self.assertEqual(result['channels'][0]['points'], 25003)
        self.assertNotIn('samplesVolts', result['channels'][0])
        self.assertNotIn(':RUN', connection.commands)
        self.assertNotIn(':ACQuire:MDEPth 25003', connection.commands)
        self.assertEqual(connection.commands.count(':STOP'), 1)
        self.assertIn(':WAVeform:MODE NORM', connection.commands)

    def test_short_later_chunk_aborts_and_restores_readout(self):
        connection = ScpiConnection(self.full_record(fault='short'))
        events = []
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            with self.assertRaisesRegex(ValueError, 'incomplete.*after 6 attempts'):
                RigolScope('127.0.0.1', 5025).capture_stopped(emit=events.append)
        self.assertEqual(len([event for event in events if event['state'] == 'capture-chunk']), 1)
        self.assertEqual(connection.commands.count(':WAVeform:DATA?'), 7)
        self.assertIn(':WAVeform:MODE NORM', connection.commands)
        self.assertNotIn(':RUN', connection.commands)

    def test_fully_framed_short_chunk_is_retried_without_duplicate_or_missing_points(self):
        good = self.full_record(points=10007)
        needle = b'STOP\n1\n10001\n10007\n7\n'
        prefix, suffix = good.split(needle, 1)
        short = b'#111\r\n'
        replies = prefix + needle + short + b'CHAN1\nRAW\nASC\n' + needle + suffix
        connection = ScpiConnection(replies)
        events = []
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            result = RigolScope('127.0.0.1', 5025).capture_stopped(emit=events.append)
        chunks = [e for e in events if e['state'] == 'capture-chunk']
        self.assertEqual([e['start'] for e in chunks], [1, 10001])
        self.assertEqual([e['points'] for e in chunks], [10000, 7])
        self.assertEqual(result['channels'][0]['points'], 10007)
        self.assertEqual(connection.commands.count(':WAVeform:STARt 10001'), 2)
        self.assertNotIn(':RUN', connection.commands)

    def test_timeout_identifies_the_exact_query(self):
        connection = ScpiConnection(b'')
        with patch.object(connection.responses, 'read', side_effect=TimeoutError('timed out')):
            with patch('scope_bridge.socket.create_connection', return_value=connection):
                with self.assertRaisesRegex(ConnectionError, r'SCPI response failed at \*IDN\?'):
                    RigolScope('127.0.0.1', 5025).capture_stopped()

    def test_screenshot_timeout_retries_separately_without_poisoning_waveform_connection(self):
        self.image.side_effect = [TimeoutError('timed out'), b'\xff\xd8\xffTEST']
        result, commands = self.invoke(self.full_record(points=7))
        self.assertEqual(self.image.call_count, 2)
        self.assertEqual(result['channels'][0]['points'], 7)
        self.assertNotIn(':DISPlay:DATA? JPG', commands)
        self.assertNotIn(':RUN', commands)

    def test_repeated_screenshot_failure_keeps_waveform_and_names_command(self):
        self.image.side_effect = TimeoutError('timed out')
        result, commands = self.invoke(self.full_record(points=7))
        self.assertEqual(self.image.call_count, 6)
        self.assertTrue(any(':DISPlay:DATA? JPG failed after 6 fresh connections' in warning
                            for warning in result['warnings']))
        self.assertEqual(result['screenshotStatus'], 'missing')
        self.assertIn(':WAVeform:DATA?', commands)

    def test_transport_failure_reconnects_and_rejects_a_different_record(self):
        replies = self.full_record(points=7)
        # TMC declares a full payload but closes before providing it.
        position = replies.index(b'#', replies.index(b'RAW\nASC\n'))
        connection = ScpiConnection(replies[:position] + b'#510000')
        fresh = ScpiConnection(b'RIGOL,MHO5054,SIM,1.0\nRUN\n')
        with patch('scope_bridge.socket.create_connection', side_effect=[connection, fresh]):
            with self.assertRaisesRegex(RuntimeError, 'Stopped acquisition changed'):
                RigolScope('127.0.0.1', 5025).capture_stopped()
        # Initial readout reset is allowed; a failed transport must never be
        # reused to restore the former waveform settings after DATA?.
        data_index = connection.commands.index(':WAVeform:DATA?')
        self.assertEqual(connection.commands[data_index + 1:], [])
        self.assertNotIn(':RUN', connection.commands)

    def test_transport_reconnect_reads_only_uncommitted_chunk(self):
        replies = self.full_record(points=7)
        position = replies.index(b'#', replies.index(b'RAW\nASC\n'))
        connection = ScpiConnection(replies[:position] + b'#510000')
        preamble = b'2,2,7,1,1e-6,-4e-6,0,0.01,0,0\n'
        prefix = b'RIGOL,MHO5054,SIM,1.0\nSTOP\n7\n1e6\nNORM\n1e-3\n1\nRAW\nASC\n' + preamble + b'0.1\n-0.02\n'
        range_start = b'STOP\n1\n1\n7\n7\n'
        chunk_and_restore = replies[replies.index(range_start):]
        fresh = ScpiConnection(prefix + chunk_and_restore)
        events = []
        with patch('scope_bridge.socket.create_connection', side_effect=[connection, fresh]):
            result = RigolScope('127.0.0.1', 5025).capture_stopped(emit=events.append)
        chunks = [event for event in events if event['state'] == 'capture-chunk']
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]['points'], 7)
        self.assertEqual(result['transportReconnects'][0]['start'], 1)
        self.assertEqual(result['channels'][0]['points'], 7)
        self.assertNotIn(':RUN', fresh.commands)

    def adaptive_capture(self, waveform_fault, events, *, window=(4001, 19007), changed_after_reconnect=None,
                         failed_connections=(), retry_progress=None):
        from instrument_simulator import Simulator

        simulator = Simulator()
        simulator.trigger_status = 'STOP'
        simulator.enabled_channels = [1]
        initial_readout = simulator.waveform.copy()
        connections = []
        connection_attempts = 0
        reads = []

        class ReplyBuffer(io.BytesIO):
            timeout = False

            def read(self, size=-1):
                if self.timeout:
                    raise TimeoutError('waveform data timed out')
                return super().read(size)

        class WaveformConnection(ScpiConnection):
            def __init__(self):
                self.commands = []
                self.responses = ReplyBuffer()

            def sendall(self, payload):
                super().sendall(payload)
                command = self.commands[-1]
                reply = None
                if command == ':WAVeform:DATA?':
                    start, stop = (int(simulator.waveform[key]) for key in ('START', 'STOP'))
                    reads.append((start, stop))
                    fault = waveform_fault(start, stop)
                    if fault == 'timeout':
                        self.responses.timeout = True
                        return
                    if fault == 'short':
                        reply = b'0'
                if changed_after_reconnect and len(connections) > 1 and command == changed_after_reconnect[0]:
                    reply = changed_after_reconnect[1]
                if reply is None:
                    reply, disconnect = simulator.execute(command, 'scope')
                    if disconnect:
                        raise AssertionError(f'Unexpected simulator disconnect at {command}')
                if isinstance(reply, str):
                    response = reply.encode('ascii') + b'\n'
                elif isinstance(reply, bytes):
                    length = str(len(reply)).encode('ascii')
                    response = b'#' + str(len(length)).encode('ascii') + length + reply + b'\r\n'
                else:
                    return
                self.responses.seek(0)
                self.responses.truncate()
                self.responses.write(response)
                self.responses.seek(0)

        def connect(*_args, **_kwargs):
            nonlocal connection_attempts
            connection_attempts += 1
            if connection_attempts in failed_connections:
                raise TimeoutError('simulated reconnect timeout')
            connection = WaveformConnection()
            connections.append(connection)
            return connection

        with patch('scope_bridge.socket.create_connection', side_effect=connect):
            capture = RigolScope('127.0.0.1', 5025).capture_stopped(
                emit=events.append, point_window=lambda _info: window, include_screenshot=False,
                require_already_stopped=True, adaptive_chunks=True, retry_progress=retry_progress,
            )
        self.assertEqual(simulator.trigger_status, 'STOP')
        self.assertEqual(simulator.waveform, initial_readout)
        for connection in connections:
            self.assertNotIn(':RUN', connection.commands)
            self.assertNotIn(':STOP', connection.commands)
            self.assertNotIn(':SINGle', connection.commands)
        self.assertEqual(capture['channels'][0]['points'], simulator.memory_depth)
        rows = [line for event in events if event['state'] == 'capture-chunk' for line in event['csv'].splitlines()]
        self.assertEqual(len(rows), window[1] - window[0] + 1)
        for point, row in enumerate(rows, window[0]):
            time_seconds, voltage = map(float, row.split(','))
            self.assertAlmostEqual(time_seconds, (point - 1) * 1e-6 - 4e-6)
            self.assertAlmostEqual(voltage, (point - 4) * 0.01)
        return capture, reads, connections

    def test_adaptive_capture_shrinks_a_short_later_range_without_rewriting_points(self):
        window = (4001, 24507)
        initial_range = (4001, 14000)
        short_range = (14001, 24000)

        def waveform_fault(start, stop):
            return 'short' if (start, stop) == short_range else None

        events = []
        capture, reads, _ = self.adaptive_capture(waveform_fault, events, window=window)
        chunks = [event for event in events if event['state'] == 'capture-chunk']
        self.assertEqual(reads.count(initial_range), 1)
        self.assertEqual(reads.count(short_range), 1)
        self.assertIn((14001, 16500), reads)
        self.assertTrue(any('2500 points' in warning for warning in capture['warnings']))
        self.assertEqual((chunks[0]['start'], chunks[0]['points']), (4001, 10000))
        self.assertEqual((chunks[1]['start'], chunks[1]['points']), (14001, 2500))

    def test_adaptive_capture_recovers_from_stalled_first_range_on_verified_fresh_connections(self):
        first_range = (4001, 14000)
        retry_range = (4001, 6500)
        stalls = {first_range: 1, retry_range: 4}

        def waveform_fault(start, stop):
            read_range = (start, stop)
            if stalls.get(read_range, 0):
                stalls[read_range] -= 1
                return 'timeout'
            return None

        events = []
        attempts = []
        capture, reads, connections = self.adaptive_capture(waveform_fault, events,
                                                            retry_progress=lambda **fields: attempts.append(fields))
        self.assertEqual(reads.count(first_range), 1)
        self.assertEqual(reads.count(retry_range), 5)
        self.assertEqual([row['retryChunkPoints'] for row in capture['transportReconnects']], [2500] * 5)
        self.assertEqual([(event['start'], event['points']) for event in events if event['state'] == 'capture-chunk'][0],
                         (4001, 2500))
        self.assertEqual(len(connections), 6)
        self.assertEqual(attempts, [{'channel': 1, 'attempt': number, 'maxAttempts': 6}
                                  for number in range(2, 7)])
        for connection in connections[1:]:
            self.assertIn(':WAVeform:DATA?', connection.commands)
            before_data = connection.commands[:connection.commands.index(':WAVeform:DATA?')]
            for query in ('*IDN?', ':TRIGger:STATus?', ':ACQuire:MDEPth?', ':ACQuire:SRATe?', ':ACQuire:TYPE?',
                          ':TIMebase:MAIN:SCALe?', ':WAVeform:PREamble?', ':CHANnel1:SCALe?', ':CHANnel1:OFFSet?'):
                self.assertIn(query, before_data)

    def test_adaptive_capture_rejects_a_changed_record_after_a_stalled_first_range(self):
        events = []
        with self.assertRaisesRegex(RuntimeError, 'Stopped acquisition changed'):
            self.adaptive_capture(lambda _start, _stop: 'timeout', events,
                                  changed_after_reconnect=(':ACQuire:SRATe?', '2e6'))
        self.assertFalse(any(event['state'] == 'capture-chunk' for event in events))

    def test_adaptive_capture_counts_failed_reconnects_against_existing_chunk_budget(self):
        def waveform_fault(start, stop):
            return 'timeout' if (start, stop) == (4001, 14000) else None

        events = []
        capture, reads, connections = self.adaptive_capture(waveform_fault, events, failed_connections=(2, 3, 4, 5))
        self.assertEqual(len(connections), 2)
        self.assertEqual(reads[:2], [(4001, 14000), (4001, 6500)])
        self.assertEqual([row['attempt'] for row in capture['transportReconnects']], [6])

        events = []
        with self.assertRaisesRegex(ConnectionError, 'reconnect failed at CH1 points 4001-14000 after 6 attempts'):
            self.adaptive_capture(waveform_fault, events, failed_connections=(2, 3, 4, 5, 6))
        self.assertFalse(any(event['state'] == 'capture-chunk' for event in events))

    def test_already_stopped_full_capture_saves_without_stop_or_run(self):
        replies = self.full_record(points=7).replace(b'RUN\n1\nSTOP\n', b'STOP\nSTOP\n', 1)
        connection = ScpiConnection(replies)
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            result = RigolScope('127.0.0.1', 5025).capture_stopped()
        self.assertTrue(result['wasStopped'])
        self.assertEqual(result['channels'][0]['points'], 7)
        self.assertNotIn(':STOP', connection.commands)
        self.assertNotIn(':RUN', connection.commands)

    def test_disk_failure_stops_reading_and_restores_readout(self):
        connection = ScpiConnection(self.full_record(points=7))
        def disk_error(event):
            if event['state'] == 'capture-channel':
                raise OSError('Disk full')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            with self.assertRaisesRegex(OSError, 'Disk full'):
                RigolScope('127.0.0.1', 5025).capture_stopped(emit=disk_error)
        self.assertNotIn(':WAVeform:DATA?', connection.commands)
        self.assertIn(':WAVeform:MODE NORM', connection.commands)

    def invoke(self, responses):
        connection = ScpiConnection(responses)
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            result = RigolScope('127.0.0.1', 5025).capture_stopped()
        return result, connection.commands

    def test_wrong_instrument_is_not_stopped(self):
        connection = ScpiConnection(b'SIGLENT,SPD3303X,SIM,1.0\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            with self.assertRaisesRegex(ValueError, 'Expected RIGOL'):
                RigolScope('127.0.0.1', 5025).capture_stopped()
        self.assertEqual(connection.commands, ['*IDN?'])

    def test_invalid_status_does_not_send_stop(self):
        connection = ScpiConnection(b'RIGOL,MHO5054,SIM,1.0\ninvalid\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            with self.assertRaisesRegex(ValueError, 'trigger status'):
                RigolScope('127.0.0.1', 5025).capture_stopped()
        self.assertNotIn(':STOP', connection.commands)

    def test_already_stopped_no_channels_has_no_stop_or_run_command(self):
        connection = ScpiConnection(b'RIGOL,MHO5054,SIM,1.0\nSTOP\nSTOP\n0\n0\n0\n0\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            with self.assertRaisesRegex(ValueError, 'No analog channels'):
                RigolScope('127.0.0.1', 5025).capture_stopped()
        self.assertNotIn(':STOP', connection.commands)
        self.assertNotIn(':RUN', connection.commands)

    def test_unconfirmed_stop_prevents_data_read(self):
        connection = ScpiConnection(b'RIGOL,MHO5054,SIM,1.0\nRUN\n0\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            with self.assertRaisesRegex(RuntimeError, 'stop completion'):
                RigolScope('127.0.0.1', 5025).capture_stopped()
        self.assertEqual(connection.commands, ['*IDN?', ':TRIGger:STATus?', ':STOP', '*OPC?'])


class ScopeCaptureStoreTests(unittest.TestCase):
    def setUp(self):
        patch.object(RigolScope, 'capture_image', return_value=b'\xff\xd8\xffTEST').start()
        self.addCleanup(patch.stopall)
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / 'runs'

    def test_full_capture_writes_all_files_and_removes_marker_only_after_completion(self):
        store = ScopeCaptureStore(self.root, '32mV', chip_threshold=32,
                                  threshold_metadata={'thresholdEncoding': 'code-times-8mv-v2', 'chipThresholdCode': 4})
        self.addCleanup(store.close)
        self.assertTrue(store.marker.exists())
        connection = ScpiConnection(ScopeCaptureTests.full_record())
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            capture = RigolScope('127.0.0.1', 5025).capture_stopped(emit=store.write_event)
        self.assertTrue(store.marker.exists())
        result = store.finish(capture, 'offline-test')
        self.assertFalse(store.marker.exists())
        self.assertEqual(result['savedPath'], str(self.root / '32mV_1'))
        self.assertEqual(sorted(path.name for path in store.directory.iterdir()), ['32mV_1.jpg', '32mV_1.json', '32mV_1_CH1.csv'])
        lines = (store.directory / '32mV_1_CH1.csv').read_text().splitlines()
        self.assertEqual(lines[0], 'time_s,voltage_V')
        self.assertEqual(len(lines), 25004)
        self.assertEqual(float(lines[-1].split(',')[1]), 25.002)
        info = json.loads((store.directory / '32mV_1.json').read_text(encoding='utf-8'))
        self.assertTrue(info['complete'])
        self.assertEqual(info['threshold'], '32mV')
        self.assertEqual(info['thresholdEncoding'], 'code-times-8mv-v2')
        self.assertEqual(info['chipThresholdCode'], 4)
        self.assertEqual(info['channels'][0]['points'], 25003)
        self.assertIn('captureTime', info)
        self.assertNotIn('screenshotJpeg', info)

    def test_numbering_is_same_threshold_maximum_plus_one_and_exclusive(self):
        self.root.mkdir()
        for name in ('32mV_1', '32mV_3', '64mV_100'):
            (self.root / name).mkdir()
        first = ScopeCaptureStore(self.root, '32mV')
        second = ScopeCaptureStore(self.root, '32mv')
        self.assertEqual((first.trial, second.trial), (4, 5))
        with self.assertRaisesRegex(ValueError, 'already exists'):
            ScopeCaptureStore(self.root, '32MV', 4)
        explicit = ScopeCaptureStore(self.root, '32mV', 10)
        self.assertEqual(explicit.trial, 10)

    def test_bad_name_or_number_is_rejected_before_creating_directory(self):
        for label, trial in [('', None), ('../escape', None), ('D:\\escape', None), ('bad\nname', None), ('bad.', None), ('x', True), ('x', 0), ('x', 1000000), ('x', '1')]:
            with self.subTest(label=label, trial=trial), self.assertRaises(ValueError):
                ScopeCaptureStore(self.root, label, trial)
        self.assertFalse(self.root.exists())

    def test_failed_later_chunk_retains_marker_and_reserves_number(self):
        store = ScopeCaptureStore(self.root, '32mV')
        self.addCleanup(store.close)
        connection = ScpiConnection(ScopeCaptureTests.full_record(fault='short'))
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            with self.assertRaisesRegex(ValueError, 'incomplete'):
                RigolScope('127.0.0.1', 5025).capture_stopped(emit=store.write_event)
        store.close()
        self.assertTrue(store.marker.exists())
        self.assertFalse((store.directory / '32mV_1.json').exists())
        self.assertEqual(ScopeCaptureStore(self.root, '32mV').trial, 2)

    def test_disk_failure_never_marks_capture_complete(self):
        store = ScopeCaptureStore(self.root, '32mV')
        self.addCleanup(store.close)
        connection = ScpiConnection(ScopeCaptureTests.full_record(points=7))
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            capture = RigolScope('127.0.0.1', 5025).capture_stopped(emit=store.write_event)
        with patch('scope_bridge.os.fsync', side_effect=OSError('Disk full')):
            with self.assertRaisesRegex(OSError, 'Disk full'):
                store.finish(capture, 'test')
        self.assertTrue(store.marker.exists())
        self.assertFalse((store.directory / '32mV_1.json').exists())

    def test_default_source_is_external_e_and_archive_stays_local_d(self):
        import scope_bridge
        self.assertEqual(DEFAULT_RUNS_DIRECTORY, Path('E:/runs'))
        self.assertEqual(scope_bridge.DEFAULT_ARCHIVE_DIRECTORY, Path(scope_bridge.__file__).resolve().parent / 'runs')

    def test_failure_marker_records_command_and_partial_counts_without_success_json(self):
        store = ScopeCaptureStore(self.root, '32mV')
        self.addCleanup(store.close)
        store.fail(TimeoutError('SCPI screenshot failed at :DISPlay:DATA? JPG: timed out'), 'reading stopped oscilloscope')
        marker = store.marker.read_text(encoding='utf-8')
        self.assertIn('INCOMPLETE', marker)
        self.assertIn(':DISPlay:DATA? JPG', marker)
        from scope_bridge import BRIDGE_BUILD
        self.assertIn(BRIDGE_BUILD, marker)
        self.assertEqual(list(store.directory.glob('*.json')), [])


class ScopeControlEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.storage_temporary = tempfile.TemporaryDirectory()
        cls.bridge = BridgeState('127.0.0.1', 5025, 1000, ['http://localhost:8000'], 'test-secret',
                                 Path(cls.storage_temporary.name) / 'runs')
        handler = type('TestScopeHandler', (ScopeBridgeHandler,), {'bridge': cls.bridge})
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        cls.server.daemon_threads = True
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.bridge.stopping.set()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        cls.storage_temporary.cleanup()

    def connect(self, key='test-secret', origin='http://localhost:8000', path='/scope-control'):
        stream = socket.create_connection(self.server.server_address, timeout=2)
        stream.settimeout(2)
        stream.sendall((
            f'GET {path}?key={key} HTTP/1.1\r\n'
            f'Host: localhost\r\nOrigin: {origin}\r\nUpgrade: websocket\r\n'
            'Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n'
            'Sec-WebSocket-Version: 13\r\n\r\n'
        ).encode('ascii'))
        reader = stream.makefile('rb')
        status = reader.readline().decode('ascii').strip()
        while reader.readline() not in (b'\r\n', b''):
            pass
        return stream, reader, status

    def request(self, command, path='/scope-control'):
        stream, reader, status = self.connect(path=path)
        self.assertIn('101', status)
        try:
            payload = json.dumps(command).encode('utf-8')
            mask = b'ABCD'
            length = len(payload)
            header = bytes([0x81, 0x80 | length]) if length < 126 else bytes([0x81, 0xFE]) + struct.pack('!H', length)
            stream.sendall(header + mask + bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload)))
            opcode, length = reader.read(2)
            self.assertEqual(opcode, 0x81)
            if length == 126:
                length = struct.unpack('!H', reader.read(2))[0]
            elif length == 127:
                length = struct.unpack('!Q', reader.read(8))[0]
            return json.loads(reader.read(length))
        finally:
            reader.close()
            stream.close()

    def test_control_endpoint_does_not_subscribe_to_video_or_screenshots(self):
        result = {'settings': {'timebaseSeconds': 0.001, 'channels': []}, 'mismatches': []}
        with patch.object(RigolScope, 'configure', return_value=result) as configure:
            response = self.request({'type': 'timebase', 'timebaseSeconds': 0.001})
        self.assertEqual(response['type'], 'scope-control')
        self.assertEqual(response['state'], 'ok')
        configure.assert_called_once()
        self.assertEqual(len(self.bridge.clients), 0)

    def test_readback_mismatch_is_warning_not_success(self):
        with patch.object(RigolScope, 'configure', return_value={'settings': {}, 'mismatches': ['scale differs']}):
            self.assertEqual(self.request({'type': 'read'})['state'], 'warning')

    def test_malformed_command_returns_error_and_bridge_survives(self):
        with patch.object(RigolScope, 'configure') as configure:
            for command in [[], None, {'type': 'read', 'port': True}, {'type': 'read', 'ip': 'invalid'}]:
                with self.subTest(command=command):
                    self.assertEqual(self.request(command)['state'], 'error')
            configure.assert_not_called()

    def test_instrument_failure_is_returned_to_client(self):
        with patch.object(RigolScope, 'configure', side_effect=socket.timeout('Instrument timed out')):
            response = self.request({'type': 'read'})
        self.assertEqual(response['state'], 'error')
        self.assertIn('timed out', response['message'])

    def test_screen_read_is_read_only_and_releases_scope_lock(self):
        with patch.object(RigolScope, 'capture_image', return_value=b'\xff\xd8\xffTEST') as image:
            with patch.object(RigolScope, 'acquisition') as acquisition:
                response = self.request({'type': 'screen-read', 'ip': '127.0.0.1'})
        self.assertEqual(response['state'], 'ok')
        self.assertEqual(response['screenshot']['type'], 'screenshot')
        image.assert_called_once()
        acquisition.assert_not_called()
        self.assertTrue(self.bridge.scope_control_lock.acquire(blocking=False))
        self.bridge.scope_control_lock.release()

    def test_eof_during_capture_returns_error_instead_of_silent_close(self):
        with patch.object(RigolScope, 'capture_stopped', side_effect=EOFError('Instrument closed its connection')):
            response = self.request({'type': 'capture-save', 'protocol': 2, 'ip': '127.0.0.1'})
        self.assertEqual(response['state'], 'error')
        self.assertIn('Instrument closed its connection', response['message'])
        self.assertIn('127.0.0.1:5025', response['message'])

    def test_control_endpoint_requires_configured_access_key_and_origin(self):
        for key, origin, expected in [('', 'http://localhost:8000', '401'), ('test-secret', 'https://untrusted.example', '403')]:
            stream, reader, status = self.connect(key=key, origin=origin)
            try:
                self.assertIn(expected, status)
            finally:
                reader.close()
                stream.close()

    def test_capture_uses_control_lock_and_returns_actual_capture(self):
        with patch.object(RigolScope, 'capture_stopped', return_value={'mode': 'raw', 'channels': []}) as capture:
            response = self.request({'type': 'capture-save', 'protocol': 2, 'ip': '127.0.0.1'})
        capture.assert_called_once()
        self.assertEqual(response['type'], 'scope-control')
        self.assertEqual(response['capture']['mode'], 'raw')
        self.assertTrue(self.bridge.scope_control_lock.acquire(blocking=False))
        self.bridge.scope_control_lock.release()

    def test_acquisition_actions_use_authenticated_locked_control_endpoint(self):
        result = {'acquisition': {'triggerStatus': 'STOP', 'command': ':STOP'}, 'mismatches': []}
        for action in ('acquisition-read', 'run-stop', 'single'):
            with patch.object(RigolScope, 'acquisition', return_value=result) as acquisition:
                response = self.request({'type': action, 'ip': '127.0.0.1'})
            self.assertEqual(response['state'], 'ok')
            self.assertEqual(response['action'], action)
            acquisition.assert_called_once()
        self.bridge.scope_control_lock.acquire()
        try:
            with patch.object(RigolScope, 'acquisition') as acquisition:
                response = self.request({'type': 'run-stop'})
                acquisition.assert_not_called()
                self.assertEqual(response['state'], 'error')
        finally:
            self.bridge.scope_control_lock.release()

    def test_capture_generator_snapshot_failure_is_explicit_and_read_only(self):
        command = {'type': 'capture-save', 'generator': {'ip': '127.0.0.1', 'port': 5555, 'selectedChannel': 2}}
        handler = object.__new__(ScopeBridgeHandler)
        handler.bridge = self.bridge
        with patch('scope_bridge.RigolGenerator') as generator:
            generator.return_value.snapshot.return_value = {'identity': 'DG4102', 'channels': [{'channel': 1}, {'channel': 2}]}
            snapshot = handler.capture_generator_reader(command)()
            self.assertEqual(snapshot['status'], 'ok')
            self.assertEqual(snapshot['selectedChannel'], 2)
            generator.return_value.apply.assert_not_called()
            generator.return_value.set_output.assert_not_called()
            generator.return_value.close.assert_called_once()
        with patch('scope_bridge.RigolGenerator', side_effect=OSError('offline')):
            snapshot = handler.capture_generator_reader(command)()
        self.assertEqual(snapshot['status'], 'error')
        self.assertIn('offline', snapshot['error'])
        self.assertNotIn('channels', snapshot)
        with patch('scope_bridge.RigolGenerator') as generator:
            handler.capture_generator_reader({'generator': {'ip': 'bad'}})()
            generator.assert_not_called()
        self.assertTrue(self.bridge.generator_control_lock.acquire(blocking=False))
        self.bridge.generator_control_lock.release()

    def test_old_capture_page_is_rejected_before_instrument_access(self):
        with patch.object(RigolScope, 'capture_stopped') as capture:
            response = self.request({'type': 'capture-save', 'ip': '127.0.0.1'})
        self.assertEqual(response['state'], 'error')
        capture.assert_not_called()


    def test_supply_endpoint_and_access_key(self):
        result = {'settings': {'channel': 1, 'voltage': 3.3, 'current': 0.1}, 'mismatches': []}
        with patch.object(SiglentSupply, 'configure', return_value=result):
            response = self.request({'type': 'read', 'ip': '127.0.0.1', 'channel': 1}, path='/supply')
        self.assertEqual(response['type'], 'supply')
        self.assertEqual(response['settings'], result['settings'])
        stream, reader, status = self.connect(key='', path='/supply')
        try:
            self.assertIn('401', status)
        finally:
            reader.close()
            stream.close()

    def test_supply_endpoint_reports_bad_commands(self):
        for command in [None, [], {'type': 'read', 'ip': 'invalid'}]:
            with self.subTest(command=command):
                self.assertEqual(self.request(command, path='/supply')['state'], 'error')

    def test_busy_instruments_do_not_queue_late_writes(self):
        for path, lock, instrument in [
            ('/supply', self.bridge.supply_control_lock, SiglentSupply),
            ('/scope-control', self.bridge.scope_control_lock, RigolScope),
        ]:
            with self.subTest(path=path):
                lock.acquire()
                try:
                    with patch.object(instrument, 'configure') as configure:
                        response = self.request({'type': 'read', 'ip': '127.0.0.1', 'channel': 1}, path=path)
                    self.assertEqual(response['state'], 'error')
                    self.assertIn('busy', response['message'])
                    configure.assert_not_called()
                finally:
                    lock.release()

    def test_shutdown_endpoint_attempts_every_device_even_when_one_fails(self):
        command = {'type': 'shutdown', **{name: {'ip': '127.0.0.1'} for name in ('scope', 'generator', 'supply')}}
        def stop(_handler, name, config):
            return {'instrument': name, 'state': 'error' if name == 'generator' else 'ok'}
        with patch.object(ScopeBridgeHandler, 'shutdown_instrument', autospec=True, side_effect=stop) as stop:
            response = self.request(command, path='/instruments')
        self.assertEqual(response['state'], 'warning')
        self.assertEqual(stop.call_count, 3)
        self.assertEqual({item['instrument'] for item in response['results']}, {'generator', 'scope', 'supply'})
        stream, reader, status = self.connect(key='', path='/instruments')
        try:
            self.assertIn('401', status)
        finally:
            reader.close(); stream.close()

    def test_shutdown_generator_sends_off_to_both_before_querying(self):
        handler = object.__new__(ScopeBridgeHandler)
        handler.bridge = self.bridge
        connection = GeneratorConnection(b'RIGOL,DG4102,SIM,1\nOFF\nOFF\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            result = handler.shutdown_instrument('generator', {'ip': '127.0.0.1'})
        self.assertEqual(result['state'], 'ok')
        self.assertEqual(connection.commands, ['*IDN?', ':OUTPut1:STATe OFF\n:OUTPut2:STATe OFF', ':OUTPut1:STATe?', ':OUTPut2:STATe?'])
        self.assertFalse(any(' ON' in text for text in connection.commands))

    def test_shutdown_supply_ignores_track_mode_and_disables_timers_and_ch3(self):
        connection = ScpiConnection(b'SIGLENT,SPD3303X,SIM,1\n0x0008\n')
        with patch('scope_bridge.socket.create_connection', return_value=connection):
            result = SiglentSupply('127.0.0.1').outputs_off()
        self.assertTrue(result['timersOff'])
        self.assertTrue(result['ch3OffSent'])
        self.assertFalse(result['ch3Verified'])
        for text in ('TIMEr CH1,OFF', 'TIMEr CH2,OFF', 'OUTPut CH1,OFF', 'OUTPut CH2,OFF', 'OUTPut CH3,OFF'):
            self.assertIn(text, connection.commands)
        self.assertFalse(any(':VOLT' in text or ':CURR' in text for text in connection.commands))

    def test_shutdown_scope_is_stop_only_even_when_already_stopped(self):
        for before in ('RUN', 'STOP'):
            connection = ScpiConnection(f'RIGOL,MHO5054,SIM,1\n{before}\nSTOP\n5e7\n'.encode())
            handler = object.__new__(ScopeBridgeHandler); handler.bridge = self.bridge
            with patch('scope_bridge.socket.create_connection', return_value=connection):
                result = handler.shutdown_instrument('scope', {'ip': '127.0.0.1'})
            self.assertEqual(result['state'], 'ok')
            self.assertIn(':STOP', connection.commands)
            self.assertNotIn(':RUN', connection.commands)
            self.assertEqual([command for command in connection.commands if not command.endswith('?')], [':STOP'])
            self.assertEqual(result['acquisition']['sampleRate'], 50_000_000)


if __name__ == '__main__':
    unittest.main()
