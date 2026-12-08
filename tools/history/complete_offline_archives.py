"""Explicit offline-only archive completion; excludes the live VRH campaign."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import os
import shutil
import sys
import time
import run_archive as archive
from tools import archive_roundtrip

PROJECT = Path(__file__).resolve().parents[2]
OUT = PROJECT / 'reports' / '20261201_archive_completion'
PLAN = OUT / 'plan.json'
ACTIVE_ID = '20261130_140220_616800_T06_batch'
ARCHIVE_ROOT = PROJECT / 'runs'
RESTORE_ROOT = Path('E:/ASC_归档恢复核验_20261201')
BOUNDED_ROOT = OUT / 'bounded_restore_tests'


def now():
    return datetime.now(timezone.utc).isoformat()


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def save(path, value):
    archive._write_json(path, value)


def check_exclusion(source):
    source = Path(source).absolute()
    if ACTIVE_ID in str(source) or '2026-11-30_14-02-20_' in str(source):
        raise RuntimeError('Active acquisition is explicitly excluded')
    for leaf in ['batch.json', '.storage.json']:
        path = source / leaf
        if path.is_file():
            doc = read(path)
            if ACTIVE_ID in [doc.get('id'), doc.get('logicalId'), doc.get('campaignId')]:
                raise RuntimeError('Active acquisition identity is explicitly excluded')
    return source


def add_task(plan, source, root, role):
    source = check_exclusion(source)
    if any(Path(x['source']) == source for x in plan['campaigns']):
        return
    plan['campaigns'].append({'source': str(source), 'archiveRoot': str(root),
        'role': role, 'state': 'pending'})


def prepare(plan):
    # All mutations here are explicit D: archival/staging metadata, never RAW.
    for item in plan['campaigns']:
        item.setdefault('archiveRoot', str(ARCHIVE_ROOT))
        item.setdefault('role', 'campaign')
    if not plan.get('extrasPrepared'):
        stage = OUT / 'staging'
        stage.mkdir(exist_ok=True)
        deleted = read(OUT / 'missing_175601_location_search.json')['recycleMatches'][0]
        old_name = Path(deleted['originalPath']).name
        staged = stage / old_name
        if not staged.exists():
            shutil.copytree(deleted['payloadPath'], staged, copy_function=shutil.copy2)
        add_task(plan, staged, ARCHIVE_ROOT / '_历史保全', 'deleted-history-preserved-not-restored')
        for source in sorted(Path('E:/analysis').iterdir()):
            if source.is_dir():
                add_task(plan, source, ARCHIVE_ROOT / 'analysis', 'analysis')
        metadata = stage / '2026-12-01_历史目录与归档记录'
        metadata.mkdir(exist_ok=True)
        root_meta = metadata / 'E盘根目录元数据'
        root_meta.mkdir(exist_ok=True)
        for source in Path('E:/runs').iterdir():
            if source.is_file():
                shutil.copy2(source, root_meta / source.name)
        for name in ['archive_scope_inventory.json', 'missing_175601_location_search.json',
                     'missing_and_duplicate_details.json', 'duplicate_preservation_inventory.json']:
            shutil.copy2(OUT / name, metadata / name)
        for item in read(OUT / 'duplicate_preservation_inventory.json')['duplicates']:
            for relative in set(item['metadataByteDifferences'] + item['extraRelativeFiles']):
                source = Path(item['source']) / relative
                target = metadata / '重复副本的独有文件' / item['identity'] / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        old = read(OUT / 'missing_and_duplicate_details.json')
        quarantined = []
        for item in old['partialArchives']:
            parent = Path(item['path']).parent
            target = OUT / '旧压缩未完成_不算备份' / parent.name
            target.parent.mkdir(parents=True, exist_ok=True)
            if parent.exists():
                if target.exists():
                    raise FileExistsError('Legacy partial destination already exists')
                if parent.parent != ARCHIVE_ROOT or any(parent.glob('*.tar.zst')):
                    raise ValueError('Only the three known unfinished old folders may be quarantined')
                parent.rename(target)
            if not target.exists():
                raise FileNotFoundError(str(target))
            quarantined.append({'oldPath': str(parent), 'preservedPath': str(target),
                'reason': 'incomplete .partial; not a valid backup'})
        save(metadata / '旧压缩临时文件保留位置.json', quarantined)
        plan['legacyPartialsQuarantined'] = quarantined
        (metadata / 'README.txt').write_text(
            '此包保留E盘索引、原目录映射及重复副本独有元数据。重复RAW未再压一份；原副本未删除。\n'
            '三档小测试原在回收站，另包保全，未恢复到正常测量目录。旧partial单独隔离，不算有效压缩包。\n', encoding='utf-8')
        plan['metadataStage'] = str(metadata)
        plan['extrasPrepared'] = True
        save(PLAN, plan)


def _manifest_for(source):
    for task in read(PLAN)['campaigns']:
        if Path(task['source']) == source:
            return read(Path(task['archiveFolder']) / archive.MANIFEST_NAME)
    raise ValueError('Canonical archived campaign not found: ' + str(source))


def verify_duplicate_payloads(plan):
    if plan.get('duplicatePayloadsCompared'):
        return
    metadata = Path(plan['metadataStage'])
    output = []
    manifests = {}
    for item in read(OUT / 'duplicate_preservation_inventory.json')['duplicates']:
        source, canonical = Path(item['source']), Path(item['canonical'])
        campaign = canonical
        while not (campaign / 'batch.json').exists() and not (campaign / '单次测试说明.json').exists():
            if campaign.parent == campaign:
                raise ValueError('Canonical campaign parent missing')
            campaign = campaign.parent
        if campaign not in manifests:
            manifests[campaign] = {x['path']: x for x in _manifest_for(campaign)['files']}
        expected = manifests[campaign]
        checked, same, variants, bytes_read = 0, 0, [], 0
        if not source.is_dir():
            raise FileNotFoundError('Duplicate preservation source is unavailable: ' + str(source))
        archive._no_reparse_ancestors(source)
        def walk_error(error):
            raise error
        for base, names, files in os.walk(source, onerror=walk_error, followlinks=False):
            for name in names:
                archive._no_reparse_ancestors(Path(base) / name)
            for leaf in files:
                path = Path(base) / leaf
                archive._no_reparse_ancestors(path)
                before = path.stat()
                rel = path.relative_to(source)
                key = (canonical.relative_to(campaign) / rel).as_posix()
                digest = archive._file_sha256(path)
                after = path.stat()
                if (before.st_size, before.st_mtime_ns, before.st_ino, before.st_dev) != (
                        after.st_size, after.st_mtime_ns, after.st_ino, after.st_dev):
                    raise RuntimeError('Duplicate source changed during comparison: ' + str(path))
                checked += 1
                bytes_read += path.stat().st_size
                target = expected.get(key)
                if target and path.stat().st_size == target['size'] and digest == target['sha256']:
                    same += 1
                else:
                    dest = metadata / '重复副本的独有文件' / item['identity'] / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, dest)
                    variants.append({'relativePath': rel.as_posix(), 'sha256': digest, 'preservedAt': str(dest)})
        if checked != item['files'] or bytes_read != item['bytes']:
            raise RuntimeError('Duplicate source inventory changed; preserve and inspect before marking complete: ' + str(source))
        output.append({'source': str(source), 'canonical': str(canonical), 'filesChecked': checked,
            'bytesHashed': bytes_read, 'identicalFiles': same, 'uniqueVariantsPreserved': variants})
    save(OUT / 'duplicate_full_sha_comparison.json', output)
    save(metadata / '重复副本逐文件SHA核对.json', output)
    plan['duplicatePayloadsCompared'] = True
    add_task(plan, metadata, ARCHIVE_ROOT / '_历史保全', 'historical-metadata')
    save(PLAN, plan)


def cleanup_verified_restore(destination, proof):
    # Only task-owned temporary restored copies are removed, never measurements.
    destination = archive._no_reparse_ancestors(destination)
    if destination.parent != RESTORE_ROOT or not destination.name.startswith('case_'):
        raise ValueError('Refusing cleanup outside the explicit restore-test workspace')
    if not proof.get('restored') or not proof.get('verified') or Path(proof['destination']) != destination:
        raise ValueError('Restore proof is required before temporary cleanup')
    if destination.is_symlink() or getattr(destination, 'is_junction', lambda: False)():
        raise ValueError('Refusing cleanup of a reparse point')
    if not (destination / archive.MANIFEST_NAME).is_file():
        raise ValueError('Temporary restore evidence missing')
    # Never follow an injected link/junction while recursively removing test data.
    def walk_error(error):
        raise error
    for base, names, files in os.walk(destination, onerror=walk_error, followlinks=False):
        for name in names + files:
            archive._no_reparse_ancestors(Path(base) / name)
    shutil.rmtree(destination)


def run_task(plan, item, number):
    source = check_exclusion(item['source'])
    root = Path(item['archiveRoot'])
    archive_path = root / source.name / (source.name + '.tar.zst')
    item['archiveFolder'] = str(archive_path.parent)
    item['archive'] = str(archive_path)
    if item.get('state') == 'complete':
        return
    if item.get('state') not in ['archive-verified', 'restoring']:
        item.update(state='compressing', startedAt=now())
        save(PLAN, plan)
        print(json.dumps({'event': 'compressing', 'number': number, 'source': str(source)}, ensure_ascii=True), flush=True)
        status = archive.archive_campaign(source, root)
        if status.get('state') != 'verified' or not status.get('verified'):
            raise RuntimeError('Archive has not completed verification')
        item.update(state='archive-verified', fileCount=status['verifiedFiles'],
            sourceBytes=status['verifiedBytes'], archiveBytes=status['archiveBytes'],
            sourceSignature=status['sourceSignature'], archiveSha256=status['archiveProof']['sha256'])
        save(PLAN, plan)
    destination = RESTORE_ROOT / f'case_{number:03d}'
    if destination.exists():
        # A completed prior restore can be reused only with its saved proof.
        proof_path = OUT / 'restore_proofs' / f'{number:03d}.json'
        if proof_path.exists() and read(proof_path).get('verified'):
            cleanup_verified_restore(destination, read(proof_path))
        else:
            raise FileExistsError('Unverified restore evidence retained: ' + str(destination))
    item['state'] = 'restoring'
    save(PLAN, plan)
    print(json.dumps({'event': 'restoring', 'number': number, 'bytes': item['sourceBytes']}, ensure_ascii=True), flush=True)
    last = [0.0]
    def progress(n, b):
        if time.monotonic() - last[0] > 8:
            save(OUT / 'restore_progress.json', {'number': number, 'source': str(source),
                'files': n, 'bytes': b, 'updatedAt': now()})
            last[0] = time.monotonic()
    bounded = item['sourceBytes'] > 1024 * 1024 * 1024
    if bounded:
        proof = archive_roundtrip.roundtrip_archive(archive_path, BOUNDED_ROOT, progress,
            expected_archive_sha=item['archiveSha256'])
    else:
        proof = archive.restore_archive(archive_path, destination, progress)
    if proof['archiveSha256'] != item['archiveSha256']:
        raise ValueError('Restored compressed archive hash differs from published proof')
    files, dirs, signature = archive._snapshot(source)
    if signature != item['sourceSignature']:
        raise ValueError('Original source changed since archive creation')
    restored = Path(proof['campaignPath'])
    check_exclusion(restored)
    if (restored / 'conditions').exists() and not (source / 'conditions').exists():
        raise ValueError('Unexpected extra conditions layer in restored archive')
    if bounded:
        manifest = read(archive_path.parent / archive.MANIFEST_NAME)
        archived_files = {x['path'] for x in manifest['files']}
        direct_groups = [p for p in restored.iterdir()
            if p.is_dir() and (p.name + '/group.json') in archived_files]
        batch = read(source / 'batch.json') if (source / 'batch.json').is_file() else None
    else:
        direct_groups = [p for p in restored.iterdir() if p.is_dir() and (p / 'group.json').is_file()]
        batch = read(restored / 'batch.json') if (restored / 'batch.json').is_file() else None
    if batch and len(direct_groups) != len(batch.get('jobs', [])):
        raise ValueError('Restored planned group count differs from batch')
    proof.update(testCompletedAt=now(), originalSourceUnchanged=True,
        directGroups=len(direct_groups), plannedGroups=len(batch['jobs']) if batch else None,
        singleCampaignRoot=True, noExtraConditionsLayer=not (restored / 'conditions').exists())
    save(OUT / 'restore_proofs' / f'{number:03d}.json', proof)
    if not bounded:
        cleanup_verified_restore(destination, proof)
    else:
        workspace = archive._no_reparse_ancestors(proof['workspace'])
        if (workspace.parent != BOUNDED_ROOT or not workspace.name.startswith('roundtrip_')
                or not proof.get('restoredEveryFileToDiskAndReadBack')
                or not (workspace / '.roundtrip-proof.json').is_file()):
            raise ValueError('Refusing cleanup without an owned bounded recovery proof')
        for base, names, leaves in os.walk(workspace, followlinks=False):
            for name in names + leaves:
                archive._no_reparse_ancestors(Path(base) / name)
        shutil.rmtree(workspace)
    item.update(state='complete', completedAt=now(), restoreVerified=True,
        restoreProof=str(OUT / 'restore_proofs' / f'{number:03d}.json'),
        directGroups=proof['directGroups'], plannedGroups=proof['plannedGroups'],
        temporaryRestoredCopyRemoved=True)
    save(PLAN, plan)
    print(json.dumps({'event': 'complete', 'number': number, 'files': item['fileCount'],
        'sourceBytes': item['sourceBytes'], 'archiveBytes': item['archiveBytes']}, ensure_ascii=True), flush=True)


def main():
    if sys.version_info < (3, 14):
        raise RuntimeError('Run the offline completion runner with Python 3.14')
    token = archive._acquire_lock(OUT / 'completion.lock')
    if not token:
        raise RuntimeError('An offline completion runner is already active')
    plan = None
    try:
        plan = read(PLAN)
        prepare(plan)
        if not plan.get('ordered'):
            # Publish one small verifiable result first, then process the largest.
            plan['campaigns'].sort(key=lambda x: (
                0 if str(x['source']).startswith(str(PROJECT / 'raw_data')) else
                1 if '2026-11-27_12-43-59_' in x['source'] else
                2 if '2026-11-26_17-48-42_' in x['source'] else 3, x['source']))
            plan['ordered'] = True
        plan.update(state='running', runnerPid=os.getpid())
        save(PLAN, plan)
        for number, item in enumerate(plan['campaigns'], 1):
            run_task(plan, item, number)
        verify_duplicate_payloads(plan)
        for number, item in enumerate(plan['campaigns'], 1):
            run_task(plan, item, number)
        plan.update(state='complete', completedAt=now(),
            totals={'archives': len(plan['campaigns']), 'files': sum(x['fileCount'] for x in plan['campaigns']),
                'sourceBytes': sum(x['sourceBytes'] for x in plan['campaigns']),
                'archiveBytes': sum(x['archiveBytes'] for x in plan['campaigns'])})
        save(PLAN, plan)
        print(json.dumps({'event': 'all-complete', 'totals': plan['totals']}, ensure_ascii=True), flush=True)
    except Exception as error:
        if plan is not None:
            plan.update(state='error', error=str(error), failedAt=now())
            save(PLAN, plan)
        raise
    finally:
        archive._release_lock(OUT / 'completion.lock', token)


if __name__ == '__main__':
    main()
