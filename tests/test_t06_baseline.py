import csv
import json
import socketserver
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from instrument_simulator import GeneratorSimulator, Simulator
from scope_bridge import BridgeState, RigolGenerator, RigolScope
from asc_test.automation.t06_baseline import WaveformReadError, scope_timebase, serve_t06, signal_slopes, triangle_slope
from asc_test.analysis.t06_threshold import assess_threshold, rising_crossings
from asc_test.automation.threshold_encoding import LEGACY_THRESHOLD_ENCODING, THRESHOLD_ENCODING
from asc_test.automation.t06_batch import BatchStore
from asc_test.automation.t06_pruning import DEFAULT_PRUNING_POLICY


class T06ScopeSimulator(Simulator):
    def __init__(self):
        super().__init__()
        self.enabled_channels = [1, 2, 3, 4]
        self.trigger_status = 'STOP'
        self.trigger_sweep = 'SING'
        self.trigger = {
            ':TRIGGER:MODE': 'PULS',
            ':TRIGGER:EDGE:SOURCE': 'CHAN4',
            ':TRIGGER:EDGE:SLOPE': 'NEG',
            ':TRIGGER:EDGE:LEVEL': '1.1',
            ':TRIGGER:COUPLING': 'AC',
        }
        self.ignored_write = None
        self.max_depth = 100_000
        self.memory_depth = 10_000
        self.differential_vpp = 4.5
        self.frequency = 1000
        self.interval = 1e-7
        self.widened_interval = None
        self.timeline = []
        self.fail_run_number = None
        self.run_count = 0
        self.screenshot_timeouts = 0
        self.dynamic_sampling = False
        self.max_sample_rate = 2_000_000_000
        self.timebase_vernier = False
        self.sampling_interval_provider = None
        self.timebase_readback_provider = None
        self.probe_ratios = {1: 10, 2: 10, 3: 1, 4: 10}

    def execute(self, command, identity='scope'):
        upper = command.upper()
        key, _, value = upper.partition(' ')
        if key.startswith(':CHANNEL') and key.rstrip('?').endswith(':PROBE'):
            self.commands.append(command)
            channel = int(key.removeprefix(':CHANNEL').rstrip('?').removesuffix(':PROBE'))
            if key.endswith('?'):
                return str(self.probe_ratios[channel]), False
            if key != self.ignored_write:
                self.probe_ratios[channel] = int(value)
            return None, False
        if upper == ':TIMEBASE:VERNIER?':
            self.commands.append(command)
            return '1' if self.timebase_vernier else '0', False
        if upper.startswith(':TIMEBASE:VERNIER '):
            self.commands.append(command)
            self.timebase_vernier = value in ('ON', '1')
            return None, False
        if self.dynamic_sampling:
            self.interval = (self.sampling_interval_provider(self.timebase) if self.sampling_interval_provider else
                             max(1 / self.max_sample_rate, 25 * self.timebase / self.memory_depth))
        if key.rstrip('?') in self.trigger:
            self.commands.append(command)
            if key.endswith('?'):
                return self.trigger[key[:-1]], False
            if key != self.ignored_write:
                self.trigger[key] = value.replace('CHANNEL', 'CHAN').replace('POSITIVE', 'POS').replace('NEGATIVE', 'NEG')
            return None, False
        if key.startswith(':CHANNEL') and key.endswith(':DISPLAY'):
            self.commands.append(command)
            channel = int(key.removeprefix(':CHANNEL').removesuffix(':DISPLAY'))
            if key != self.ignored_write:
                if value != 'ON':
                    raise ValueError(f'Expected an ON display write, got {command}')
                self.enabled_channels = sorted(set(self.enabled_channels) | {channel})
            return None, False
        if upper == ':TRIGGER:SWEEP?':
            self.commands.append(command)
            return self.trigger_sweep, False
        if upper.startswith(':TRIGGER:SWEEP '):
            self.commands.append(command)
            self.trigger_sweep = upper.split(' ', 1)[1]
            return None, False
        if upper in (':RUN', ':STOP'):
            self.timeline.append(upper)
        if upper == ':RUN':
            self.run_count += 1
            if self.run_count == self.fail_run_number:
                self.commands.append(command)
                return None, False
        if upper == ':SINGLE' or upper.startswith(':MEASURE:ITEM? '):
            raise AssertionError(f'Unexpected SCPI command for continuous acquisition: {command}')
        if upper == ':DISPLAY:DATA? JPG':
            if self.trigger_status != 'STOP':
                raise AssertionError('T06 must stop acquisition before requesting a screenshot')
            self.timeline.append('screenshot')
            if self.screenshot_timeouts:
                self.screenshot_timeouts -= 1
                self.commands.append(command)
                return None, False
        if upper.startswith(':ACQUIRE:MDEPTH ') and int(command.split(' ', 1)[1]) > self.max_depth:
            self.commands.append(command)
            return None, False
        if upper == ':WAVEFORM:DATA?':
            if self.trigger_status != 'STOP':
                raise AssertionError('T06 must stop acquisition before requesting waveform data')
            self.timeline.append('export')
            channel = int(self.waveform['SOURCE'][-1])
            start, stop = int(self.waveform['START']), int(self.waveform['STOP'])
            self.commands.append((channel, start, stop))
            period_samples = round(1 / (self.interval * self.frequency))
            pulse_phases = (0.13, 0.25, 0.37) if channel == 3 else (0.62, 0.74, 0.86)
            pulse_starts = [round(period_samples * phase) for phase in pulse_phases]

            def voltage(index):
                phase = (index * self.frequency * self.interval) % 1
                triangle = 1 - 4 * abs(phase - 0.5)
                if channel <= 2:
                    return 2.7 + (3 - 2 * channel) * triangle * self.differential_vpp / 4
                if self.fault == 'no-pulses':
                    return 0
                return 3.3 if any(0 <= index % period_samples - start < 10 for start in pulse_starts) else 0

            return ','.join(f'{voltage(i):.9E}' for i in range(start - 1, stop)).encode(), False
        response, close = super().execute(command, identity)
        if upper.startswith(':TIMEBASE:MAIN:SCALE ') and self.timebase_readback_provider:
            self.timebase = self.timebase_readback_provider(self.timebase)
        if self.dynamic_sampling:
            self.interval = (self.sampling_interval_provider(self.timebase) if self.sampling_interval_provider else
                             max(1 / self.max_sample_rate, 25 * self.timebase / self.memory_depth))
        if upper.startswith(':TIMEBASE:MAIN:SCALE ') and self.timebase >= 0.0005 and self.widened_interval:
            self.interval = self.widened_interval
        if upper == ':ACQUIRE:SRATE?':
            response = str(1 / self.interval)
        elif upper == ':WAVEFORM:PREAMBLE?':
            response = response.replace(',1e-6,-4e-6,', f',{self.interval},-0.005,')
        return response, close


class ScriptedClient:
    def __init__(self, commands, timeline=None):
        self.commands = iter(commands)
        self.messages = []
        self.connection = self
        self.timeline = timeline

    def read_frame(self):
        command = next(self.commands, None)
        if self.timeline is not None and command and command['type'] == 'capture':
            self.timeline.append(('threshold', command['code']))
        return (1, json.dumps(command).encode()) if command else (8, b'')

    def send_json(self, message):
        self.messages.append(message)
        if self.timeline is not None and message['state'] == 'saved':
            self.timeline.append('saved')

    def settimeout(self, _seconds):
        pass

    def close(self):
        pass


