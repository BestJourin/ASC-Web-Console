"""Local project policy snapshots for new measurement records."""
import json
import os
from pathlib import Path

PROJECT_STORAGE_CONFIGURATION = Path(__file__).resolve().parents[2] / "storage-config.json"


def capture_save_policy(root):
    """Read only local configuration; generic fixture roots keep legacy policy."""
    policy = {"version": 1, "requireScreenshot": False}
    try:
        config = json.loads(PROJECT_STORAGE_CONFIGURATION.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return policy
    if not isinstance(config, dict):
        raise ValueError("Invalid local capture storage policy")
    configured = config.get("sourceRoot")
    if not isinstance(configured, str):
        return policy
    source, actual = os.path.normcase(os.path.abspath(configured)), os.path.normcase(os.path.abspath(root))
    try:
        matches = os.path.commonpath((source, actual)) == source
    except ValueError:
        matches = False
    if not matches:
        return policy
    required = config.get("requireScreenshot", False)
    if type(required) is not bool:
        raise ValueError("requireScreenshot must be true or false")
    return {"version": 1, "requireScreenshot": required}
