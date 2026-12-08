"""Bounded write/fsync/readback/rename probe; never changes saved measurements."""
from datetime import datetime, timezone
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import time
import uuid

PROJECT = Path(__file__).resolve().parents[1]
REPORT = PROJECT / 'reports' / '20261130_storage_readiness' / 'latest_write_probe.json'


def main():
    started = time.monotonic()
    report = {'startedAt': datetime.now(timezone.utc).isoformat(), 'success': False,
              'testBytes': 32 * 1024 * 1024, 'measurementFilesTouched': False}
    temporary = None
    created_files = []
    try:
        config = json.loads((PROJECT / 'storage-config.json').read_text(encoding='utf-8-sig'))
        source = Path(os.path.abspath(config['sourceRoot']))
        if source.drive.upper() != 'E:' or not source.is_dir():
            raise OSError('Configured source drive E: is unavailable')
        drive = Path(source.anchor)
        serial = wintypes.DWORD()
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        if not kernel.GetVolumeInformationW(str(drive), None, 0, ctypes.byref(serial), None, None, None, 0):
            raise OSError(ctypes.get_last_error(), 'Cannot read source volume identity')
        actual_serial = f'{serial.value:08X}'
        external = json.loads((source / '.storage-config.json').read_text(encoding='utf-8-sig'))
        if actual_serial != config['volumeSerialNumber'] or external.get('volumeSerialNumber') != actual_serial:
            raise OSError('Source volume differs from configured removable drive')
        if os.path.normcase(os.path.abspath(external['sourceRoot'])) != os.path.normcase(str(source)):
            raise OSError('External source root differs from local configuration')
        report.update(sourceRoot=str(source), volumeSerialNumber=actual_serial)
        temporary = drive / ('.asc-write-check-' + uuid.uuid4().hex)
        temporary.mkdir(exist_ok=False)
        original, renamed = temporary / 'payload.partial', temporary / 'payload.verified'
        created_files.extend([original, renamed])
        wanted = hashlib.sha256()
        with original.open('xb') as output:
            for _ in range(8):
                chunk = os.urandom(4 * 1024 * 1024)
                output.write(chunk)
                wanted.update(chunk)
            output.flush()
            os.fsync(output.fileno())
        write_seconds = time.monotonic() - started
        os.replace(original, renamed)
        actual = hashlib.sha256()
        count = 0
        with renamed.open('rb') as incoming:
            for chunk in iter(lambda: incoming.read(4 * 1024 * 1024), b''):
                count += len(chunk)
                actual.update(chunk)
        if count != report['testBytes'] or actual.hexdigest() != wanted.hexdigest():
            raise OSError('Readback size or SHA-256 differs from written content')
        record = temporary / 'metadata.json'
        created_files.append(record)
        payload = {'bytes': count, 'sha256': wanted.hexdigest(), 'probe': True}
        with record.open('x', encoding='utf-8') as output:
            json.dump(payload, output)
            output.flush()
            os.fsync(output.fileno())
        if json.loads(record.read_text(encoding='utf-8')) != payload:
            raise OSError('Metadata readback failed')
        report.update(success=True, bytesRead=count, sha256=wanted.hexdigest(),
                      writeAndFlushSeconds=round(write_seconds, 3),
                      operations=['create', 'write32MiB', 'flush', 'fsync', 'rename', 'readback', 'sha256', 'metadata'])
    except Exception as error:
        report.update(error=str(error), errorType=type(error).__name__)
    finally:
        cleanup_errors = []
        for path in created_files:
            try:
                path.unlink(missing_ok=True)
            except OSError as error:
                cleanup_errors.append(str(error))
        if temporary is not None:
            try:
                temporary.rmdir()
            except OSError as error:
                cleanup_errors.append(str(error))
        if cleanup_errors:
            report.update(success=False, cleanupErrors=cleanup_errors, probeDirectory=str(temporary))
        report.update(elapsedSeconds=round(time.monotonic() - started, 3),
                      finishedAt=datetime.now(timezone.utc).isoformat(), temporaryFilesRemoved=not cleanup_errors)
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        staging = REPORT.with_suffix('.tmp')
        staging.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(staging, REPORT)
        print(json.dumps(report, ensure_ascii=True))
    return 0 if report['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