class T06BaselineTests(unittest.TestCase):
    def instrument(self, execute):
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    for line in self.rfile:
                        response = execute(line.decode('ascii').strip())
                        if isinstance(response, str):
                            self.wfile.write(response.encode('ascii') + b'\n')
                        elif isinstance(response, bytes):
                            length = str(len(response)).encode('ascii')
                            self.wfile.write(b'#' + str(len(length)).encode('ascii') + length + response + b'\n')
                except ConnectionResetError:
                    # The screenshot reader closes its connection after the binary block.
                    return

        server = socketserver.ThreadingTCPServer(('127.0.0.1', 0), Handler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return {'ip': '127.0.0.1', 'port': server.server_address[1]}

    def capture(self, root, steps, terminal, amplitude=4.5, settings=None, configuration=None,
                sample_interval=1e-7, widened_interval=None, max_depth=100_000,
                fault='', enabled_channels=None, ignored_write=None, trigger=None, fail_run_number=None,
                memory_depth=100_000, screenshot_timeouts=0, last_code=1, power_readback=0xb6db,
                protocol=None, start_code=0, encoding=None, sampling_policy=None,
                dynamic_sampling=False, max_sample_rate=2_000_000_000, sampling_interval_provider=None,
                batch_mode=False, batch_pruning_policy=None, campaign_job_index=None, batch_profile=None,
                timebase_readback_provider=None, chip_channel=1):
        scope = T06ScopeSimulator()
        scope.differential_vpp = amplitude
        scope.interval = sample_interval
        scope.widened_interval = widened_interval
        scope.max_depth = max_depth
        scope.fault = fault
        scope.ignored_write = ignored_write
        scope.fail_run_number = fail_run_number
        scope.screenshot_timeouts = screenshot_timeouts
        scope.dynamic_sampling = dynamic_sampling
        scope.max_sample_rate = max_sample_rate
        scope.sampling_interval_provider = sampling_interval_provider
        scope.timebase_readback_provider = timebase_readback_provider
        if enabled_channels is not None:
            scope.enabled_channels = enabled_channels
        generator = GeneratorSimulator()
        scope_address = self.instrument(lambda command: scope.execute(command)[0])
        generator_address = self.instrument(generator.execute)
        bridge = BridgeState('127.0.0.1', scope_address['port'], 1000, [], '', root)
        initial = {'ch1Ctrl': 0x010d, 'glbCtrl0': 0x040c, 'glbCtrl1': 0}
        if chip_channel != 1:
            initial['chipChannel'] = chip_channel
        if settings is None:
            settings = {'gainCode': 3, 'vrhMode': 0, 'frequencyHz': 1000, 'amplitudeVpp': 4.5}
        scope_settings = {**scope_address, 'channels': [
            {'channel': 1, 'scaleVolts': 0.5, 'offsetVolts': -2.7},
            {'channel': 2, 'scaleVolts': 1.0, 'offsetVolts': -2.8},
            {'channel': 3, 'scaleVolts': 2.0, 'offsetVolts': -1.5},
            {'channel': 4, 'scaleVolts': 2.0, 'offsetVolts': 0},
        ], 'trigger': trigger or {'sourceChannel': 1, 'slope': 'rising', 'levelVolts': None}}
        if memory_depth is not None:
            scope_settings['memoryDepth'] = memory_depth
        start = {'type': 'start', 'protocol': 7, 'startCode': 0, 'endCode': last_code, 'chip': initial,
                 'settings': settings, 'scope': scope_settings,
                 'generator': {**generator_address, 'channel': 1, 'load': 'INF'}}
        if chip_channel != 1:
            start['chipChannel'] = chip_channel
        scope.frequency = settings['frequencyHz']
        chip = {**initial, 'ch1Ctrl': 0x0101 | (settings['gainCode'] << 2),
                'glbCtrl0': 0x040c | (settings['vrhMode'] << 11)}
        if 'powerLevels' in settings:
            initial['pwCtrl'] = power_readback
            chip['pwCtrl'] = (power_readback & 0x8000) | sum(
                settings['powerLevels'][key] << shift for key, shift in
                {'pwrCtl': 0, 'ampIn': 3, 'pga': 6, 'sampAmp': 9, 'comp': 12}.items())
            start['protocol'] = 9
        if protocol is not None:
            start['protocol'] = protocol
        start['startCode'] = start_code
        if encoding is not None:
            start['thresholdEncoding'] = encoding
        if sampling_policy is not None:
            start['samplingPolicy'] = sampling_policy
        if batch_mode:
            store = BatchStore(root)
            campaign_extra = ({'baseVrhModes': [0], 'campaign': {'supply':
                {'ip': '127.0.0.1', 'port': 5025, 'channel': 2, 'rail': 'board-input', 'confirmed': True}}}
                if campaign_job_index is not None else {})
            _, created = store.command({'type': 'create', 'protocol': 1, 'chip': initial,
                'gainCodes': list(range(16 if batch_profile else 8)), 'scope': scope_settings, 'generator': start['generator'],
                'includeZero': False, **({'pruningPolicy': batch_pruning_policy} if batch_pruning_policy else {}),
                **({'profile': batch_profile} if batch_profile else {}),
                **campaign_extra})
            self.batch = created['batch']
            self.batch_context = {'batchId': self.batch['id'],
                'jobId': f'job_{(campaign_job_index or 0) + 1:03d}'}
            supply_class = None
            if campaign_job_index is not None:
                batch_path, batch_manifest = store.load(self.batch['id'])
                for previous in batch_manifest['jobs'][:campaign_job_index]:
                    previous['status'] = 'complete'
                if campaign_job_index >= 5:
                    batch_manifest['cooldown'] = {'afterCompletedJobs': campaign_job_index // 5 * 5,
                        'state': 'complete', 'startedAtUnixSeconds': 1000, 'readyAtUnixSeconds': 1120}
                planned = batch_manifest['jobs'][campaign_job_index]
                voltage = planned.get('supplyAction', {}).get('voltageVolts') or 4.78
                supply_settings = {'channel': 2, 'voltage': voltage, 'current': .3, 'output': True}
                batch_manifest['initialSupply'] = {'settings': {**supply_settings, 'voltage': 4.78}}
                planned['supplyReadback'] = {'settings': supply_settings, 'targetVoltage': voltage}
                store.save(batch_path, batch_manifest)
                self.supply_reads = []
                owner = self
                class FakeSupply:
                    def __init__(self, *_address): pass
                    def configure(self, command):
                        owner.supply_reads.append(command)
                        return {'identity': 'SIGLENT,SPD3303X,SIM,1', 'settings': dict(supply_settings), 'mismatches': [],
                            'measurement': {'channel': supply_settings['channel'],
                                'measuredVoltageVolts': supply_settings['voltage'] - .02,
                                'measuredCurrentAmps': .12, 'outputEnabled': supply_settings['output'],
                                'measuredAt': '2026-11-27T00:00:00+00:00',
                                'source': 'SPD3303X measurement query', 'readbackKind': 'measured-output'}}
                supply_class = FakeSupply
            store.command({'type': 'reserve-job', 'protocol': 1, **self.batch_context, 'chip': initial,
                           'referenceAcknowledged': True})
            start['batchContext'] = self.batch_context
        commands = [start, {'type': 'configure-chip', **(chip if configuration is None else configuration)}]
        commands.extend({'type': 'capture', 'code': code, **chip,
                         'ch1Ctrl': (code << 8) | (chip['ch1Ctrl'] & 0xff)} for code in steps)
        client = ScriptedClient([*commands, terminal], timeline=scope.timeline)
        clock = SimpleNamespace(time=time.time, monotonic=time.monotonic,
                                sleep=lambda seconds: scope.timeline.append(seconds))
        with patch('asc_test.automation.t06_baseline.time', clock):
            serve_t06(client, bridge, RigolScope, RigolGenerator, 'test-build',
                      supply_class=supply_class if batch_mode else None)
        self.assertFalse(bridge.scope_control_lock.locked())
        self.assertFalse(bridge.generator_control_lock.locked())
        path, = root.glob(f'*_T06_CH{chip_channel}_baseline')
        self.assertRegex(path.name, rf'^\d{{8}}_\d{{6}}_\d{{6}}_T06_CH{chip_channel}_baseline$')
        self.timeline = scope.timeline
        self.final_scope_status = scope.trigger_status
        self.bridge = bridge
        return path, client.messages, scope.commands, generator.commands

    def resume_request(self, commands, scope_class=RigolScope, generator_class=RigolGenerator):
        client = ScriptedClient(commands)
        clock = SimpleNamespace(time=time.time, monotonic=time.monotonic, sleep=lambda _: None)
        with patch('asc_test.automation.t06_baseline.time', clock):
            serve_t06(client, self.bridge, scope_class, generator_class, 'resume-build')
        self.assertFalse(self.bridge.scope_control_lock.locked())
        self.assertFalse(self.bridge.generator_control_lock.locked())
        return [message for message in client.messages if message['state'] != 'capture-progress']

    def test_power_levels_are_saved_and_restored_on_resume(self):
        levels = {'pwrCtl': 0, 'ampIn': 2, 'pga': 4, 'sampAmp': 6, 'comp': 7}
        settings = {'gainCode': 3, 'vrhMode': 0, 'frequencyHz': 1000, 'amplitudeVpp': 3,
                    'powerLevels': levels}
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, _, _ = self.capture(Path(tmp), [0], {'type': 'abort'},
                                                  amplitude=3, settings=settings)
            self.assertEqual(messages[-1]['state'], 'aborted', messages)
            manifest = json.loads((path / 'run.json').read_text())
            power = manifest['powerControl']
            self.assertEqual(power['levels'], levels)
            self.assertEqual(power['readback'] & 0x8000, 0x8000)
            self.assertEqual(power['percentages'], {'pwrCtl': 25, 'ampIn': 75, 'pga': 125, 'sampAmp': 175, 'comp': 200})
            first = path / manifest['captures'][0]['folder'] / 'capture.json'
            self.assertEqual(json.loads(first.read_text())['powerControl'], power)
            before = first.read_bytes()
            chip = manifest['configuredChip']
            current = {**chip, 'pwCtrl': 0xb6db}
            drifted = self.resume_request([
                {'type': 'start', 'protocol': 8, 'resumeRun': path.name, 'chip': current},
                {'type': 'configure-chip', **chip},
                {'type': 'capture', 'code': 1, **chip, 'ch1Ctrl': 0x010d, 'pwCtrl': chip['pwCtrl'] ^ 1},
            ])
            self.assertEqual(drifted[-1]['state'], 'error')
            self.assertEqual(drifted[-1]['completed'], 1)
            self.assertFalse((path / 'code_01_0016mV').exists())
            messages = self.resume_request([
                {'type': 'start', 'protocol': 8, 'resumeRun': path.name, 'chip': current},
                {'type': 'configure-chip', **chip},
                {'type': 'capture', 'code': 1, **chip, 'ch1Ctrl': 0x010d},
                {'type': 'finish'},
            ])
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            self.assertTrue(next(m for m in messages if m['state'] == 'ready')['powerControlSupported'])
            self.assertEqual(first.read_bytes(), before)
            self.assertEqual(json.loads((path / 'code_01_0016mV' / 'capture.json').read_text())['powerControl'], power)

    def test_power_mismatch_is_rejected_before_generator_output(self):
        settings = {'gainCode': 3, 'vrhMode': 0, 'frequencyHz': 1000, 'amplitudeVpp': 3,
                    'powerLevels': dict.fromkeys(('pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp'), 7)}
        with tempfile.TemporaryDirectory() as tmp:
            _, messages, _, generator = self.capture(Path(tmp), [], {'type': 'finish'}, amplitude=3, settings=settings,
                configuration={'ch1Ctrl': 0x010d, 'glbCtrl0': 0x040c, 'glbCtrl1': 0, 'pwCtrl': 0xb6db})
            self.assertEqual(messages[-1]['state'], 'error')
            self.assertIn('power readback', messages[-1]['message'])
            self.assertNotIn(':OUTPut1:STATe ON', generator)

    def test_resume_reuses_run_and_archives_incomplete_threshold_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, generator = self.capture(Path(tmp), [0], {'type': 'abort'},
                                                             memory_depth=1_000_000)
            self.assertEqual(messages[-1]['state'], 'aborted')
            manifest_path = path / 'run.json'
            original = json.loads(manifest_path.read_text(encoding='utf-8'))
            saved = path / original['captures'][0]['folder']
            original_files = {file.name: file.read_bytes() for file in saved.iterdir()}
            incomplete = path / 'code_01_0016mV'
            incomplete.mkdir()
            partial = b'time_s,voltage_V\r\n0,0\r\n'
            (incomplete / 'CH1.csv').write_bytes(partial)

            scope_before, generator_before = len(scope), len(generator)
            info, = self.resume_request([{'type': 'resume-info', 'protocol': 8}])
            self.assertEqual(info['state'], 'resume-info')
            self.assertEqual(Path(info['savedPath']), path)
            self.assertEqual((info['completed'], info['total'], info['firstCode'], info['lastCode'], info['nextCode']),
                             (1, 2, 0, 1, 1))
            self.assertEqual(info['scope'], original['scope'])
            self.assertEqual(info['generator'], original['generator'])
            self.assertEqual(info['initialChip'], original['initialChip'])
            self.assertEqual(info['settings']['amplitudeVpp'], 4.5)
            self.assertEqual((len(scope), len(generator)), (scope_before, generator_before))

            chip = original['configuredChip']
            capture_chip = {**chip, 'ch1Ctrl': (1 << 8) | (chip['ch1Ctrl'] & 0xff)}
            commands = [
                {'type': 'start', 'protocol': 8, 'resumeRun': path.name, 'chip': chip},
                {'type': 'configure-chip', **chip},
                {'type': 'capture', 'code': 1, **capture_chip},
                {'type': 'finish'},
            ]
            with patch.object(RigolScope, 'capture_stopped', side_effect=ConnectionError('simulated transfer loss')):
                retry = self.resume_request(commands)
            self.assertEqual((retry[-1]['state'], retry[-1]['completed']), ('error', 1), retry)
            self.assertIn('simulated transfer loss', retry[-1]['message'])
            second_partial = b'time_s,voltage_V\r\n0,1\r\n'
            (incomplete / 'CH1.csv').write_bytes(second_partial)
            info, = self.resume_request([{'type': 'resume-info', 'protocol': 8}])
            self.assertEqual((info['completed'], info['nextCode']), (1, 1))

            messages = self.resume_request(commands)
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            self.assertEqual([(message['code'], message['completed']) for message in messages
                              if message['state'] == 'saved'], [(1, 2)])
            self.assertEqual(list(Path(tmp).iterdir()), [path])
            self.assertFalse((path / 'INCOMPLETE.txt').exists())
            latest = json.loads(manifest_path.read_text(encoding='utf-8'))
            self.assertEqual(latest['captures'][0], original['captures'][0])
            self.assertEqual({file.name: file.read_bytes() for file in saved.iterdir()}, original_files)
            self.assertEqual(latest['requestedScopeMemoryDepth'], 1_000_000)
            self.assertEqual(latest['scopeMemoryDepth'], 100_000)
            self.assertEqual(latest['scopeTimebaseSeconds'], original['scopeTimebaseSeconds'])
            self.assertEqual(latest['settings'], original['settings'])
            archives = path / 'retry_attempts'
            self.assertEqual((archives / 'code_01_0016mV_attempt_01' / 'CH1.csv').read_bytes(), partial)
            self.assertEqual((archives / 'code_01_0016mV_attempt_02' / 'CH1.csv').read_bytes(), second_partial)
            self.assertEqual(len(list(incomplete.glob('CH*.csv'))), 4)
            self.assertTrue((incomplete / 'assessment.json').is_file())

    def test_resume_recovers_capture_committed_before_run_manifest_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, _, _ = self.capture(Path(tmp), [0, 1], {'type': 'abort'}, last_code=2)
            self.assertEqual(messages[-1]['state'], 'aborted')
            manifest_path = path / 'run.json'
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            recovered = manifest['captures'].pop()
            capture_metadata = path / recovered['folder'] / 'capture.json'
            before = capture_metadata.read_bytes()
            manifest_path.write_text(json.dumps(manifest), encoding='utf-8')

            info, = self.resume_request([{'type': 'resume-info', 'protocol': 8}])
            self.assertEqual((info['state'], info['completed'], info['nextCode']), ('resume-info', 2, 2), info)
            chip = manifest['configuredChip']
            capture_chip = {**chip, 'ch1Ctrl': (2 << 8) | (chip['ch1Ctrl'] & 0xff)}
            messages = self.resume_request([
                {'type': 'start', 'protocol': 8, 'resumeRun': path.name, 'chip': chip},
                {'type': 'configure-chip', **chip},
                {'type': 'capture', 'code': 2, **capture_chip},
                {'type': 'finish'},
            ])
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            self.assertEqual([message['code'] for message in messages if message['state'] == 'saved'], [2])
            self.assertEqual(capture_metadata.read_bytes(), before)
            latest = json.loads(manifest_path.read_text(encoding='utf-8'))
            self.assertEqual([entry['code'] for entry in latest['captures']], [0, 1, 2])
            self.assertEqual(latest['captures'][1]['folder'], recovered['folder'])

    def test_resume_rejects_changed_fixed_register_before_instrument_setup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _, _, _ = self.capture(Path(tmp), [0], {'type': 'abort'})
            manifest_path = path / 'run.json'
            before = manifest_path.read_bytes()
            chip = json.loads(before)['configuredChip']
            changed = {**chip, 'glbCtrl1': chip['glbCtrl1'] ^ 1}

            def unexpected_instrument(*args):
                self.fail(f'Resume created an instrument connection before checking registers: {args}')

            error, = self.resume_request([
                {'type': 'start', 'protocol': 8, 'resumeRun': path.name, 'chip': changed},
            ], unexpected_instrument, unexpected_instrument)
            self.assertEqual(error['state'], 'error')
            self.assertRegex(error['message'].lower(), r'register|chip|settings')
            self.assertEqual(manifest_path.read_bytes(), before)

    def test_resume_finalizes_all_saved_thresholds_without_instrument_setup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, _, _ = self.capture(Path(tmp), [0, 1], {'type': 'abort'})
            self.assertEqual(messages[-1]['state'], 'aborted')
            manifest_path = path / 'run.json'
            original = json.loads(manifest_path.read_text(encoding='utf-8'))
            original_thresholds = original['captures']
            prior_chip = original['configuredChip']
            chip = {**prior_chip, 'ch1Ctrl': (1 << 8) | (prior_chip['ch1Ctrl'] & 0xff)}

            def unexpected_instrument(*args):
                self.fail(f'Finalizing an already saved sweep created an instrument connection: {args}')

            messages = self.resume_request([
                {'type': 'start', 'protocol': 8, 'resumeRun': path.name, 'chip': chip},
                {'type': 'finish'},
            ], unexpected_instrument, unexpected_instrument)
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            self.assertEqual(messages[-1]['completed'], 2)
            self.assertFalse((path / 'INCOMPLETE.txt').exists())
            latest = json.loads(manifest_path.read_text(encoding='utf-8'))
            self.assertEqual(latest['captures'], original_thresholds)

    def test_new_encoding_records_raw_codes_and_nominal_labels_and_resumes(self):
        settings = {'gainCode': 3, 'vrhMode': 0, 'frequencyHz': 1000, 'amplitudeVpp': 3,
                    'powerLevels': dict.fromkeys(('pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp'), 3)}
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, _, _ = self.capture(Path(tmp), [1], {'type': 'abort'}, amplitude=3,
                settings=settings, protocol=10, start_code=1, last_code=2, encoding=THRESHOLD_ENCODING)
            self.assertEqual(messages[-1]['state'], 'aborted', messages)
            manifest = json.loads((path / 'run.json').read_text())
            self.assertEqual(manifest['schemaVersion'], 6)
            self.assertEqual(manifest['thresholdEncoding'], THRESHOLD_ENCODING)
            self.assertEqual(manifest['captures'][0]['thresholdMillivolts'], 8)
            self.assertEqual(manifest['captures'][0]['folder'], 'code_01_0008mV')
            first = path / 'code_01_0008mV' / 'capture.json'
            before = first.read_bytes()
            record = json.loads(before)
            self.assertEqual(record['chip']['ch1Ctrl'] >> 8, 1)
            self.assertEqual(record['thresholdEncoding'], THRESHOLD_ENCODING)
            assessment = json.loads((first.parent / 'assessment.json').read_text())
            self.assertEqual(assessment['nominalThresholdMillivolts'], 8)
            info, = self.resume_request([{'type': 'resume-info', 'protocol': 8}])
            self.assertEqual((info['thresholdEncoding'], info['nextCode']), (THRESHOLD_ENCODING, 2))
            chip = manifest['configuredChip']
            messages = self.resume_request([
                {'type': 'start', 'protocol': 8, 'resumeRun': path.name, 'chip': chip},
                {'type': 'configure-chip', **chip},
                {'type': 'capture', 'code': 2, **chip, 'ch1Ctrl': 0x020d},
                {'type': 'finish'},
            ])
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            self.assertEqual(first.read_bytes(), before)
            second = json.loads((path / 'code_02_0016mV' / 'capture.json').read_text())
            self.assertEqual(second['thresholdMillivolts'], 16)
            self.assertEqual(second['chip']['ch1Ctrl'] >> 8, 2)

    def sampling_capture(self, root, frequency, steps=(1,), **kwargs):
        settings = {'gainCode': 3, 'vrhMode': 0, 'frequencyHz': frequency, 'amplitudeVpp': 3,
                    'powerLevels': dict.fromkeys(('pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp'), 3)}
        return self.capture(root, steps, {'type': 'finish'}, amplitude=3, settings=settings,
            protocol=11, start_code=1, last_code=steps[-1], encoding=THRESHOLD_ENCODING,
            sampling_policy='two-cycles-target-points-v1', dynamic_sampling=True, **kwargs)

    def test_dynamic_sampling_matches_one_hundred_thousand_points_per_cycle_pair_at_frequencies(self):
        for frequency in (1000, 7700):
            with self.subTest(frequency=frequency), tempfile.TemporaryDirectory() as tmp:
                path, messages, scope, _ = self.sampling_capture(Path(tmp), frequency)
                self.assertEqual(messages[-1]['state'], 'complete', messages)
                manifest = json.loads((path / 'run.json').read_text())
                self.assertEqual(manifest['samplingPolicy'], 'two-cycles-target-points-v1')
                window = manifest['captures'][0]['window']
                self.assertTrue(window['pointTargetMet'])
                self.assertFalse(window['interpolation'])
                self.assertEqual(window['pointsPerChannel'], 100000)
                self.assertAlmostEqual(window['sampleRateSaPerSecond'], 50000 * frequency, delta=frequency * .01)
                self.assertIn(':TIMebase:VERNier ON', scope)
                self.assertTrue(any(m.get('phase') == 'adjusting-sampling' for m in messages))
                self.assertFalse(any(isinstance(cmd, str) and cmd.upper().startswith(':ACQUIRE:SRATE ') for cmd in scope))
                folder = path / 'code_01_0008mV'
                with (folder / 'CH1.csv').open() as stream:
                    self.assertEqual(sum(1 for _line in stream), 100001)

    def test_high_frequency_saves_maximum_real_samples_and_marks_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.sampling_capture(Path(tmp), 100000)
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            window = json.loads((path / 'run.json').read_text())['captures'][0]['window']
            self.assertEqual(window['pointsPerChannel'], 40000)
            self.assertEqual(window['rawPointsPerChannel'], 100000)
            self.assertFalse(window['pointTargetMet'])
            self.assertTrue(window['hardwareLimited'])
            self.assertFalse(window['interpolation'])
            self.assertAlmostEqual(window['sampleRateSaPerSecond'], 2e9, delta=1)
            self.assertEqual(scope.count(':STOP'), 1)
            with (path / 'code_01_0008mV' / 'CH1.csv').open() as stream:
                self.assertEqual(sum(1 for _line in stream), 40001)

    def test_discrete_rate_limit_saves_real_two_cycles_after_bounded_feedback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.sampling_capture(Path(tmp), 10000, max_sample_rate=300e6)
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            window = json.loads((path / 'run.json').read_text())['captures'][0]['window']
            self.assertEqual(window['pointsPerChannel'], 60000)
            self.assertFalse(window['pointTargetMet'])
            self.assertTrue(window['scopeRateLimited'])
            self.assertLessEqual(scope.count(':STOP'), 4)
            self.assertTrue(any(m.get('phase') == 'sampling-limited' for m in messages))

    def test_rejected_fine_timebase_restores_verified_setting_and_saves_fresh_two_cycles(self):
        with tempfile.TemporaryDirectory() as tmp, patch('asc_test.automation.t06_baseline.scope_timebase', return_value=640e-6):
            path, messages, scope, _ = self.sampling_capture(Path(tmp), 250, steps=(1, 2),
                sampling_interval_provider=lambda _scale: 1e-7,
                timebase_readback_provider=lambda requested: 500e-6 if requested == 512e-6 else requested)
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            manifest = json.loads((path / 'run.json').read_text())
            self.assertEqual(manifest['scopeTimebaseSeconds'], 640e-6)
            self.assertEqual(manifest['scopeReadback']['timebaseSeconds'], 640e-6)
            writes = [(i, float(command.split()[1])) for i, command in enumerate(scope)
                      if isinstance(command, str) and command.upper().startswith(':TIMEBASE:MAIN:SCALE ')]
            self.assertEqual([scale for _, scale in writes], [640e-6, 512e-6, 640e-6])
            restored_at = writes[-1][0]
            first_export = next(i for i, command in enumerate(scope) if isinstance(command, tuple))
            controls = [command.upper() for command in scope[restored_at:first_export]
                        if command.upper() in (':TIMEBASE:MAIN:SCALE?', ':RUN', ':STOP')]
            self.assertEqual(controls[:3], [':TIMEBASE:MAIN:SCALE?', ':RUN', ':STOP'])
            self.assertEqual([capture['code'] for capture in manifest['captures']], [1, 2])
            diagnostics = json.loads((path / 'code_01_0008mV' / 'sampling_check.json').read_text())
            failure = diagnostics['checks'][0]['timebaseAdjustmentFailure']
            self.assertAlmostEqual(failure['requestedTimebaseSeconds'], 512e-6)
            self.assertEqual(failure['restoredTimebaseSeconds'], 640e-6)
            self.assertIn('read 0.0005', failure['message'])
            for capture in manifest['captures']:
                window = capture['window']
                self.assertEqual(window['pointsPerChannel'], 80000)
                self.assertEqual(window['targetPointsPerChannel'], 100000)
                self.assertEqual(window['actualSavedCycles'], 2)
                self.assertFalse(window['interpolation'])
                self.assertFalse(window['pointTargetMet'])
                self.assertTrue(window['scopeRateLimited'])
                folder = path / capture['folder']
                for channel in range(1, 5):
                    with (folder / f'CH{channel}.csv').open() as stream:
                        self.assertEqual(sum(1 for _line in stream), 80001)
            sampling = json.loads((path / manifest['captures'][0]['folder'] / 'sampling_check.json').read_text())
            self.assertFalse(sampling['pointTargetMet'])
            failure = sampling['checks'][0]['timebaseAdjustmentFailure']
            self.assertEqual(failure['requestedTimebaseSeconds'], 512e-6)
            self.assertEqual(failure['restoredTimebaseSeconds'], 640e-6)
            self.assertIn('read 0.0005', failure['message'])

    def test_rejected_fine_timebase_requires_successful_restore_and_two_raw_periods(self):
        for fail_restore in (True, False):
            with self.subTest(fail_restore=fail_restore), tempfile.TemporaryDirectory() as tmp, \
                    patch('asc_test.automation.t06_baseline.scope_timebase', return_value=640e-6):
                probe_rejected = False

                def readback(requested):
                    nonlocal probe_rejected
                    if requested == 512e-6:
                        probe_rejected = True
                        return 500e-6
                    return 500e-6 if fail_restore and probe_rejected else requested

                path, messages, scope, _ = self.sampling_capture(Path(tmp), 250,
                    sampling_interval_provider=lambda _scale: 5e-8 if probe_rejected else 1e-7,
                    timebase_readback_provider=readback)
                self.assertTrue(probe_rejected)
                manifest = json.loads((path / 'run.json').read_text())
                self.assertEqual(manifest['status'], 'failed', messages)
                self.assertEqual(manifest['captures'], [])
                writes = [float(command.split()[1]) for command in scope if isinstance(command, str)
                          and command.upper().startswith(':TIMEBASE:MAIN:SCALE ')]
                self.assertEqual(writes, [640e-6, 512e-6, 640e-6])
                self.assertEqual(scope.count(':STOP'), 1 if fail_restore else 2)
                self.assertFalse(any(isinstance(command, tuple) for command in scope))
                self.assertFalse(list(path.glob('code_*/capture.json')))

    def test_rate_quantization_restores_best_valid_record_instead_of_aborting(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.sampling_capture(Path(tmp), 1000,
                sampling_interval_provider=lambda scale: 1 / (40e6 if scale >= 180e-6 else 60e6))
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            manifest = json.loads((path / 'run.json').read_text())
            window = manifest['captures'][0]['window']
            self.assertEqual(window['pointsPerChannel'], 80000)
            self.assertEqual(scope.count(':STOP'), 5)
            self.assertTrue(window['scopeRateLimited'])
            self.assertEqual(manifest['scopeReadback']['timebaseSeconds'], manifest['scopeTimebaseSeconds'])

    def test_analysis_exception_saves_raw_screenshot_and_proceeds_to_next_threshold(self):
        with tempfile.TemporaryDirectory() as tmp, patch('asc_test.automation.t06_baseline.assess_threshold', side_effect=ValueError('analysis fault')):
            path, messages, _, _ = self.capture(Path(tmp), [0, 1], {'type': 'finish'})
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            manifest = json.loads((path / 'run.json').read_text())
            self.assertEqual(len(manifest['captures']), 2)
            for entry in manifest['captures']:
                folder = path / entry['folder']
                self.assertEqual(len(list(folder.glob('CH*.csv'))), 4)
                self.assertTrue((folder / 'scope.jpg').is_file())
                assessment = json.loads((folder / 'assessment.json').read_text())
                self.assertEqual(assessment['status'], 'error')
                self.assertEqual(assessment['error'], 'analysis fault')
                self.assertTrue(assessment['rawDataPreserved'])

    def test_unversioned_historical_resume_keeps_old_codes_and_capture_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _, _, _ = self.capture(Path(tmp), [0], {'type': 'abort'})
            manifest_path = path / 'run.json'
            manifest = json.loads(manifest_path.read_text())
            manifest.pop('thresholdEncoding')
            manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
            first = path / 'code_00_0008mV' / 'capture.json'
            record = json.loads(first.read_text())
            record.pop('thresholdEncoding')
            first.write_text(json.dumps(record), encoding='utf-8')
            before = first.read_bytes()
            info, = self.resume_request([{'type': 'resume-info', 'protocol': 8}])
            self.assertEqual(info['thresholdEncoding'], LEGACY_THRESHOLD_ENCODING)
            chip = manifest['configuredChip']
            messages = self.resume_request([
                {'type': 'start', 'protocol': 8, 'resumeRun': path.name, 'chip': chip},
                {'type': 'configure-chip', **chip},
                {'type': 'capture', 'code': 1, **chip, 'ch1Ctrl': 0x010d},
                {'type': 'finish'},
            ])
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            self.assertEqual(first.read_bytes(), before)
            second = json.loads((path / 'code_01_0016mV' / 'capture.json').read_text())
            self.assertEqual(second['thresholdEncoding'], LEGACY_THRESHOLD_ENCODING)
            self.assertEqual(second['chip']['ch1Ctrl'] >> 8, 1)

    def test_new_encoding_rejects_zero_code_and_mismatched_protocol_before_instruments(self):
        def unexpected_instrument(*_args):
            self.fail('Invalid threshold encoding must be rejected before connecting to instruments')

        for protocol, encoding, first in ((10, THRESHOLD_ENCODING, 0),
                                          (10, LEGACY_THRESHOLD_ENCODING, 1),
                                          (9, THRESHOLD_ENCODING, 1)):
            with self.subTest(protocol=protocol, encoding=encoding, first=first), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                bridge = BridgeState('127.0.0.1', 5025, 1000, [], '', root)
                client = ScriptedClient([{'type': 'start', 'protocol': protocol,
                    'thresholdEncoding': encoding, 'startCode': first, 'endCode': 255}])
                serve_t06(client, bridge, unexpected_instrument, unexpected_instrument, 'test-build')
                self.assertEqual(client.messages[-1]['state'], 'error')
                self.assertFalse(list(root.iterdir()))

    def test_new_encoding_reacquisition_archives_the_correct_folder(self):
        original = RigolScope.capture_stopped
        attempts = 0

        def fail_then_succeed(scope, **kwargs):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                self.fail_partial_waveform(kwargs['emit'], kwargs['point_window'])
            return original(scope, **kwargs)

        settings = {'gainCode': 3, 'vrhMode': 0, 'frequencyHz': 1000, 'amplitudeVpp': 3,
                    'powerLevels': dict.fromkeys(('pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp'), 3)}
        with tempfile.TemporaryDirectory() as tmp, patch.object(RigolScope, 'capture_stopped', fail_then_succeed):
            path, messages, _, _ = self.capture(Path(tmp), [1], {'type': 'finish'}, amplitude=3,
                settings=settings, protocol=10, start_code=1, last_code=1, encoding=THRESHOLD_ENCODING)
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            self.assertEqual(attempts, 2)
            self.assertTrue((path / 'retry_attempts' / 'code_01_0008mV_attempt_01' / 'CH1.csv').is_file())
            self.assertTrue((path / 'code_01_0008mV' / 'capture.json').is_file())

    def test_batch_child_uses_saved_job_preserves_power_and_links_resume(self):
        settings = {'gainCode': 0, 'vrhMode': 0, 'frequencyHz': 1000, 'amplitudeVpp': 1,
                    'powerLevels': dict.fromkeys(('pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp'), 3)}
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, generator = self.capture(Path(tmp), [1], {'type': 'abort'}, amplitude=1,
                settings=settings, protocol=12, start_code=1, last_code=255, encoding=THRESHOLD_ENCODING,
                sampling_policy='two-cycles-target-points-v1', dynamic_sampling=True, batch_mode=True)
            self.assertEqual(messages[-1]['state'], 'aborted', messages)
            manifest = json.loads((path / 'run.json').read_text())
            self.assertEqual(manifest['batchContext'], self.batch_context)
            self.assertEqual(manifest['fixedPowerPolicy'], 'read-only-abort-on-change')
            self.assertEqual(manifest['initialChip']['pwCtrl'], 0xb6db)
            store = BatchStore(Path(tmp))
            _, state = store.command({'type': 'status', 'protocol': 1, 'batchId': self.batch['id']})
            job = state['batch']['jobs'][0]
            self.assertEqual(job['runName'], path.name)
            self.assertEqual(job['completedCaptures'], 1)
            record = json.loads((path / 'code_01_0008mV' / 'capture.json').read_text())
            self.assertEqual(record['batchContext'], self.batch_context)
            self.assertFalse(record['zeroCodeDiagnostic'])
            info, = self.resume_request([{'type': 'resume-info', 'protocol': 8,
                'batchContext': self.batch_context, 'resumeRun': path.name}])
            self.assertEqual(info['nextCode'], 2)
            invalid, = self.resume_request([{'type': 'start', 'protocol': 8, 'resumeRun': path.name,
                'chip': manifest['configuredChip']}])
            self.assertEqual(invalid['state'], 'error')
            self.assertIn('batch queue', invalid['message'])

    def test_pga_comparison_uses_real_capture_path_and_keeps_empty_results_in_derived_report(self):
        settings = {'gainCode': 0, 'vrhMode': 0, 'frequencyHz': 1000, 'amplitudeVpp': 1,
                    'powerLevels': dict.fromkeys(('pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp'), 3)}
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, _, _ = self.capture(Path(tmp), [1, 2, 3, 4, 5], {'type': 'finish'}, amplitude=1,
                settings=settings, protocol=12, start_code=1, last_code=255, encoding=THRESHOLD_ENCODING,
                sampling_policy='two-cycles-target-points-v1', dynamic_sampling=True, batch_mode=True,
                batch_profile='pga-comparison-v1', fault='no-pulses', memory_depth=10000)
            self.assertEqual(messages[-1]['state'], 'complete', messages[-3:])
            self.assertFalse(next(message for message in messages if message['state'] == 'ready')['powerWriteAllowed'])
            self.assertEqual((messages[-1]['completed'], messages[-1]['skippedCodeCount']), (5, 250))
            self.assertTrue(self.batch['id'].endswith('_T06_PGA_compare'))
            store = BatchStore(Path(tmp))
            _, result = store.command({'type': 'comparison-report', 'protocol': 1,
                                      'batchId': self.batch['id'], 'profile': 'pga-comparison-v1'})
            self.assertEqual(result['batch']['jobs'][0]['status'], 'complete')
            self.assertEqual(result['batch']['nextJobId'], 'job_002')
            self.assertEqual(result['report']['capturedThresholdCount'], 5)
            self.assertEqual(result['report']['eligibleThresholdCount'], 0)
            self.assertEqual(len(list(path.glob('code_*'))), 5)
            self.assertTrue((path / 'code_05_0040mV' / 'CH4.csv').is_file())

    def test_campaign_power_phase_applies_verified_target_and_saves_supply_separately(self):
        settings = {'gainCode': 3, 'vrhMode': 0, 'frequencyHz': 2500, 'amplitudeVpp': 4,
                    'powerLevels': {**dict.fromkeys(('pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp'), 3), 'pwrCtl': 1}}
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, _, _ = self.capture(Path(tmp), [1], {'type': 'abort'}, amplitude=4,
                settings=settings, protocol=12, start_code=1, last_code=255, encoding=THRESHOLD_ENCODING,
                sampling_policy='two-cycles-target-points-v1', dynamic_sampling=True, batch_mode=True,
                campaign_job_index=54)
            self.assertEqual(messages[-1]['state'], 'aborted', messages)
            ready = next(message for message in messages if message['state'] == 'ready')
            self.assertTrue(ready['powerWriteAllowed'])
            manifest = json.loads((path / 'run.json').read_text())
            self.assertEqual(manifest['campaignCondition']['phase'], 'power-single')
            self.assertEqual(manifest['configuredChip']['pwCtrl'], 0xb6d9)
            record = json.loads((path / 'code_01_0008mV' / 'capture.json').read_text())
            self.assertEqual(record['supplyReadback']['targetVoltage'], 4.78)
            self.assertEqual(record['supplyReadback']['readbackKind'], 'programmed-setpoints')
            self.assertAlmostEqual(record['supplyMeasurement']['measuredVoltageVolts'], 4.76)
            self.assertEqual(record['supplyMeasurement']['measuredCurrentAmps'], .12)
            self.assertEqual(manifest['captures'][0]['supplyMeasurement'], record['supplyMeasurement'])
            saved = next(message for message in messages if message['state'] == 'saved')
            self.assertEqual(saved['supplyMeasurement'], record['supplyMeasurement'])
            exporting = next(message for message in messages if message.get('phase') == 'exporting')
            self.assertEqual(exporting['supplyMeasurement'], record['supplyMeasurement'])
            self.assertEqual(record['powerControl']['percentages']['pwrCtl'], 50)
            self.assertEqual(record['powerControl']['percentages']['pga'], 100)
            self.assertIsNone(record['functionalObservation']['functionalPass'])
            self.assertGreaterEqual(len(self.supply_reads), 2)
            self.assertTrue(all(command['type'] == 'read' for command in self.supply_reads))

    def test_campaign_supply_diagnostic_keeps_power_and_records_three_volts_without_claiming_pass(self):
        settings = {'gainCode': 3, 'vrhMode': 0, 'frequencyHz': 10000, 'amplitudeVpp': 1,
                    'powerLevels': dict.fromkeys(('pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp'), 3)}
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, _, _ = self.capture(Path(tmp), [1], {'type': 'abort'}, amplitude=1,
                settings=settings, protocol=12, start_code=1, last_code=255, encoding=THRESHOLD_ENCODING,
                sampling_policy='two-cycles-target-points-v1', dynamic_sampling=True, batch_mode=True,
                campaign_job_index=48, fault='no-pulses')
            self.assertEqual(messages[-1]['state'], 'aborted', messages)
            self.assertFalse(next(message for message in messages if message['state'] == 'ready')['powerWriteAllowed'])
            record = json.loads((path / 'code_01_0008mV' / 'capture.json').read_text())
            self.assertEqual(record['supplyReadback']['settings']['voltage'], 3)
            self.assertEqual(record['supplyMeasurement']['measuredVoltageVolts'], 2.98)
            self.assertEqual(record['chip']['pwCtrl'], 0xb6db)
            self.assertEqual(record['pulseCounts']['up'], 0)
            self.assertEqual(record['pulseCounts']['down'], 0)
            self.assertIsNone(record['functionalObservation']['functionalPass'])

    def test_batch_five_raw_empty_captures_prune_tail_and_complete_without_fabricating_data(self):
        settings = {'gainCode': 0, 'vrhMode': 0, 'frequencyHz': 1000, 'amplitudeVpp': 1,
                    'powerLevels': dict.fromkeys(('pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp'), 3)}
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, _, _ = self.capture(Path(tmp), [1, 2, 3], {'type': 'abort'}, amplitude=1,
                settings=settings, protocol=12, start_code=1, last_code=255, encoding=THRESHOLD_ENCODING,
                sampling_policy='two-cycles-target-points-v1', dynamic_sampling=True, batch_mode=True,
                batch_pruning_policy=DEFAULT_PRUNING_POLICY, fault='no-pulses')
            self.assertEqual(messages[-1]['state'], 'aborted', messages)
            manifest = json.loads((path / 'run.json').read_text())
            self.assertEqual(manifest['pruning']['consecutiveEmptyCaptures'], 3)
            chip = manifest['configuredChip']
            resumed = self.resume_request([
                {'type': 'start', 'protocol': 8, 'batchContext': self.batch_context,
                 'resumeRun': path.name, 'chip': chip},
                {'type': 'configure-chip', **chip},
                {'type': 'capture', 'code': 4, **chip, 'ch1Ctrl': 0x0401},
                {'type': 'capture', 'code': 5, **chip, 'ch1Ctrl': 0x0501},
                {'type': 'finish'},
            ])
            self.assertEqual(resumed[-1]['state'], 'complete', resumed)
            self.assertEqual((resumed[-1]['completed'], resumed[-1]['skippedCodeCount']), (5, 250))
            saved = [message for message in resumed if message['state'] == 'saved']
            self.assertEqual(saved[-1]['nextCode'], 256)
            latest = json.loads((path / 'run.json').read_text())
            self.assertEqual([entry['code'] for entry in latest['captures']], [1, 2, 3, 4, 5])
            self.assertEqual(latest['pruning']['skippedRanges'][0]['firstCode'], 6)
            self.assertEqual(len(list(path.glob('code_*'))), 5)
            self.assertFalse(list(path.glob('code_00*')))
            for entry in latest['captures']:
                record = json.loads((path / entry['folder'] / 'capture.json').read_text())
                self.assertEqual(record['pulseCounts']['up'], 0)
                self.assertEqual(record['pulseCounts']['down'], 0)
            store = BatchStore(Path(tmp))
            _, state = store.command({'type': 'status', 'protocol': 1, 'batchId': self.batch['id']})
            self.assertEqual(state['batch']['jobs'][0]['status'], 'complete')
            self.assertEqual(state['batch']['jobs'][0]['skippedCaptures'], 250)

    def test_batch_threshold_ceiling_keeps_last_reachable_code_then_skips_only_higher_codes(self):
        settings = {'gainCode': 0, 'vrhMode': 0, 'frequencyHz': 1000, 'amplitudeVpp': 1,
                    'powerLevels': dict.fromkeys(('pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp'), 3)}
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, _, _ = self.capture(Path(tmp), list(range(1, 63)), {'type': 'finish'}, amplitude=1,
                settings=settings, protocol=12, start_code=1, last_code=255, encoding=THRESHOLD_ENCODING,
                sampling_policy='two-cycles-target-points-v1', dynamic_sampling=True, batch_mode=True,
                batch_pruning_policy=DEFAULT_PRUNING_POLICY, memory_depth=10000)
            self.assertEqual(messages[-1]['state'], 'complete', messages[-4:])
            self.assertEqual((messages[-1]['completed'], messages[-1]['skippedCodeCount']), (62, 193))
            manifest = json.loads((path / 'run.json').read_text())
            self.assertEqual(manifest['captures'][-1]['code'], 62)
            self.assertEqual(manifest['captures'][-1]['thresholdMillivolts'], 496)
            skipped = manifest['pruning']['skippedRanges'][0]
            self.assertEqual(skipped['reason'], 'threshold-above-input-limit')
            self.assertEqual(skipped['firstCode'], 63)
            self.assertEqual(skipped['thresholdLimitMillivolts'], 500)
            self.assertFalse((path / 'code_3F_0504mV').exists())

    @staticmethod
    def fail_partial_waveform(emit, point_window):
        first, _ = point_window({'xIncrement': 1e-7, 'xOrigin': -0.005, 'xReference': 0, 'points': 100_000})
        emit({'state': 'capture-channel', 'channel': {'channel': 1}})
        emit({'state': 'capture-chunk', 'channel': 1, 'start': first, 'points': 1, 'csv': '0,0\r\n'})
        raise WaveformReadError('simulated CH1 transfer loss')

    def test_waveform_failure_reacquires_current_threshold_and_archives_partial_csv(self):
        original_capture = RigolScope.capture_stopped
        call_count = 0

        def capture_stopped(scope, *, emit, point_window, **options):
            nonlocal call_count
            call_count += 1
            if call_count <= 3:
                self.fail_partial_waveform(emit, point_window)
            return original_capture(scope, emit=emit, point_window=point_window, **options)

        with tempfile.TemporaryDirectory() as tmp, patch.object(RigolScope, 'capture_stopped', capture_stopped):
            path, messages, scope, _ = self.capture(Path(tmp), [0, 1], {'type': 'finish'})
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            self.assertEqual([message['code'] for message in messages if message['state'] == 'saved'], [0, 1])
            self.assertEqual(call_count, 5)
            self.assertEqual(scope.count(':STOP'), 5)
            self.assertEqual([event for event in self.timeline if isinstance(event, tuple)],
                             [('threshold', 0), ('threshold', 1)])
            for attempt in (1, 2, 3):
                archived = path / 'retry_attempts' / f'code_00_0008mV_attempt_{attempt:02d}'
                self.assertEqual((archived / 'CH1.csv').read_bytes(), b'time_s,voltage_V\r\n0,0\r\n')
                self.assertIn('transfer loss', (archived / 'INCOMPLETE.txt').read_text(encoding='utf-8'))
            capture = path / 'code_00_0008mV'
            self.assertEqual(len(list(capture.glob('CH*.csv'))), 4)
            self.assertTrue((capture / 'assessment.json').is_file())

    def test_repeated_waveform_failure_keeps_progress_at_previous_threshold(self):
        original_capture = RigolScope.capture_stopped
        call_count = 0

        def capture_stopped(scope, *, emit, point_window, **options):
            nonlocal call_count
            call_count += 1
            if call_count > 1:
                self.fail_partial_waveform(emit, point_window)
            return original_capture(scope, emit=emit, point_window=point_window, **options)

        with tempfile.TemporaryDirectory() as tmp, patch.object(RigolScope, 'capture_stopped', capture_stopped):
            path, messages, scope, _ = self.capture(Path(tmp), [0, 1, 2], {'type': 'finish'}, last_code=2)
            self.assertEqual((messages[-1]['state'], messages[-1]['completed']), ('error', 1), messages)
            self.assertIn('simulated CH1 transfer loss', messages[-1]['message'])
            self.assertEqual([message['code'] for message in messages if message['state'] == 'saved'], [0])
            self.assertEqual(call_count, 5)
            self.assertEqual(scope.count(':STOP'), 5)
            self.assertFalse((path / 'code_02_0024mV').exists())
            self.assertTrue((path / 'INCOMPLETE.txt').is_file())
            manifest = json.loads((path / 'run.json').read_text(encoding='utf-8'))
            self.assertEqual([entry['code'] for entry in manifest['captures']], [0])

    def test_complete_sweep_reads_two_periods_and_configures_generator_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, generator = self.capture(Path(tmp), [0, 1], {'type': 'finish'})
            self.assertEqual([m['state'] for m in messages if m['state'] != 'capture-progress'],
                             ['preparing', 'ready', 'configured', 'saved', 'saved', 'complete'])
            self.assertEqual(scope.count(':STOP'), 2)
            self.assertNotIn(':SINGle', scope)
            self.assertEqual(self.final_scope_status, 'RUN')
            self.assertGreaterEqual(scope.count(':TRIGger:SWEep AUTO'), 1)
            self.assertEqual([command for command in scope if command in (':RUN', ':STOP')],
                             [':RUN', ':STOP', ':RUN', ':STOP', ':RUN'])
            self.assertNotIn(':ACQuire:MDEPth 1000000', scope)
            self.assertEqual(scope.count(':ACQuire:MDEPth 100000'), 1)
            self.assertEqual(scope.count(':TIMebase:MAIN:SCALe 0.0002'), 1)
            self.assertFalse(any(command.upper().startswith(':ACQUIRE:SRATE ')
                                 for command in scope if isinstance(command, str)))
            self.assertEqual([event for event in self.timeline if event == 'saved' or isinstance(event, tuple)],
                             [('threshold', 0), 'saved', ('threshold', 1), 'saved'])
            running_time = None
            for action in self.timeline:
                if action == ':RUN':
                    running_time = 0
                elif action in (':STOP', 'saved'):
                    self.assertIsNotNone(running_time, self.timeline)
                    self.assertGreaterEqual(running_time, 0.5, self.timeline)
                    if action == ':STOP':
                        running_time = None
                elif isinstance(action, (int, float)) and running_time is not None:
                    running_time += action
            self.assertEqual(scope.count(':DISPlay:DATA? JPG'), 2)
            self.assertEqual(generator.count(':SOURce1:VOLTage 4.5'), 1)
            self.assertEqual(generator.count(':SOURce1:FREQuency 1000'), 1)
            self.assertEqual(generator.count(':OUTPut1:STATe ON'), 1)
            self.assertFalse((path / 'INCOMPLETE.txt').exists())
            manifest = json.loads((path / 'run.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['status'], 'complete')
            self.assertEqual(manifest['cyclesPerCapture'], 2)
            self.assertEqual([entry['thresholdMillivolts'] for entry in manifest['captures']], [8, 16])
            for entry in manifest['captures']:
                folder = path / entry['folder']
                record = json.loads((folder / 'capture.json').read_text(encoding='utf-8'))
                window = record['window']
                self.assertEqual((window['firstRawPoint'], window['lastRawPoint']), (40001, 60000))
                self.assertEqual(window['pointsPerChannel'], 20000)
                self.assertEqual(window['durationSeconds'], 0.002)
                self.assertAlmostEqual(window['inputDifferentialVpp'], 4.5)
                self.assertEqual(record['scope']['cadence'], {'sweep': 'AUTO', 'runBeforePauseSeconds': 0.5,
                                                             'runAfterSaveSeconds': 0.5})
                self.assertEqual(record['scope']['screenshotStatus'], 'saved')
                self.assertEqual(record['scope']['screenshotFile'], 'scope.jpg')
                self.assertEqual((folder / 'scope.jpg').read_bytes(), T06ScopeSimulator().screen_jpeg)
                for channel in range(1, 5):
                    with (folder / f'CH{channel}.csv').open(newline='') as stream:
                        rows = list(csv.DictReader(stream))
                    self.assertEqual(len(rows), 20000)
                    self.assertAlmostEqual(float(rows[0]['time_s']), -0.001)
                    self.assertAlmostEqual(float(rows[-1]['time_s']), 0.0009999)

    def test_screenshot_timeout_retries_and_saves_paused_frame(self):
        with tempfile.TemporaryDirectory() as tmp, patch('asc_test.automation.t06_baseline.SCOPE_SCREENSHOT_TIMEOUT_SECONDS', 0.1):
            path, messages, scope, _ = self.capture(Path(tmp), [0], {'type': 'abort'}, screenshot_timeouts=3)
            self.assertEqual(messages[-1]['completed'], 1)
            self.assertEqual(scope.count(':DISPlay:DATA? JPG'), 4)
            folder = path / 'code_00_0008mV'
            record = json.loads((folder / 'capture.json').read_text(encoding='utf-8'))
            self.assertEqual(record['scope']['screenshotStatus'], 'saved')
            self.assertEqual(record['scope']['screenshotFile'], 'scope.jpg')
            self.assertEqual((folder / 'scope.jpg').read_bytes(), T06ScopeSimulator().screen_jpeg)
            self.assertEqual(len(list(folder.glob('CH*.csv'))), 4)

    def test_repeated_screenshot_timeout_keeps_all_waveforms_and_assessment(self):
        with tempfile.TemporaryDirectory() as tmp, patch('asc_test.automation.t06_baseline.SCOPE_SCREENSHOT_TIMEOUT_SECONDS', 0.1):
            path, messages, scope, _ = self.capture(Path(tmp), [0], {'type': 'abort'}, screenshot_timeouts=4)
            self.assertEqual(messages[-1]['completed'], 1)
            self.assertEqual(scope.count(':DISPlay:DATA? JPG'), 4)
            folder = path / 'code_00_0008mV'
            record = json.loads((folder / 'capture.json').read_text(encoding='utf-8'))
            self.assertEqual(record['scope']['screenshotStatus'], 'missing')
            saved_run = json.loads((path / 'run.json').read_text(encoding='utf-8'))
            self.assertEqual(saved_run['captures'][0]['screenshotStatus'], 'missing')
            self.assertIsNone(saved_run['captures'][0]['screenshotFile'])
            self.assertEqual(record['captureCommitVersion'], 1)
            self.assertNotIn('scope.jpg', record['requiredFiles'])
            self.assertFalse((folder / 'INCOMPLETE.txt').exists())
            self.assertTrue(any('4 fresh connections' in warning for warning in record['scope']['warnings']))
            self.assertNotIn('screenshotFile', record['scope'])
            self.assertFalse((folder / 'scope.jpg').exists())
            self.assertEqual(len(list(folder.glob('CH*.csv'))), 4)
            self.assertTrue((folder / 'assessment.json').is_file())

    def test_prefers_one_million_raw_points_when_scope_accepts_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.capture(Path(tmp), [0, 1], {'type': 'finish'},
                                                     max_depth=1_000_000, memory_depth=1_000_000)
            self.assertEqual(messages[-1]['state'], 'complete')
            self.assertEqual(scope.count(':ACQuire:MDEPth 1000000'), 1)
            self.assertNotIn(':ACQuire:MDEPth 100000', scope)
            manifest = json.loads((path / 'run.json').read_text(encoding='utf-8'))
            for entry in manifest['captures']:
                self.assertEqual(entry['window']['pointsPerChannel'], 20_000)
                self.assertEqual(entry['window']['rawPointsPerChannel'], 1_000_000)
                self.assertAlmostEqual(entry['window']['sampleRateSaPerSecond'], 10_000_000)

    def test_falls_back_to_ten_thousand_points_when_larger_depths_are_unsupported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.capture(Path(tmp), [0, 1], {'type': 'finish'},
                                                     max_depth=10_000, sample_interval=5e-7, memory_depth=1_000_000)
            self.assertEqual(messages[-1]['state'], 'complete')
            self.assertEqual([cmd for cmd in scope if isinstance(cmd, str) and cmd.startswith(':ACQuire:MDEPth ')],
                             [':ACQuire:MDEPth 1000000', ':ACQuire:MDEPth 100000', ':ACQuire:MDEPth 10000'])
            manifest = json.loads((path / 'run.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['captures'][0]['window']['pointsPerChannel'], 4000)

    def test_omitted_memory_depth_defaults_to_one_hundred_thousand_points(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.capture(Path(tmp), [0], {'type': 'abort'},
                                                     sample_interval=2e-8, memory_depth=None)
            self.assertEqual(messages[-1]['completed'], 1)
            self.assertEqual([command for command in scope if isinstance(command, str)
                              and command.startswith(':ACQuire:MDEPth ')], [':ACQuire:MDEPth 100000'])
            manifest = json.loads((path / 'run.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['requestedScopeMemoryDepth'], 100_000)
            self.assertEqual(manifest['scopeMemoryDepth'], 100_000)
            window = manifest['captures'][0]['window']
            self.assertEqual(window['rawPointsPerChannel'], 100_000)
            self.assertEqual(window['pointsPerChannel'], 100_000)
            self.assertAlmostEqual(window['rawCycles'], 2)

    def test_explicit_ten_thousand_point_depth_remains_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.capture(Path(tmp), [0, 1], {'type': 'finish'},
                                                     sample_interval=2e-7, memory_depth=10_000)
            self.assertEqual(messages[-1]['state'], 'complete')
            self.assertEqual([command for command in scope if isinstance(command, str)
                              and command.startswith(':ACQuire:MDEPth ')], [':ACQuire:MDEPth 10000'])
            manifest = json.loads((path / 'run.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['requestedScopeMemoryDepth'], 10_000)
            self.assertEqual(manifest['scopeMemoryDepth'], 10_000)
            for entry in manifest['captures']:
                self.assertEqual(entry['window']['rawPointsPerChannel'], 10_000)
                self.assertEqual(entry['window']['pointsPerChannel'], 10_000)
                self.assertAlmostEqual(entry['window']['rawCycles'], 2)

    def test_accepts_another_sample_rate_if_the_actual_raw_record_fits_two_cycles(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.capture(Path(tmp), [0], {'type': 'abort'}, sample_interval=2e-8)
            self.assertEqual(messages[-1]['state'], 'aborted')
            self.assertEqual(messages[-1]['completed'], 1)
            self.assertEqual(scope.count(':STOP'), 1)
            self.assertEqual(self.final_scope_status, 'RUN')
            manifest = json.loads((path / 'run.json').read_text(encoding='utf-8'))
            window = manifest['captures'][0]['window']
            self.assertEqual(window['pointsPerChannel'], 100_000)
            self.assertEqual(window['sampleIntervalSeconds'], 2e-8)
            self.assertAlmostEqual(window['sampleRateSaPerSecond'], 50_000_000)

    def test_ignored_run_does_not_save_previous_stopped_capture(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.capture(Path(tmp), [0], {'type': 'finish'}, fault='ignore-run')
            self.assertEqual(messages[-1]['state'], 'error')
            self.assertFalse(any(isinstance(command, tuple) for command in scope))
            self.assertGreaterEqual(scope.count(':RUN'), 1)
            self.assertTrue((path / 'INCOMPLETE.txt').exists())

    def test_ignored_stop_does_not_export_while_scope_is_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.capture(Path(tmp), [0], {'type': 'finish'}, fault='ignore-stop')
            self.assertEqual(messages[-1]['state'], 'error')
            self.assertFalse(any(isinstance(command, tuple) for command in scope))
            self.assertGreaterEqual(scope.count(':STOP'), 1)
            self.assertTrue((path / 'INCOMPLETE.txt').exists())

    def test_failed_resume_retains_saved_record_and_stops_advancing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.capture(Path(tmp), [0, 1], {'type': 'finish'}, fail_run_number=2)
            self.assertEqual(messages[-1]['state'], 'error')
            self.assertEqual(messages[-1]['completed'], 1)
            self.assertEqual(scope.count(':STOP'), 1)
            self.assertNotIn(('threshold', 1), self.timeline)
            self.assertTrue((path / 'INCOMPLETE.txt').exists())
            self.assertTrue((path / 'code_00_0008mV' / 'capture.json').is_file())

    def test_enables_missing_scope_channels_and_applies_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.capture(Path(tmp), [0], {'type': 'abort'}, enabled_channels=[2, 3])
            self.assertEqual(messages[-1]['state'], 'aborted')
            self.assertEqual(messages[-1]['completed'], 1)
            commands = [command.upper() for command in scope if isinstance(command, str)]
            self.assertIn(':CHANNEL1:DISPLAY ON', commands)
            self.assertIn(':CHANNEL4:DISPLAY ON', commands)
            self.assertIn(':TRIGGER:MODE EDGE', commands)
            self.assertIn(':TRIGGER:COUPLING DC', commands)
            self.assertIn(':TRIGGER:EDGE:SOURCE CHANNEL1', commands)
            self.assertIn(':TRIGGER:EDGE:SLOPE POSITIVE', commands)
            self.assertIn(':TRIGGER:EDGE:LEVEL 2.7', commands)
            self.assertIn(':CHANNEL1:SCALE 0.5', commands)
            self.assertIn(':CHANNEL1:OFFSET -2.7', commands)
            self.assertIn(':CHANNEL2:SCALE 1', commands)
            self.assertIn(':CHANNEL2:OFFSET -2.8', commands)
            manifest = json.loads((path / 'run.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['scopeReadback']['enabledChannels'], [1, 2, 3, 4])
            self.assertEqual(manifest['scopeReadback']['channels'][:2], [
                {'channel': 1, 'scaleVolts': 0.5, 'offsetVolts': -2.7, 'probeRatio': 10},
                {'channel': 2, 'scaleVolts': 1, 'offsetVolts': -2.8, 'probeRatio': 10},
            ])
            capture = json.loads((path / 'code_00_0008mV' / 'capture.json').read_text(encoding='utf-8'))
            readback = manifest['scopeReadback']['trigger']
            self.assertEqual((readback['mode'], readback['coupling'], readback['sourceChannel'],
                              readback['slope'], readback['levelVolts']), ('EDGE', 'DC', 1, 'rising', 2.7))

    def test_every_start_and_resume_resets_all_probe_ratios_before_scale_and_records_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.capture(Path(tmp), [0], {'type': 'abort'})
            self.assertEqual(messages[-1]['state'], 'aborted', messages)
            for channel in range(1, 5):
                probe = f':CHANnel{channel}:PROBe 10'
                scale = next(cmd for cmd in scope if isinstance(cmd, str) and cmd.startswith(f':CHANnel{channel}:SCALe '))
                self.assertEqual(scope.count(probe), 1)
                self.assertLess(scope.index(probe), scope.index(scale))
            manifest = json.loads((path / 'run.json').read_text())
            self.assertEqual([ch['probeRatio'] for ch in manifest['scopeReadback']['channels']], [10] * 4)
            first = json.loads((path / 'code_00_0008mV' / 'capture.json').read_text())
            self.assertEqual(first['scope']['probeSetupReadback'], dict.fromkeys(('1', '2', '3', '4'), 10))
            before = len(scope)
            chip = manifest['configuredChip']
            messages = self.resume_request([
                {'type': 'start', 'protocol': 8, 'resumeRun': path.name, 'chip': chip},
                {'type': 'configure-chip', **chip},
                {'type': 'capture', 'code': 1, **chip, 'ch1Ctrl': 0x010d},
                {'type': 'finish'},
            ])
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            for channel in range(1, 5):
                self.assertEqual(scope[before:].count(f':CHANnel{channel}:PROBe 10'), 1)

    def test_refused_ch3_probe_ratio_prevents_generator_output_and_scope_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, generator = self.capture(Path(tmp), [], {'type': 'finish'},
                ignored_write=':CHANNEL3:PROBE')
            self.assertEqual(messages[-1]['state'], 'error', messages)
            self.assertIn('CH3 probe ratio requested', messages[-1]['message'])
            self.assertNotIn(':OUTPut1:STATe ON', generator)
            self.assertNotIn(':RUN', scope)
            self.assertTrue((path / 'INCOMPLETE.txt').is_file())

    def test_refused_scope_channel_is_rejected_before_enabling_generator(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, generator = self.capture(Path(tmp), [], {'type': 'finish'}, enabled_channels=[1, 2, 3],
                                                            ignored_write=':CHANNEL4:DISPLAY')
            self.assertEqual([m['state'] for m in messages], ['preparing', 'error'])
            self.assertIn('CH4', messages[-1]['message'])
            self.assertNotIn(':OUTPut1:STATe ON', generator)
            self.assertNotIn(':RUN', scope)
            self.assertTrue((path / 'INCOMPLETE.txt').exists())

    def test_applies_explicit_falling_trigger_on_selected_scope_channel(self):
        trigger = {'sourceChannel': 2, 'slope': 'falling', 'levelVolts': 2.55}
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.capture(Path(tmp), [0], {'type': 'abort'}, trigger=trigger)
            self.assertEqual(messages[-1]['completed'], 1)
            commands = [command.upper() for command in scope if isinstance(command, str)]
            self.assertIn(':TRIGGER:EDGE:SOURCE CHANNEL2', commands)
            self.assertIn(':TRIGGER:EDGE:SLOPE NEGATIVE', commands)
            self.assertIn(':TRIGGER:EDGE:LEVEL 2.55', commands)
            self.assertNotIn(':TRIGGER:EDGE:LEVEL 2.8', commands)
            capture = json.loads((path / 'code_00_0008mV' / 'capture.json').read_text(encoding='utf-8'))
            readback = capture['scope']['trigger']
            self.assertEqual((readback['sourceChannel'], readback['slope'], readback['levelVolts']), (2, 'falling', 2.55))

    def test_trigger_level_readback_mismatch_rejects_sweep(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, generator = self.capture(Path(tmp), [], {'type': 'finish'},
                                                            ignored_write=':TRIGGER:EDGE:LEVEL')
            self.assertEqual([m['state'] for m in messages], ['preparing', 'error'])
            self.assertIn('trigger', messages[-1]['message'].lower())
            self.assertIn('level', messages[-1]['message'].lower())
            self.assertNotIn(':OUTPut1:STATe ON', generator)
            self.assertNotIn(':RUN', scope)
            self.assertTrue((path / 'INCOMPLETE.txt').exists())

    def test_old_browser_protocol_rejected_before_contacting_instruments(self):
        def unexpected_instrument(*_args):
            self.fail('Old page must be rejected before creating any instrument connection')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bridge = BridgeState('127.0.0.1', 5025, 1000, [], '', root)
            client = ScriptedClient([{'type': 'start', 'protocol': 4}])
            serve_t06(client, bridge, unexpected_instrument, unexpected_instrument, 'test-build')
            self.assertEqual([m['state'] for m in client.messages], ['error'])
            self.assertFalse(list(root.iterdir()))

    def test_stopped_sweep_keeps_completed_step_and_incomplete_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.capture(Path(tmp), [0], {'type': 'abort', 'reason': 'Stopped by user'})
            self.assertEqual(messages[-1]['state'], 'aborted')
            self.assertEqual(messages[-1]['completed'], 1)
            self.assertEqual(scope.count(':STOP'), 1)
            self.assertEqual(self.final_scope_status, 'RUN')
            self.assertTrue((path / 'INCOMPLETE.txt').exists())
            self.assertTrue((path / 'code_00_0008mV' / 'capture.json').is_file())

    def test_configurable_sweep_uses_requested_settings_and_records_readbacks(self):
        settings = {'gainCode': 5, 'vrhMode': 2, 'frequencyHz': 2500, 'amplitudeVpp': 3.25}
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, generator = self.capture(Path(tmp), [0, 1], {'type': 'finish'},
                                                             amplitude=3.25, settings=settings)
            self.assertEqual([m['state'] for m in messages if m['state'] != 'capture-progress'],
                             ['preparing', 'ready', 'configured', 'saved', 'saved', 'complete'])
            self.assertEqual(next(m for m in messages if m['state'] == 'ready')['cycles'], 2)
            self.assertTrue(any(m['state'] == 'capture-progress' for m in messages))
            self.assertEqual(generator.count(':SOURce1:VOLTage 3.25'), 1)
            self.assertEqual(generator.count(':SOURce1:FREQuency 2500'), 1)
            self.assertEqual(generator.count(':OUTPut1:STATe ON'), 1)
            self.assertEqual(scope.count(':TIMebase:MAIN:SCALe 0.0001'), 1)
            entries = json.loads((path / 'run.json').read_text(encoding='utf-8'))
            self.assertEqual(entries['schemaVersion'], 5)
            self.assertEqual(entries['initialChip']['ch1Ctrl'], 0x010d)
            self.assertEqual(entries['configuredChip'], {'ch1Ctrl': 0x0115, 'glbCtrl0': 0x140c, 'glbCtrl1': 0})
            self.assertEqual(entries['settings'], {**settings, 'nominalGain': 2, 'vrhModeName': 'external-input'})
            self.assertEqual(entries['scopeTimebaseSeconds'], 0.0001)
            slope = entries['signalSlope']
            self.assertEqual(slope['waveform'], 'triangle')
            self.assertEqual(slope['symmetryPercent'], 50)
            self.assertEqual(slope['voltageBasis'], 'CH1-minus-CH2')
            self.assertEqual(slope['formula'], '2*frequencyHz*amplitudeVpp')
            self.assertEqual(slope['requested'], triangle_slope(2500, 3.25))
            self.assertEqual(slope['generatorReadback'], triangle_slope(2500, 3.25))
            self.assertNotIn('measured', slope)
            for state in ('ready', 'configured'):
                reply = next(message for message in messages if message['state'] == state)
                self.assertEqual({key: reply['settings'][key] for key in settings}, settings)
                self.assertEqual(reply['signalSlope']['requested'], slope['requested'])
                self.assertEqual(reply['signalSlope']['generatorReadback'], slope['generatorReadback'])
            saved = [message for message in messages if message['state'] == 'saved']
            for entry in entries['captures']:
                folder = path / entry['folder']
                record = json.loads((folder / 'capture.json').read_text(encoding='utf-8'))
                self.assertEqual(record['settings'], entries['settings'])
                self.assertEqual(record['thresholdKind'], 'nominal')
                self.assertEqual(record['chip']['ch1Ctrl'], (entry['code'] << 8) | 0x15)
                self.assertEqual(record['chip']['glbCtrl0'], 0x140c)
                source = record['scope']['generator']['channels'][0]
                self.assertEqual((source['frequencyHz'], source['amplitudeVpp']), (2500, 3.25))
                self.assertEqual(record['window']['durationSeconds'], 0.0008)
                self.assertEqual(record['window']['pointsPerChannel'], 8_000)
                self.assertEqual(record['window']['rawPointsPerChannel'], 100000)
                self.assertAlmostEqual(record['window']['rawCycles'], 25)
                self.assertAlmostEqual(record['window']['sampleRateSaPerSecond'], 10_000_000)
                self.assertAlmostEqual(record['window']['inputDifferentialVpp'], 3.25)
                self.assertAlmostEqual(record['window']['inputDifferentialMaxVolts'], 1.625)
                self.assertTrue(record['inputAmplitudeVerified'])
                self.assertNotIn('assessment', entry)
                self.assertNotIn('assessment', record)
                self.assertEqual(entry['assessmentFile'], 'assessment.json')
                self.assertEqual(record['assessmentFile'], entry['assessmentFile'])
                assessment = json.loads((folder / record['assessmentFile']).read_text(encoding='utf-8'))
                self.assertEqual(record['signalSlope']['requested'], slope['requested'])
                self.assertEqual(record['signalSlope']['generatorReadback'], slope['generatorReadback'])
                self.assertNotIn('measured', record['signalSlope'])
                for direction, field in (('up', 'risingMillivoltsPerMicrosecond'),
                                         ('down', 'fallingMillivoltsPerMicrosecond')):
                    slopes = [fit['slopeMillivoltsPerMicrosecond'] for fit in assessment['rampFits']
                              if fit['direction'] == direction and fit['status'] == 'ok']
                    self.assertTrue(slopes)
                    self.assertAlmostEqual(assessment['signalSlope']['measured'][field], sum(slopes) / len(slopes))
                self.assertEqual(assessment['status'], 'ok')
                self.assertEqual(assessment['eventThresholdVolts'], 2.5)
                self.assertAlmostEqual(assessment['up']['meanMillivolts'], 780)
                self.assertAlmostEqual(assessment['down']['meanMillivolts'], 780)
                self.assertEqual(entry['assessmentStatus'], assessment['status'])
                self.assertEqual(record['assessmentStatus'], assessment['status'])
                self.assertEqual(saved[entry['code']]['assessment'], assessment)
                self.assertEqual(saved[entry['code']]['signalSlope'], assessment['signalSlope'])
                self.assertEqual(saved[entry['code']]['window'], record['window'])

    def test_default_triangle_slope_is_saved_with_run_and_capture(self):
        settings = {'gainCode': 3, 'vrhMode': 0, 'frequencyHz': 1000, 'amplitudeVpp': 3}
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, _, _ = self.capture(Path(tmp), [0], {'type': 'abort'}, amplitude=3, settings=settings)
            self.assertEqual(messages[-1]['completed'], 1)
            manifest = json.loads((path / 'run.json').read_text(encoding='utf-8'))
            capture = json.loads((path / 'code_00_0008mV' / 'capture.json').read_text(encoding='utf-8'))
            for record in (manifest, capture):
                self.assertEqual(record['signalSlope']['requested'], triangle_slope(1000, 3))
                self.assertEqual(record['signalSlope']['generatorReadback'], triangle_slope(1000, 3))
                self.assertNotIn('measured', record['signalSlope'])
            assessment = json.loads((path / 'code_00_0008mV' / 'assessment.json').read_text(encoding='utf-8'))
            self.assertAlmostEqual(assessment['signalSlope']['measured']['risingMillivoltsPerMicrosecond'], 6)
            self.assertAlmostEqual(assessment['signalSlope']['measured']['fallingMillivoltsPerMicrosecond'], -6)

    def test_triangle_slope_measured_values_are_null_without_usable_ramps(self):
        def no_usable_fit(*args):
            assessment = assess_threshold(*args)
            for fit in assessment['rampFits']:
                fit['status'] = 'insufficient-coverage'
            return assessment

        with tempfile.TemporaryDirectory() as tmp, patch('asc_test.automation.t06_baseline.assess_threshold', no_usable_fit):
            path, messages, _, _ = self.capture(Path(tmp), [0], {'type': 'abort'})
            self.assertEqual(messages[-1]['completed'], 1)
            capture = json.loads((path / 'code_00_0008mV' / 'capture.json').read_text(encoding='utf-8'))
            self.assertNotIn('measured', capture['signalSlope'])
            assessment = json.loads((path / 'code_00_0008mV' / 'assessment.json').read_text(encoding='utf-8'))
            self.assertEqual(assessment['signalSlope']['measured'], {
                'risingMillivoltsPerMicrosecond': None, 'fallingMillivoltsPerMicrosecond': None,
            })

    def test_resume_legacy_run_adds_triangle_slope_using_original_settings(self):
        settings = {'gainCode': 5, 'vrhMode': 2, 'frequencyHz': 2500, 'amplitudeVpp': 3.25}
        with tempfile.TemporaryDirectory() as tmp:
            path, _, _, _ = self.capture(Path(tmp), [0], {'type': 'abort'}, amplitude=3.25, settings=settings)
            manifest_path = path / 'run.json'
            original = json.loads(manifest_path.read_text(encoding='utf-8'))
            original.pop('signalSlope', None)
            manifest_path.write_text(json.dumps(original), encoding='utf-8')
            first_folder = path / original['captures'][0]['folder']
            first_capture_path = first_folder / 'capture.json'
            first_capture = json.loads(first_capture_path.read_text(encoding='utf-8'))
            first_capture.pop('signalSlope', None)
            first_capture_path.write_text(json.dumps(first_capture), encoding='utf-8')
            original_files = {file.name: file.read_bytes() for file in first_folder.iterdir()}
            chip = original['configuredChip']
            second_chip = {**chip, 'ch1Ctrl': (1 << 8) | (chip['ch1Ctrl'] & 0xff)}
            messages = self.resume_request([
                {'type': 'start', 'protocol': 8, 'resumeRun': path.name, 'chip': chip},
                {'type': 'configure-chip', **chip},
                {'type': 'capture', 'code': 1, **second_chip},
                {'type': 'finish'},
            ])
            self.assertEqual(messages[-1]['state'], 'complete', messages)
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            capture = json.loads((path / 'code_01_0016mV' / 'capture.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['settings'], original['settings'])
            for record in (manifest, capture):
                self.assertEqual(record['signalSlope']['requested'], triangle_slope(2500, 3.25))
                self.assertEqual(record['signalSlope']['generatorReadback'], triangle_slope(2500, 3.25))
            self.assertEqual(capture['chip'], second_chip)
            self.assertEqual({file.name: file.read_bytes() for file in first_folder.iterdir()}, original_files)

    def test_insufficient_assessment_still_saves_raw_capture_and_completes_sweep(self):
        def assess_without_events(differential, up_output, down_output, interval, frequency):
            return assess_threshold(differential, [0] * len(up_output), [0] * len(down_output), interval, frequency)

        with tempfile.TemporaryDirectory() as tmp, patch('asc_test.automation.t06_baseline.assess_threshold', assess_without_events):
            path, messages, _, _ = self.capture(Path(tmp), [0, 1], {'type': 'finish'})
            self.assertEqual(messages[-1]['state'], 'complete')
            self.assertEqual(self.final_scope_status, 'RUN')
            self.assertFalse((path / 'INCOMPLETE.txt').exists())
            manifest = json.loads((path / 'run.json').read_text(encoding='utf-8'))
            saved = [message for message in messages if message['state'] == 'saved']
            for entry in manifest['captures']:
                folder = path / entry['folder']
                record = json.loads((folder / 'capture.json').read_text(encoding='utf-8'))
                self.assertEqual(entry['assessmentStatus'], 'insufficient')
                self.assertEqual(record['assessmentStatus'], 'insufficient')
                result = json.loads((folder / record['assessmentFile']).read_text(encoding='utf-8'))
                self.assertEqual(result, saved[entry['code']]['assessment'])
                self.assertIsNone(result['up']['meanMillivolts'])
                self.assertIsNone(result['down']['meanMillivolts'])
                self.assertTrue((folder / record['scope']['screenshotFile']).is_file())
                for channel in range(1, 5):
                    with (folder / f'CH{channel}.csv').open(newline='') as stream:
                        self.assertEqual(sum(1 for _ in csv.DictReader(stream)), record['window']['pointsPerChannel'])

    def test_chip_configuration_mismatch_does_not_enable_output(self):
        settings = {'gainCode': 5, 'vrhMode': 2, 'frequencyHz': 2500, 'amplitudeVpp': 3.25}
        configuration = {'ch1Ctrl': 0x0115, 'glbCtrl0': 0x040c, 'glbCtrl1': 0}
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, generator = self.capture(Path(tmp), [], {'type': 'finish'},
                                                             settings=settings, configuration=configuration)
            self.assertEqual([m['state'] for m in messages], ['preparing', 'ready', 'error'])
            self.assertIn('readback mismatched', messages[-1]['message'])
            self.assertNotIn(':OUTPut1:STATe ON', generator)
            self.assertNotIn(':RUN', scope)
            self.assertTrue((path / 'INCOMPLETE.txt').exists())

    def test_timebase_rounds_up_to_a_scope_scale(self):
        for frequency, expected in ((0.001, 200), (7, 0.05), (1000, 0.0002), (2500, 0.0001), (7700, 0.00005)):
            with self.subTest(frequency=frequency):
                self.assertAlmostEqual(scope_timebase(frequency), expected)

    def test_reports_inadequate_raw_capacity_instead_of_saving_it_as_two_cycles(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.capture(Path(tmp), [0], {'type': 'finish'}, sample_interval=1e-8)
            self.assertEqual(messages[-1]['state'], 'error')
            self.assertIn('covers 1', messages[-1]['message'])
            self.assertIn('1e-08 s/point', messages[-1]['message'])
            self.assertEqual(scope.count(':STOP'), 2)
            self.assertFalse(any(isinstance(command, tuple) for command in scope))
            self.assertTrue((path / 'INCOMPLETE.txt').exists())

    def test_widens_timebase_and_retries_same_threshold_for_two_cycles(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, generator = self.capture(Path(tmp), [0, 1], {'type': 'finish'},
                                                             sample_interval=1e-8, widened_interval=5e-8)
            self.assertEqual(messages[-1]['state'], 'complete')
            self.assertEqual(scope.count(':STOP'), 3)
            self.assertEqual(self.final_scope_status, 'RUN')
            self.assertEqual(scope.count(':TIMebase:MAIN:SCALe 0.0005'), 1)
            self.assertEqual(generator.count(':OUTPut1:STATe ON'), 1)
            manifest = json.loads((path / 'run.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['scopeTimebaseSeconds'], 0.0005)
            for entry in manifest['captures']:
                self.assertEqual(entry['window']['pointsPerChannel'], 40_000)
                self.assertAlmostEqual(entry['window']['rawCycles'], 5)

    def test_input_mismatch_is_saved_as_warning_and_sweep_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, messages, scope, _ = self.capture(Path(tmp), [0, 1], {'type': 'finish'}, amplitude=2.0)
            self.assertEqual(messages[-1]['state'], 'complete')
            self.assertEqual(messages[-1]['completed'], 2)
            self.assertEqual(scope.count(':STOP'), 2)
            self.assertEqual(self.final_scope_status, 'RUN')
            self.assertFalse((path / 'INCOMPLETE.txt').exists())
            saved = [message for message in messages if message['state'] == 'saved']
            self.assertEqual([message['inputAmplitudeVerified'] for message in saved], [False, False])
            record = json.loads((path / 'code_00_0008mV' / 'capture.json').read_text(encoding='utf-8'))
            self.assertFalse(record['inputAmplitudeVerified'])
            self.assertAlmostEqual(record['window']['inputDifferentialVpp'], 2.0)


class T06TriangleSlopeTests(unittest.TestCase):
    def test_triangle_slope_converts_volts_per_second_and_millivolts_per_microsecond(self):
        for frequency, amplitude, slope in ((1000, 3, 6), (1000, 6, 12), (2500, 3.25, 16.25)):
            with self.subTest(frequency=frequency, amplitude=amplitude):
                self.assertEqual(triangle_slope(frequency, amplitude), {
                    'frequencyHz': frequency, 'amplitudeVpp': amplitude,
                    'risingVoltsPerSecond': slope * 1000,
                    'fallingVoltsPerSecond': -slope * 1000,
                    'risingMillivoltsPerMicrosecond': slope,
                    'fallingMillivoltsPerMicrosecond': -slope,
                })

    def test_slope_metadata_uses_selected_generator_actual_values_and_valid_measured_fits(self):
        settings = {'gainCode': 3, 'vrhMode': 0, 'frequencyHz': 1000, 'amplitudeVpp': 3}
        generator = {'selectedChannel': 2, 'channels': [
            {'channel': 1, 'frequencyHz': 100, 'amplitudeVpp': 5},
            {'channel': 2, 'frequencyHz': 1000.25, 'amplitudeVpp': 3.001},
        ]}
        assessment = {'rampFits': [
            {'status': 'ok', 'direction': 'up', 'slopeMillivoltsPerMicrosecond': 6},
            {'status': 'ok', 'direction': 'up', 'slopeMillivoltsPerMicrosecond': 6.2},
            {'status': 'ok', 'direction': 'down', 'slopeMillivoltsPerMicrosecond': -6.1},
            {'status': 'unusable-fit', 'direction': 'up', 'slopeMillivoltsPerMicrosecond': 900},
            {'status': 'insufficient-coverage', 'direction': 'down'},
        ]}
        before = json.dumps([settings, generator, assessment], sort_keys=True)
        metadata = signal_slopes(settings, generator, assessment)
        self.assertEqual(metadata['requested'], triangle_slope(1000, 3))
        self.assertEqual(metadata['generatorReadback'], triangle_slope(1000.25, 3.001))
        self.assertAlmostEqual(metadata['generatorReadback']['risingVoltsPerSecond'], 6003.5005)
        self.assertAlmostEqual(metadata['measured']['risingMillivoltsPerMicrosecond'], 6.1)
        self.assertAlmostEqual(metadata['measured']['fallingMillivoltsPerMicrosecond'], -6.1)
        self.assertEqual(json.dumps([settings, generator, assessment], sort_keys=True), before)

    def test_slope_metadata_before_readback_and_without_ramp_fits(self):
        settings = {'frequencyHz': 1000, 'amplitudeVpp': 3}
        metadata = signal_slopes(settings)
        self.assertIsNone(metadata['generatorReadback'])
        self.assertNotIn('measured', metadata)
        self.assertEqual(signal_slopes(settings, assessment={})['measured'], {
            'risingMillivoltsPerMicrosecond': None, 'fallingMillivoltsPerMicrosecond': None,
        })


class T06ThresholdTests(unittest.TestCase):
    def test_interpolates_output_crossing(self):
        self.assertEqual(list(rising_crossings([4, 0, 5, 5, 0, 2.5, 4, 0])), [1.5, 5])

    def synthetic_triangle(self, ups, downs, offset=0):
        cycle = 1000
        event_indices = [
            [cycle_start + pulse - offset for cycle_start in range(-cycle, 3 * cycle, cycle) for pulse in pulse_times]
            for pulse_times in (ups, downs)
        ]
        return self.assess_triangle(*event_indices, offset=offset)

    def assess_triangle(self, ups, downs, amplitude_vpp=4, offset=0):
        cycle = 1000
        points = 2 * cycle
        differential = [amplitude_vpp * (0.5 - 2 * abs((index + offset) % cycle / cycle - 0.5))
                        for index in range(points)]
        traces = []
        for event_indices in (ups, downs):
            trace = [0] * points
            for index in event_indices:
                if 0 <= index < points - 1:
                    trace[index:index + 2] = [5, 5]
            traces.append(trace)
        return assess_threshold(differential, *traces, 1e-6, 1000)

    def test_same_ramp_uses_first_event_as_reference_for_second(self):
        assessment = self.synthetic_triangle((100, 150, 200), (600, 675, 750))
        self.assertEqual(assessment['status'], 'ok')
        self.assertEqual(assessment['up']['eventCount'], 6)
        self.assertEqual(assessment['up']['count'], 4)
        self.assertEqual(assessment['down']['count'], 4)
        self.assertEqual(assessment['up']['pairing'], 'same-direction')
        self.assertEqual(assessment['down']['pairing'], 'same-direction')
        self.assertAlmostEqual(assessment['up']['meanMillivolts'], 400)
        self.assertAlmostEqual(assessment['down']['meanMillivolts'], 600)

    def test_uses_measured_slopes_and_keeps_pairs_despite_pulse_synchronous_spikes(self):
        interval = 20e-9
        period = 50_000
        size = 2 * period
        differential = [2 - 8 * abs(index % period / period - 0.5) for index in range(size)]
        outputs = [[0] * size for _ in range(2)]
        for output, start, stop, spacing in ((outputs[0], 1000, 24000, 100),
                                             (outputs[1], 26000, 49000, 150)):
            for cycle in (0, period):
                for pulse_index, point in enumerate(range(cycle + start, cycle + stop, spacing)):
                    output[point:point + 7] = [5] * 7
                    spike = 0.12 if pulse_index % 2 else -0.12
                    for offset in (-1, 0, 1, 7):
                        differential[point + offset] += spike
        assessment = assess_threshold(differential, *outputs, interval, 1000)
        self.assertEqual(assessment['status'], 'ok')
        self.assertEqual(assessment['up']['count'], assessment['up']['eventCount'] - 2)
        self.assertEqual(assessment['down']['count'], assessment['down']['eventCount'] - 2)
        self.assertAlmostEqual(assessment['up']['meanMillivolts'], 16)
        self.assertAlmostEqual(assessment['down']['meanMillivolts'], 24)

    def test_flat_input_with_pulses_has_no_threshold_estimate(self):
        output = [0] * 2000
        for index in (100, 160, 220, 1100, 1160, 1220):
            output[index:index + 2] = [5, 5]
        assessment = assess_threshold([0] * 2000, output, output, 1e-6, 1000)
        self.assertEqual(assessment['status'], 'insufficient')
        self.assertEqual(assessment['up']['eventCount'], 6)
        self.assertIsNone(assessment['up']['meanMillivolts'])

    def test_wrong_ramp_is_not_paired_and_missing_direction_is_null(self):
        assessment = self.synthetic_triangle((100, 580, 950), (600, 675, 750), offset=317)
        self.assertEqual(assessment['status'], 'partial')
        self.assertEqual(assessment['up']['eventCount'], 6)
        self.assertEqual(assessment['up']['count'], 0)
        self.assertIsNone(assessment['up']['meanMillivolts'])
        self.assertGreater(assessment['down']['count'], 0)

    def test_high_threshold_uses_adjacent_opposite_events_across_ramps(self):
        assessment = self.assess_triangle((430, 1450), (930, 1940), amplitude_vpp=3)
        self.assertEqual(assessment['status'], 'ok')
        self.assertEqual(assessment['up']['pairing'], 'opposite-direction')
        self.assertEqual(assessment['down']['pairing'], 'opposite-direction')
        self.assertEqual(assessment['up']['count'], 1)
        self.assertEqual(assessment['down']['count'], 2)
        self.assertAlmostEqual(assessment['up']['meanMillivolts'], 2274)
        self.assertAlmostEqual(assessment['down']['meanMillivolts'], 2244)

    def test_selects_preferred_pairing_independently_for_each_direction(self):
        assessment = self.assess_triangle((430, 1450), (700, 930, 1720, 1940), amplitude_vpp=3)
        self.assertEqual(assessment['status'], 'ok')
        self.assertEqual(assessment['up']['pairing'], 'opposite-direction')
        self.assertEqual(assessment['up']['count'], 1)
        self.assertAlmostEqual(assessment['up']['meanMillivolts'], 2274)
        self.assertEqual(assessment['down']['pairing'], 'same-direction')
        self.assertEqual(assessment['down']['count'], 2)
        self.assertAlmostEqual(assessment['down']['meanMillivolts'], 1350)

    def test_opposite_pair_does_not_skip_an_event_on_the_wrong_ramp(self):
        assessment = self.assess_triangle((430, 980, 1450), (930, 1940), amplitude_vpp=3)
        self.assertEqual(assessment['status'], 'partial')
        self.assertEqual(assessment['up']['eventCount'], 3)
        self.assertEqual(assessment['up']['count'], 0)
        self.assertIsNone(assessment['up']['pairing'])
        self.assertIsNone(assessment['up']['meanMillivolts'])
        self.assertEqual(assessment['down']['pairing'], 'opposite-direction')
        self.assertEqual(assessment['down']['count'], 2)

    def test_opposite_pair_does_not_use_a_reference_from_an_earlier_cycle(self):
        assessment = self.assess_triangle((430,), (1940,), amplitude_vpp=3)
        self.assertEqual(assessment['status'], 'insufficient')
        self.assertIsNone(assessment['down']['pairing'])

    def test_opposite_pair_requires_a_voltage_step_in_the_event_direction(self):
        assessment = self.synthetic_triangle((100,), (650,))
        self.assertEqual(assessment['status'], 'insufficient')
        for direction in ('up', 'down'):
            self.assertEqual(assessment[direction]['eventCount'], 2)
            self.assertEqual(assessment[direction]['count'], 0)
            self.assertIsNone(assessment[direction]['pairing'])
            self.assertIsNone(assessment[direction]['meanMillivolts'])

    def test_single_event_per_ramp_without_opposite_direction_has_no_pair(self):
        assessment = self.synthetic_triangle((100,), ())
        self.assertEqual(assessment['status'], 'insufficient')
        self.assertEqual(assessment['up']['eventCount'], 2)
        self.assertEqual(assessment['down']['eventCount'], 0)
        for direction in ('up', 'down'):
            self.assertEqual(assessment[direction]['count'], 0)
            self.assertIsNone(assessment[direction]['pairing'])
            self.assertIsNone(assessment[direction]['meanMillivolts'])


if __name__ == '__main__':
    unittest.main()
