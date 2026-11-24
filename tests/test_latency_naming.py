import tempfile
import unittest
from pathlib import Path

from scope_bridge import ScopeCaptureStore


class LatencyNamingTests(unittest.TestCase):
    def test_settings_are_in_folder_name_and_trial_increments(self):
        settings = {"frequencyHz": 2_500_000, "amplitudeVpp": 2,
                    "thresholdMillivolts": 1248}
        with tempfile.TemporaryDirectory() as temp:
            first = ScopeCaptureStore(Path(temp), "latency", test_type="latency",
                                      latency_settings=settings)
            second = ScopeCaptureStore(Path(temp), "latency", test_type="latency",
                                       latency_settings=settings)
            self.assertEqual(first.base_name, "latency_2p5MHz_2Vpp_1248mV_1")
            self.assertEqual(second.base_name, "latency_2p5MHz_2Vpp_1248mV_2")

    def test_pga_name_uses_verified_ch1_and_generator_readback(self):
        settings = {"chipChannel": 1, "gainCode": 3, "channelEnabled": True,
                    "toutSelect": 5, "samplePd": 1, "ch1CtrlReadback": 0x000D,
                    "glbCtrl0Readback": 0xA000, "glbCtrl1Readback": 0x0800}
        generator = {"status": "ok", "selectedChannel": 1,
                     "channels": [{"channel": 1, "output": "ON", "amplitudeUnit": "VPP",
                                   "frequencyHz": 10000, "amplitudeVpp": 0.1}]}
        with tempfile.TemporaryDirectory() as temp:
            first = ScopeCaptureStore(Path(temp), "pga", test_type="pga",
                                      pga_settings=settings, pga_generator=generator)
            second = ScopeCaptureStore(Path(temp), "pga", test_type="pga",
                                       pga_settings=settings, pga_generator=generator)
            self.assertEqual(first.base_name, "pga_CH1_G3_0p01MHz_0p1Vpp_1")
            self.assertEqual(second.base_name, "pga_CH1_G3_0p01MHz_0p1Vpp_2")
            settings["glbCtrl0Readback"] = 0x8000
            with self.assertRaisesRegex(ValueError, "verified CH1 gain"):
                ScopeCaptureStore(Path(temp), "pga", test_type="pga",
                                  pga_settings=settings, pga_generator=generator)


if __name__ == "__main__":
    unittest.main()
