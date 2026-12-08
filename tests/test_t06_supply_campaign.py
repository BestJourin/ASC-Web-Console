import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from asc_test.automation.t06_batch import BatchStore
from asc_test.automation.t06_supply_campaign import prepare_campaign_job


CHIP = {'ch1Ctrl': 0x010d, 'glbCtrl0': 12, 'glbCtrl1': 0, 'pwCtrl': 0x36db}
SCOPE = {'ip': '127.0.0.1', 'port': 5025, 'memoryDepth': 100000,
         'channels': [{'channel': n, 'scaleVolts': .5 if n <= 2 else 1, 'offsetVolts': -2.7} for n in range(1,5)],
         'trigger': {'sourceChannel': 1, 'slope': 'rising', 'levelVolts': None}}
GENERATOR = {'ip': '127.0.0.1', 'port': 5555, 'channel': 1, 'load': 'INF'}
MAPPING = {'ip': '127.0.0.1', 'port': 5025, 'channel': 2, 'rail': 'board-input', 'confirmed': True}


class CampaignSupplyPreparationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = BatchStore(Path(self.tmp.name))
        self.bridge = SimpleNamespace(supply_control_lock=threading.Lock(), generator_control_lock=threading.Lock())
        self.timeline = []
        self.settings = {'channel': 2, 'voltage': 4.78, 'current': .3, 'output': True}
        self.refuse_voltage = False
        owner = self

        class Supply:
            def __init__(self, *_address): pass
            def configure(self, command):
                owner.timeline.append(('supply', dict(command)))
                if command['type'] == 'batch-voltage':
                    if not owner.refuse_voltage:
                        owner.settings['voltage'] = command['voltage']
                return {'identity': 'SIGLENT,SPD3303X,SIM,1', 'settings': dict(owner.settings), 'mismatches': [],
                    'measurement': {'channel': owner.settings['channel'], 'measuredVoltageVolts': owner.settings['voltage'] - .02,
                        'measuredCurrentAmps': .12, 'outputEnabled': owner.settings['output'],
                        'measuredAt': '2026-11-27T00:00:00+00:00', 'source': 'SPD3303X measurement query',
                        'readbackKind': 'measured-output'}}

        class Generator:
            def __init__(self, *_address): pass
            def set_output(self, channel, enabled):
                owner.timeline.append(('generator-output', channel, enabled))
                return 'ON' if enabled else 'OFF'
            def close(self): pass

        self.supply_class, self.generator_class = Supply, Generator
        _, result = self.store.command({'type': 'create', 'protocol': 1, 'gainCodes': list(range(8)),
            'chip': CHIP, 'scope': SCOPE, 'generator': GENERATOR, 'baseVrhModes': [0],
            'campaign': {'supply': MAPPING}})
        self.batch_id = result['batch']['id']

    def prepare(self, job_id):
        with patch('asc_test.automation.t06_supply_campaign.time.sleep'):
            return prepare_campaign_job(self.bridge, self.store,
                {'type': 'prepare-job', 'protocol': 1, 'batchId': self.batch_id, 'jobId': job_id},
                self.supply_class, self.generator_class)

    def advance_to(self, index):
        path, manifest = self.store.load(self.batch_id)
        # Preparation tests use completed placeholders; file validation is covered
        # by BatchStore completion tests and is not invoked for previous jobs here.
        for job in manifest['jobs'][:index]:
            job['status'] = 'complete'
        if index >= 5:
            manifest['cooldown'] = {'afterCompletedJobs': index // 5 * 5, 'state': 'complete',
                                    'startedAtUnixSeconds': 1000, 'readyAtUnixSeconds': 1120}
        self.store.save(path, manifest)

    def test_direct_supply_preparation_cannot_bypass_pending_rest(self):
        self.advance_to(5)
        path, manifest = self.store.load(self.batch_id)
        manifest.pop('cooldown', None)
        self.store.save(path, manifest)
        with self.assertRaisesRegex(ValueError, 'cooldown required'):
            self.prepare('job_006')
        self.assertEqual(self.timeline, [])

    def test_initial_phase_reads_current_selected_channel_without_writes(self):
        result = self.prepare('job_001')
        self.assertEqual([event[1]['type'] for event in self.timeline], ['read'])
        self.assertEqual(result['batch']['initialSupply']['settings']['voltage'], 4.78)
        self.assertEqual(result['supplyReadback']['mapping']['channel'], 2)
        self.assertEqual(result['supplyReadback']['readbackKind'], 'programmed-setpoints')
        self.assertAlmostEqual(result['supplyMeasurement']['measuredVoltageVolts'], 4.76)
        self.assertEqual(result['supplyMeasurement']['measuredCurrentAmps'], .12)
        self.assertEqual(result['job']['supplyMeasurement'], result['supplyMeasurement'])
        self.assertFalse(result['supplyReadback']['voltageChanged'])
        self.assertFalse(self.bridge.supply_control_lock.locked())
        self.assertFalse(self.bridge.generator_control_lock.locked())

    def test_supply_scan_disables_input_then_changes_only_voltage_and_keeps_snapshot(self):
        self.prepare('job_001')
        self.timeline.clear()
        self.advance_to(48)
        result = self.prepare('job_049')
        self.assertEqual(self.timeline[1], ('generator-output', 1, False))
        command = self.timeline[2][1]
        self.assertEqual(command, {'type': 'batch-voltage', 'channel': 2, 'voltage': 3.0,
                                  'expectedCurrent': .3, 'restoreVoltage': False})
        self.assertEqual(result['supplyReadback']['targetVoltage'], 3)
        self.assertEqual(result['supplyMeasurement']['measuredVoltageVolts'], 2.98)
        self.assertEqual(result['batch']['initialSupply']['settings']['voltage'], 4.78)
        self.assertEqual(self.settings['current'], .3)
        self.assertTrue(self.settings['output'])

    def test_power_stage_restores_initial_voltage_before_power_variations(self):
        self.prepare('job_001')
        self.settings['voltage'] = 5.5
        self.timeline.clear()
        self.advance_to(54)
        result = self.prepare('job_055')
        writes = [event[1] for event in self.timeline if event[0] == 'supply' and event[1]['type'] == 'batch-voltage']
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0]['voltage'], 4.78)
        self.assertTrue(writes[0]['restoreVoltage'])
        self.assertEqual(result['job']['phase'], 'power-single')
        self.assertEqual(result['supplyReadback']['settings']['voltage'], 4.78)

    def test_off_output_and_current_drift_abort_without_writes_or_automatic_output_on(self):
        self.settings['output'] = False
        with self.assertRaises(ValueError): self.prepare('job_001')
        self.assertEqual([item[1]['type'] for item in self.timeline], ['read'])
        self.settings['output'] = True
        self.prepare('job_001')
        self.settings['current'] = .2
        self.timeline.clear()
        self.advance_to(48)
        with self.assertRaisesRegex(ValueError, 'current limit changed'): self.prepare('job_049')
        self.assertEqual([item[1]['type'] for item in self.timeline], ['read'])

    def test_failed_voltage_readback_is_not_recorded_as_prepared(self):
        self.prepare('job_001')
        self.advance_to(48)
        self.refuse_voltage = True
        with self.assertRaisesRegex(ValueError, 'voltage readback'): self.prepare('job_049')
        _, manifest = self.store.load(self.batch_id)
        self.assertNotIn('supplyReadback', manifest['jobs'][48])
