import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from asc_test.storage import run_storage
from asc_test.storage.run_storage import run_folder_name
from asc_test.storage.run_folder_guide import _render

class QuietNoiseNamingTests(unittest.TestCase):
    def test_discovery_ignores_removed_hidden_preflight_probe_before_stat(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            removed = root / '.storage-write-probe-already-removed'
            with patch.object(Path, 'iterdir', return_value=iter([removed])):
                self.assertEqual(list(run_storage._registered_folders(root)), [])

    def manifest(self):
        return {'testItem':'quiet_noise','chipChannel':0,'firstCode':8,'lastCode':8,
                'settings':{'gainCode':3,'nominalGain':1,'vrhMode':0,'powerLevels':{'pwrCtl':3,'ampIn':3,'pga':3,'sampAmp':3,'comp':3}},
                'noiseSettings':{'blocks':10,'windowSeconds':.001},'startedAt':'2026-12-01T16:20:30+08:00'}
    def test_name_identifies_quiet_input_instead_of_fake_vpp_or_frequency(self):
        name=run_folder_name('20261201_162030_123456_quiet_noise_CH0',self.manifest())
        for value in ('静态噪声','2026-12-01_16-20-30','ASC-CH0','PGA3码1倍','内部VRH','阈值08','10块','1ms'):
            self.assertIn(value,name)
        self.assertNotIn('待确认Vpp',name)
        self.assertLessEqual(len(name),135)
    def test_noise_guide_does_not_claim_threshold_sweep_or_continuous_observation(self):
        manifest=self.manifest()
        text=_render(Path('D:/test/静态噪声'),'20261201_162030_123456_quiet_noise_CH0',manifest,'run')
        for value in ('静态噪声','非连续','CH1.csv','噪声','VOUT'):
            self.assertIn(value,text)
        self.assertNotIn('code_08_0064mV',text)
        self.assertLessEqual(len(text.encode('utf-8')),10*1024)
    def test_vout_name_and_guide_use_actual_three_signal_mapping(self):
        for sample_pd, label in ((0, 'VOUT正常残差噪声'), (1, 'VOUT连续监控噪声')):
            with self.subTest(sample_pd=sample_pd):
                manifest = self.manifest()
                manifest['noiseSettings'].update(measurementMode='vout', voutSamplePd=sample_pd)
                name = run_folder_name('20261201_162030_123456_quiet_noise_CH0', manifest)
                self.assertTrue(name.startswith(label + '_2026-12-01_16-20-30'))
                guide = _render(Path('D:/test') / name, 'noise-vout', manifest, 'run')
                self.assertIn('CH3=VOUT', guide)
                self.assertIn('CH4关闭', guide)
                self.assertIn(f'T_SAMP_PD={sample_pd}', guide)
                self.assertNotIn('CH4.csv', guide)
                self.assertNotIn('不接VOUT', guide)
    def test_small_signal_names_and_guides_do_not_claim_zero_input_or_intrinsic_noise(self):
        for mode, label in (('vout', '小信号VOUT工作波动'), ('events', '小信号事件观察'), ('working', '工作重构与重复性')):
            with self.subTest(mode=mode):
                manifest = self.manifest()
                manifest['noiseSettings'].update(measurementMode=mode, inputCondition='small-signal', inputFrequencyHz=1000)
                name = run_folder_name('noise-working', manifest)
                self.assertTrue(name.startswith(label + '_2026-12-01_16-20-30'))
                self.assertIn('保留小输入_声明1kHz', name)
                self.assertNotIn('同共模零差分', name)
                self.assertLessEqual(len(name), 135)
                guide = _render(Path('D:/test') / name, 'noise-working', manifest, 'run')
                self.assertIn('不是零差分安静输入', guide)
                self.assertIn('不改变芯片、发生器或供电', guide)
                if mode == 'working':
                    self.assertIn('首个事件', guide)
                    self.assertIn('不逐周期重锚', guide)
                    self.assertIn('至少3个完整周期', guide)
                    self.assertIn('RAW仍保留', guide)
                elif mode == 'vout':
                    self.assertIn('CH3=VOUT', guide)
                else:
                    self.assertIn('不能直接称误触发', guide)
if __name__=='__main__':unittest.main()
