"""One-time, restartable migration of legacy captures into managed source storage.

Never edits acquisition files. Source D directories are removed only after every
copied file is SHA-256 verified and its whole-campaign archive is verified.
"""
from __future__ import annotations
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import time

from asc_test.storage.run_storage import (configure_storage, batch_folder_name, run_folder_name,
                         register_existing, resolve_id, iter_runs, preflight_storage)
from run_archive import archive_campaign, get_archive_status, verified_manifest

PROJECT = Path(__file__).resolve().parents[2]
REPORT = PROJECT / 'reports' / '20261130_storage_migration'
PLAN = REPORT / 'migration.json'
STATUS = REPORT / 'progress.json'


def now():
    return datetime.now(timezone.utc).isoformat()


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.tmp')
    with temp.open('w', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def safe(path, root):
    path, root = Path(os.path.abspath(path)), Path(os.path.abspath(root))
    path.relative_to(root)
    if path == root:
        raise ValueError('Refusing root mutation')
    for part in (path, *path.parents):
        if part.exists():
            info = part.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise ValueError('Refusing reparse path: ' + str(part))
        if part == root:
            break
    return path


def tree(path):
    files, dirs = [], []
    for base, names, leaves in os.walk(path):
        names.sort()
        leaves.sort()
        for name in names:
            item = safe(Path(base) / name, path)
            dirs.append(item.relative_to(path).as_posix())
        for name in leaves:
            item = safe(Path(base) / name, path)
            info = item.stat()
            files.append({'path': item.relative_to(path).as_posix(),
                          'size': info.st_size, 'mtimeNs': info.st_mtime_ns})
    return files, dirs


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


@contextmanager
def migration_lock():
    REPORT.mkdir(parents=True, exist_ok=True)
    with (REPORT/'migration.lock').open('a+b') as stream:
        stream.seek(0,os.SEEK_END)
        if not stream.tell():
            stream.write(b'0');stream.flush()
        stream.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError('Another migration command is still running') from error
        try:
            yield
        finally:
            stream.seek(0)
            if os.name=='nt':
                msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:
                fcntl.flock(stream.fileno(),fcntl.LOCK_UN)


def inventory(local_root, source_root):
    records = []
    for root in [local_root, source_root]:
        for directory in sorted(root.iterdir()):
            if not directory.is_dir() or directory.name.startswith('.'):
                continue
            if (directory / 'batch.json').is_file():
                manifest, kind = read(directory / 'batch.json'), 'batch'
            elif (directory / 'run.json').is_file():
                manifest, kind = read(directory / 'run.json'), 'run'
            else:
                continue
            if (directory / '.storage.json').is_file():
                continue
            identity = directory.name
            context = manifest.get('batchContext') or {}
            records.append({'id': identity, 'source': str(directory), 'kind': kind,
                            'campaignId': context.get('batchId', identity), 'manifest': manifest})
    by_id = {}
    for record in records:
        if record['id'] in by_id:
            raise ValueError('Duplicate source ID requires explicit inspection: ' + record['id'])
        by_id[record['id']] = record
    for record in records:
        if record['kind'] == 'batch':
            record['destination'] = str(source_root / batch_folder_name(record['id'], record['manifest']))
    for record in records:
        if record['kind'] != 'run':
            continue
        campaign = record['campaignId']
        if campaign != record['id']:
            parent = by_id.get(campaign)
            if parent is None or parent['kind'] != 'batch':
                raise ValueError('Missing parent batch for ' + record['id'])
            record['destination'] = str(Path(parent['destination']) / 'conditions' / run_folder_name(record['id'], record['manifest']))
        else:
            record['destination'] = str(source_root / run_folder_name(record['id'], record['manifest']))
    for analysis in sorted((local_root / 'analysis').glob('*')) if (local_root / 'analysis').is_dir() else []:
        if analysis.is_dir():
            identity = analysis.name + '_analysis'
            records.append({'id': identity, 'source': str(analysis), 'kind': 'manual',
                            'campaignId': identity, 'manifest': {}, 'destination': str(source_root / identity)})
    entries = []
    for record in sorted(records, key=lambda r: (r['kind'] != 'batch', r['id'])):
        source, dest = Path(record['source']), Path(record['destination'])
        safe(source, local_root if source.is_relative_to(local_root) else source_root)
        safe(dest, source_root)
        if dest.exists():
            raise FileExistsError('Destination already exists: ' + str(dest))
        files, dirs = tree(source)
        record.update(files=files, directories=dirs, bytes=sum(f['size'] for f in files),
                      state='planned', originalManifestSha256=digest(source / ('batch.json' if record['kind'] == 'batch' else 'run.json')) if record['kind'] in ('batch','run') else None)
        record.pop('manifest')
        entries.append(record)
    return {'version': 1, 'createdAt': now(), 'sourceRoot': str(source_root),
            'archiveRoot': str(local_root), 'entries': entries, 'phase': 'planned'}


def relocate(plan):
    entries = plan['entries']
    root, local = Path(plan['sourceRoot']), Path(plan['archiveRoot'])
    total = sum(entry['bytes'] for entry in entries)
    done = sum(entry['bytes'] for entry in entries if entry['state'] in ('relocated','archived','cleaned'))
    last = 0
    for entry in entries:
        if entry['state'] in ('relocated','archived','cleaned'):
            continue
        source, dest = Path(entry['source']), Path(entry['destination'])
        save(STATUS, {'phase': 'relocating', 'id': entry['id'], 'source': str(source), 'destination': str(dest),
                      'bytesDone': done, 'totalBytes': total, 'updatedAt': now()})
        # Existing E: sources are renamed within their volume, preserving all bytes.
        if source.is_relative_to(root):
            if source.exists():
                if dest.exists():
                    raise FileExistsError('Both source and destination exist: ' + str(source))
                dest.parent.mkdir(parents=True, exist_ok=True)
                source.rename(dest)
            elif not dest.is_dir():
                raise FileNotFoundError(source)
            for item in entry['files']:
                path = dest / item['path']
                info = path.stat()
                if (info.st_size, info.st_mtime_ns) != (item['size'],item['mtimeNs']):
                    raise RuntimeError('Renamed file changed: ' + str(path))
            save(REPORT / 'checksums' / (entry['id'] + '.json'),
                 {'method': 'atomic-same-volume-rename', 'files': entry['files'], 'verifiedAt': now()})
        else:
            dest.mkdir(parents=True, exist_ok=True)
            for name in entry['directories']:
                (dest / name).mkdir(parents=True, exist_ok=True)
            proof = []
            for number, item in enumerate(entry['files'], 1):
                src, dst = source / item['path'], dest / item['path']
                safe(src, local)
                safe(dst, root)
                before = src.stat()
                if (before.st_size, before.st_mtime_ns) != (item['size'], item['mtimeNs']):
                    raise RuntimeError('Source changed after plan: ' + str(src))
                source_hash = hashlib.sha256()
                dst.parent.mkdir(parents=True, exist_ok=True)
                expected = digest(src) if dst.exists() else None
                already_copied = dst.exists() and dst.stat().st_size == item['size'] and digest(dst) == expected
                if not already_copied:
                    temporary = dst.with_name(dst.name + '.migration-partial')
                    with src.open('rb') as incoming, temporary.open('wb') as outgoing:
                        for chunk in iter(lambda: incoming.read(4 * 1024 * 1024), b''):
                            outgoing.write(chunk)
                            source_hash.update(chunk)
                        outgoing.flush()
                        # Keep D originals until the final archive and cleanup
                        # re-read. Per-file drive flushes would serialize >90k
                        # removable-disk operations without improving that proof.
                    expected = source_hash.hexdigest()
                    shutil.copystat(src, temporary)
                    os.replace(temporary, dst)
                # E bytes are read once during campaign compression and fully
                # compared against these D hashes before any original deletion.
                after = src.stat()
                if (after.st_size, after.st_mtime_ns) != (before.st_size,before.st_mtime_ns):
                    raise RuntimeError('Source changed during copy: ' + str(src))
                proof.append({**item, 'sha256': expected})
                done += item['size']
                if time.monotonic() - last >= 2:
                    save(STATUS, {'phase': 'relocating', 'id': entry['id'], 'filesDone': number,
                                  'fileCount': len(entry['files']), 'bytesDone': done, 'totalBytes': total, 'updatedAt': now()})
                    last = time.monotonic()
            save(REPORT / 'checksums' / (entry['id'] + '.json'),
                 {'method': 'copy-sha256-await-archive-proof', 'files': proof, 'copiedAt': now()})
        if entry['originalManifestSha256']:
            name = 'batch.json' if entry['kind'] == 'batch' else 'run.json'
            if digest(dest / name) != entry['originalManifestSha256']:
                raise RuntimeError('Manifest bytes changed: ' + str(dest))
        register_existing(root, entry['id'], dest, entry['kind'], entry['campaignId'])
        entry.update(state='relocated', relocatedAt=now())
        if source.is_relative_to(root):
            done += entry['bytes']
        save(PLAN, plan)
        print(json.dumps({'relocated':entry['id'],'bytes':entry['bytes']},ensure_ascii=False),flush=True)
    plan['phase'] = 'relocated'
    save(PLAN, plan)


def archives(plan):
    root, local = Path(plan['sourceRoot']), Path(plan['archiveRoot'])
    campaigns = [e for e in plan['entries'] if e['campaignId'] == e['id']]
    # One large campaign at a time bounds E: I/O, memory and temporary D: usage.
    for entry in sorted(campaigns, key=lambda e:e['bytes'], reverse=True):
        source = Path(entry['destination'])
        save(STATUS, {'phase':'archiving','id':entry['id'],'source':str(source),'updatedAt':now()})
        proof = archive_campaign(source, local)
        if not proof.get('verified') or proof.get('state') != 'verified':
            raise RuntimeError('Archive was not verified: ' + str(source))
        manifest = verified_manifest(source,local)
        by_path = {item['path']:item for item in manifest['files']}
        for child in plan['entries']:
            if child['campaignId'] == entry['id']:
                copy_proof=read(REPORT/'checksums'/(child['id']+'.json'))
                prefix=Path(child['destination']).relative_to(source)
                for file in copy_proof['files']:
                    archived=by_path.get((prefix/file['path']).as_posix())
                    if archived is None or archived['size']!=file['size'] or file.get('sha256') and archived['sha256']!=file['sha256']:
                        raise RuntimeError('Archive differs from original migration proof: '+child['id']+'/'+file['path'])
                child.update(state='archived', archive=proof['archive'], archiveVerifiedAt=proof['verifiedAt'])
        save(PLAN,plan)
        print(json.dumps({'archived':entry['id'],'bytes':proof['archiveBytes'],'sourceBytes':proof['sourceBytes']},ensure_ascii=False),flush=True)
    plan['phase']='archived'
    save(PLAN,plan)


def cleanup(plan):
    root, local = Path(plan['sourceRoot']), Path(plan['archiveRoot'])
    verified_campaigns={}
    for entry in plan['entries']:
        if entry['state'] == 'cleaned':
            continue
        if entry['state'] != 'archived':
            raise RuntimeError('Refusing unarchived cleanup')
        source, dest = Path(entry['source']),Path(entry['destination'])
        campaign=entry['campaignId']
        if campaign not in verified_campaigns:
            campaign_source=resolve_id(root,campaign)
            verified_campaigns[campaign]=verified_manifest(campaign_source,local)
        if source.is_relative_to(local) and source.exists():
            safe(source, local)
            proof = read(REPORT/'checksums'/(entry['id']+'.json'))
            expected={item['path']:item for item in proof['files']}
            files,_=tree(source)
            if set(expected)!={item['path'] for item in files}:
                raise RuntimeError('Source contents changed before cleanup')
            # Full archive proof already establishes E content hash. Rehash D
            # before deletion and check E snapshot via verified_manifest once.
            for item in files:
                saved=expected[item['path']]
                if digest(source/item['path']) != saved['sha256']:
                    raise RuntimeError('Cleanup hash check failed: '+item['path'])
            shutil.rmtree(source)
        entry.update(state='cleaned',cleanedAt=now())
        save(PLAN,plan)
    analysis=local/'analysis'
    if analysis.is_dir() and not any(analysis.iterdir()):
        analysis.rmdir()
    plan.update(phase='complete',completedAt=now())
    save(PLAN,plan)
    save(STATUS, {'phase':'complete','entries':len(plan['entries']), 'sourceBytes':sum(e['bytes'] for e in plan['entries']),'completedAt':now()})


def execute():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase',choices=['plan','relocate','archive','cleanup','all'],default='plan')
    parser.add_argument('--resume-after-drive-check',action='store_true',
                        help='Explicitly record that the failing USB drive connection was checked before resuming')
    args=parser.parse_args()
    root,local=Path('E:/runs'),PROJECT/'runs'
    REPORT.mkdir(parents=True,exist_ok=True)
    if not PLAN.exists():
        plan=inventory(local,root)
        save(PLAN,plan)
    else:
        plan=read(PLAN)
    project_config=read(PROJECT/'storage-config.json') if (PROJECT/'storage-config.json').is_file() else {}
    if project_config.get('maintenance',{}).get('blocked') and not args.resume_after_drive_check:
        raise RuntimeError('Migration paused after real E: disk errors. Check cable/USB/power, then explicitly pass --resume-after-drive-check')
    if (root/'.storage-config.json').is_file():
        preflight_storage(root)
    elif not project_config.get('volumeSerialNumber'):
        configure_storage(root,local)
    else:
        raise RuntimeError('External storage configuration is missing; do not initialize an unknown drive')
    config=read(root/'.storage-config.json')
    if project_config.get('volumeSerialNumber') and config.get('volumeSerialNumber')!=project_config['volumeSerialNumber']:
        raise RuntimeError('External drive differs from authoritative project configuration')
    config.update(archiveCodec='tar.zst',archiveLevel=9,verification='SHA-256 per file, full decompression before publish')
    save(PROJECT/'storage-config.json',config)
    print(json.dumps({'phase':plan['phase'],'entries':len(plan['entries']),'bytes':sum(e['bytes'] for e in plan['entries'])},ensure_ascii=False),flush=True)
    if args.phase in ('relocate','all'):
        relocate(plan)
    if args.phase in ('archive','all'):
        archives(plan)
    if args.phase in ('cleanup','all'):
        cleanup(plan)


if __name__=='__main__':
    with migration_lock():
        try:
            execute()
        except Exception as error:
            previous=read(STATUS) if STATUS.exists() else {}
            previous.update(phase='error',error=str(error),failedAt=now())
            save(STATUS,previous)
            raise
