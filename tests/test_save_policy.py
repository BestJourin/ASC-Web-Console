import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from asc_test.storage import save_policy
from asc_test.automation.t06_baseline import BaselineRun
from test_t06_storage_integration import CHIP, SCOPE, GENERATOR


class SavePolicyTests(unittest.TestCase):
    def test_local_project_match_snapshot_and_legacy_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'source'
            project = Path(tmp) / 'storage-config.json'
            project.write_text(json.dumps({'sourceRoot': str(root), 'requireScreenshot': True}))
            with patch.object(save_policy, 'PROJECT_STORAGE_CONFIGURATION', project):
                self.assertTrue(save_policy.capture_save_policy(root)['requireScreenshot'])
                self.assertFalse(save_policy.capture_save_policy(Path(tmp) / 'fixture')['requireScreenshot'])
                settings = {'gainCode': 3, 'vrhMode': 0, 'frequencyHz': 1000, 'amplitudeVpp': 3}
                run = BaselineRun(root, {'scope': SCOPE, 'generator': GENERATOR}, CHIP, settings, 1, 2, 'offline')
                self.assertTrue(run.manifest['captureSavePolicy']['requireScreenshot'])
                project.write_text(json.dumps({'sourceRoot': str(root), 'requireScreenshot': False}))
                run.manifest['status'] = 'aborted'
                resumed_snapshot = BaselineRun.resume(run.path, run.manifest, 'offline', '')
                self.assertTrue(resumed_snapshot.manifest['captureSavePolicy']['requireScreenshot'])
                project.write_text(json.dumps({'sourceRoot': str(root), 'requireScreenshot': True}))
                del run.manifest['captureSavePolicy']
                run.manifest['status'] = 'aborted'
                resumed = BaselineRun.resume(run.path, run.manifest, 'offline', '')
                self.assertNotIn('captureSavePolicy', resumed.manifest)


if __name__ == '__main__':
    unittest.main()
