import unittest

from asc_test.automation.threshold_encoding import (LEGACY_THRESHOLD_ENCODING, THRESHOLD_ENCODING,
                                threshold_encoding, threshold_millivolts)


class ThresholdEncodingTests(unittest.TestCase):
    def test_new_encoding_endpoints(self):
        self.assertEqual(threshold_millivolts(0), 0)
        self.assertEqual(threshold_millivolts(1), 8)
        self.assertEqual(threshold_millivolts(255), 2040)

    def test_unversioned_records_keep_legacy_labels(self):
        encoding = threshold_encoding({})
        self.assertEqual(encoding, LEGACY_THRESHOLD_ENCODING)
        self.assertEqual(threshold_millivolts(0, encoding), 8)
        self.assertEqual(threshold_millivolts(1, encoding), 16)
        self.assertEqual(threshold_millivolts(255, encoding), 2048)

    def test_unknown_encoding_and_invalid_codes_are_rejected(self):
        for encoding in (None, "", "guess", 2):
            with self.subTest(encoding=encoding), self.assertRaises(ValueError):
                threshold_encoding({"thresholdEncoding": encoding})
        for code in (True, 1.0, -1, 256, "1"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                threshold_millivolts(code, THRESHOLD_ENCODING)
