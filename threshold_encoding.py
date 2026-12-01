"""Versioned nominal ASC VTH labels; never infer an encoding from a code."""

LEGACY_THRESHOLD_ENCODING = "code-plus-one-times-8mv-v1"
THRESHOLD_ENCODING = "code-times-8mv-v2"
THRESHOLD_STEP_MV = 8


def threshold_encoding(record):
    """Unversioned saved records were produced with the legacy +1 mapping."""
    encoding = record.get("thresholdEncoding", LEGACY_THRESHOLD_ENCODING)
    if encoding not in (LEGACY_THRESHOLD_ENCODING, THRESHOLD_ENCODING):
        raise ValueError("Unknown ASC threshold encoding")
    return encoding


def threshold_millivolts(code, encoding=THRESHOLD_ENCODING):
    if type(code) is not int or not 0 <= code <= 255:
        raise ValueError("ASC threshold code must be an integer from 0 to 255")
    threshold_encoding({"thresholdEncoding": encoding})
    offset = 1 if encoding == LEGACY_THRESHOLD_ENCODING else 0
    return (code + offset) * THRESHOLD_STEP_MV
