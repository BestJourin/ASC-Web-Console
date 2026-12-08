import unittest

from asc_test.automation.t06_pruning import (DEFAULT_PRUNING_POLICY, job_pruning, pruning_policy,
                         pruning_state, pulse_evidence, tail_pruning, validate_pruned_completion)


def record(code, up=0, down=0, status='ok', valid=True):
    return {'code': code, 'assessmentStatus': status,
            'pulseCounts': {'valid': valid, 'up': up, 'down': down, 'eventThresholdVolts': 2.5}}


class T06PruningTests(unittest.TestCase):
    def test_document_conversion_and_whole_condition_voltage_rule(self):
        policy = pruning_policy()
        self.assertEqual(policy['thresholdFormula'], 'input-times-gain')
        low = job_pruning({'gainCode': 3, 'amplitudeVpp': 4}, policy)
        high = job_pruning({'gainCode': 4, 'amplitudeVpp': 4}, policy)
        self.assertFalse(low['skipCondition'])
        self.assertAlmostEqual(low['peakVolts'], 4.7)
        self.assertTrue(high['skipCondition'])
        self.assertAlmostEqual(high['peakVolts'], 2.7 + 4 * (4/3) / 2)
        self.assertEqual(job_pruning({'gainCode': 5, 'amplitudeVpp': 1})['thresholdLimitMillivolts'], 2000)

    def test_equal_threshold_is_kept_and_only_greater_codes_are_pruned(self):
        settings = {'gainCode': 3, 'amplitudeVpp': 1}
        bounds = job_pruning(settings)
        self.assertEqual(bounds['lastAllowedCode'], 125)
        entries = [record(code, up=1) for code in range(1, 125)]
        self.assertIsNone(tail_pruning(settings, entries, 1, 255, pruning_policy()))
        entries.append(record(125, up=1))
        skipped = tail_pruning(settings, entries, 1, 255, pruning_policy())
        self.assertEqual((skipped['firstCode'], skipped['lastCode']), (126, 255))
        self.assertEqual(skipped['reason'], 'threshold-above-input-limit')

    def test_raw_pulses_are_independent_of_input_fit_and_both_directions_must_be_empty(self):
        self.assertEqual(pulse_evidence([0, 5, 0, 5], [0, 0, 5, 0])['up'], 2)
        self.assertEqual(pulse_evidence([0, 5, 0, 5], [0, 0, 5, 0])['down'], 1)
        self.assertFalse(pulse_evidence([0, float('nan')], [0, 0])['valid'])
        self.assertEqual(pruning_state([record(1, up=1)], pruning_policy())['consecutiveEmptyCaptures'], 0)
        self.assertEqual(pruning_state([record(1, down=1)], pruning_policy())['consecutiveEmptyCaptures'], 0)

    def test_five_empty_captures_keep_evidence_and_reset_on_error_or_any_event(self):
        settings = {'gainCode': 3, 'amplitudeVpp': 1}
        entries = [record(code) for code in range(1, 6)]
        self.assertIsNone(tail_pruning(settings, entries[:4], 1, 255, pruning_policy()))
        skipped = tail_pruning(settings, entries, 1, 255, pruning_policy())
        self.assertEqual(skipped['firstCode'], 6)
        self.assertEqual([item['code'] for item in skipped['evidence']], [1, 2, 3, 4, 5])
        for replacement in (record(5, up=1), record(5, down=1), record(5, valid=False), record(5, status='error')):
            with self.subTest(replacement=replacement):
                self.assertIsNone(tail_pruning(settings, [*entries[:4], replacement], 1, 255, pruning_policy()))

    def test_completion_requires_every_missing_code_to_have_matching_evidence(self):
        policy = pruning_policy()
        captures = [record(code) for code in range(1, 6)]
        settings = {'gainCode': 3, 'amplitudeVpp': 1}
        skip = tail_pruning(settings, captures, 1, 255, policy)
        run = {'firstCode': 1, 'lastCode': 255, 'captures': captures, 'settings': settings,
               'pruningPolicy': policy, 'pruning': {'policy': policy, 'skippedRanges': [skip]}}
        self.assertTrue(validate_pruned_completion(run))
        run['pruning']['skippedRanges'][0]['firstCode'] = 7
        with self.assertRaises(ValueError):
            validate_pruned_completion(run)

    def test_unknown_policy_cannot_silently_change_formulas(self):
        for changes in ({'emptyCaptureLimit': 0}, {'thresholdFormula': 'guess'}, {'peakLimitVolts': float('nan')}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                pruning_policy({**DEFAULT_PRUNING_POLICY, **changes})
