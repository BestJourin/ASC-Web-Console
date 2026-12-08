"""Finalize only organization metadata after the E history rename audit."""
from pathlib import Path
from collections import Counter
import json
import shutil
from asc_test.storage import run_storage as storage
from tools.history.reorganize_e_history import ROOT, OUT, PLAN, read, save, now, sha


def main():
    plan = read(PLAN)
    if plan['phase'] != 'complete' or any(x['state'] != 'verified' for x in plan['moves']):
        raise RuntimeError('All directory moves must finish before metadata finalization')
    audit = read(OUT / 'independent_final_audit.json')
    config = Path('storage-config.json')
    config_sha = sha(config)
    index = read(ROOT / storage.INDEX_NAME)
    backup = OUT / 'before_finalization'
    backup.mkdir(exist_ok=True)
    if not (backup / 'storage-index.json').exists():
        shutil.copy2(ROOT / storage.INDEX_NAME, backup / 'storage-index.json')
    with storage._locked(ROOT):
        for info in plan['standalone']:
            identity = info['id']
            collection = identity + '_collection'
            parent, group = Path(info['path']), Path(info['groupPath'])
            original = group / storage.SIDECAR_NAME
            evidence = backup / (identity + '.storage.json')
            if not evidence.exists():
                shutil.copy2(original, evidence)
            child = read(original)
            child.update(campaignId=collection, physicalLayout=storage.SIMPLE_LAYOUT)
            storage._atomic_json(original, child)
            storage._atomic_json(parent / storage.SIDECAR_NAME, {
                'layoutVersion': storage.LAYOUT_VERSION, 'logicalId': collection,
                'kind': 'manual', 'campaignId': collection,
                'physicalLayout': storage.SIMPLE_LAYOUT, 'organizationalContainer': True,
                'description': '单组历史测试的组织目录，不是新的测量或批次。'})
            index['entries'][identity]['campaignId'] = collection
            index['entries'][collection] = {'path': parent.relative_to(ROOT).as_posix(),
                'kind': 'manual', 'campaignId': collection}
            run = read(group / 'run.json')
            doc = {'schemaVersion': 1, 'logicalId': identity, 'campaignId': collection,
                'ordinal': 1, 'status': run.get('status'), 'actualStatus': run.get('status'),
                'completedCaptures': len(run.get('captures', [])),
                'actualStartedAt': run.get('startedAt'), 'actualEndedAt': run.get('endedAt'),
                'actualPath': str(group), 'settings': run.get('settings', {}),
                'firstCode': run.get('firstCode'), 'lastCode': run.get('lastCode'),
                'description': '原有单次扫阈值测试；组织层新增，run.json及波形保持原样。'}
            storage._atomic_json(group / storage.GROUP_NAME, doc)
            summary = read(parent / '单次测试说明.json')
            summary.update(campaignId=collection, originalRunLogicalId=identity,
                directoryRole='organizational-container',
                actualStatus=run.get('status'), actualCompletedCaptures=len(run.get('captures', [])))
            storage._atomic_json(parent / '单次测试说明.json', summary)
        storage._atomic_json(ROOT / storage.INDEX_NAME, index)
    # Reuse the application mirror logic; original run/batch files stay read-only.
    for info in plan['batches']:
        parent = Path(info['path'])
        for detail in info['groups']:
            if detail['runManifest'] is not None:
                group = parent / detail['name']
                storage.sync_run_group(group, read(group / 'run.json'))
            elif detail.get('sourceMissing'):
                group = parent / detail['name']
                doc = read(group / storage.GROUP_NAME)
                doc.update(status='source-missing', actualStatus='source-missing',
                    sourceMissing=True, note='旧计划存在运行编号，但整理前E盘未找到源目录；不能视为已保存。')
                storage._atomic_json(group / storage.GROUP_NAME, doc)
        statuses = Counter(j['status'] for j in info['manifest']['jobs'])
        captures = sum(len(g['runManifest'].get('captures', [])) for g in info['groups'] if g['runManifest'] is not None)
        text = (f"整理后目录：{parent.name}\n"
            f"计划 {len(info['groups'])} 组，实际存在 {sum(g['runManifest'] is not None for g in info['groups'])} 个运行目录，共 {captures} 次阈值采集。\n"
            f"原计划状态：{dict(statuses)}。状态原样保留，不代表目前正在运行。\n"
            '本轮下面直接是第001组、第002组等；code目录对应组内不同阈值，不是另一次大测试。\n'
            '目录时间是原计划时间；实际开始/结束看group.json或run.json。PGA倍数为标称值，输入为设定Vpp；mV为阈值标签。\n'
            '没有run.json的组只有计划/跳过记录，不能当作已采波形；跳过原因见group.json。\n'
            '原run.json、batch.json、CSV、截图均未改写。旧README保留；当前位置以本说明和根目录整理位置对照.json为准。\n'
            '本次只整理E盘历史目录，没有重新压缩；旧压缩任务未恢复，新采集仍在D盘。\n')
        (parent / 'README_整理后说明.txt').write_text(text, encoding='utf-8')
    for info in plan['standalone']:
        parent = Path(info['path'])
        (parent / 'README_整理后说明.txt').write_text(
            f"本目录是一轮单组测试，下面只有一个第001组：{Path(info['groupPath']).name}\n"
            '两层分别是一轮测试和该轮的组，与大测试布局一致。源数据在该组的code目录里。\n'
            '原始run.json和波形保持不变；本次未重新压缩，未启动仪器。\n', encoding='utf-8')
    old_index = read(OUT / 'original.storage-index.json')
    exclusions = {}
    analysis_moves = {Path(m['source']).name: m for m in plan['moves'] if m['role'] == 'analysis'}
    for identity, entry in old_index['entries'].items():
        if identity in index['entries']:
            continue
        if identity in analysis_moves:
            exclusions[identity] = {'reason': 'analysis-relocated-outside-measurement-root',
                'originalEntry': entry, 'destination': analysis_moves[identity]['destination']}
        else:
            old_path = ROOT / entry['path']
            if old_path.exists():
                raise RuntimeError('Unaccounted existing old index entry: ' + identity)
            exclusions[identity] = {'reason': 'stale-reference-source-absent-before-this-reorganization',
                'originalEntry': entry, 'note': '原索引遗留引用，初始目录清单中无对应源目录，本次未删除该数据。'}
    save(OUT / 'index_identity_accounting.json', {
        'oldEntryCount': len(old_index['entries']), 'newEntryCount': len(index['entries']),
        'retainedOldIds': sorted(set(old_index['entries']) & set(index['entries'])),
        'excludedReferences': exclusions})
    save(OUT / 'final_index.json', index)
    mapping = read(ROOT / '整理位置对照.json')
    mapping.update(finalizedAt=now(), directoryIndexEntries=len(index['entries']),
        canonicalBatches=[{'id': b['id'], 'path': b['path'], 'plannedGroups': len(b['groups'])} for b in plan['batches']],
        standaloneContainers=[{'id': x['id'], 'path': x['path'], 'groupPath': x['groupPath']} for x in plan['standalone']],
        staleReferences=exclusions, historicalArchivesRecreated=False)
    save(ROOT / '整理位置对照.json', mapping)
    (ROOT / 'README_目录说明.txt').write_text(
        'E盘历史数据已经按：一轮测试 → 第001组等条件 → code阈值源数据，完成归拢。\n'
        '根目录10轮：6个批量计划、4个单组测试。批量计划共376组；其中只有82个组有运行数据。\n'
        '全部实际运行共86组、11493次记录采集；四路CSV、capture.json及assessment.json齐全。\n'
        '有132次缺截图，按用户要求缺图也算完成；历史单组测试有1轮原状态为中止。\n'
        '11月27日78组大测试：66组实际采集、12组按规则跳过，9952次阈值采集。\n'
        '11月26日16档PGA对比：16组实际采集，1025次阈值采集。另有4个旧队列仅有计划没有实际波形。\n'
        '第xxx组目录存在不等于已经采到；请看group.json和run.json。目录时间为计划创建时间，实际时间看JSON。\n'
        'PGA为寄存器码和标称倍数；输入为设定Vpp/频率；阈值码为十六进制，mV为标称标签；偏置百分比不是实测功耗。\n'
        '重复/未完成旧副本保留于：' + plan['backupRoot'] + '\n'
        '独立分析结果位于：E:/analysis；PGA对比轮内部原有analysis目录继续保留。\n'
        '原始波形、截图、run.json、batch.json内容未改。位置映射见整理位置对照.json；每轮另有README_整理后说明.txt。\n'
        '本次不重新压缩旧数据，旧压缩任务没有恢复；新采集仍保存到D:/ASC-Web-Console/raw_data。\n', encoding='utf-8')
    if sha(config) != config_sha:
        raise RuntimeError('Active capture config changed during finalization')
    plan.update(finalizedAt=now(), indexedMeasurements=len(index['entries']),
        metadataFinalization='standalone-organizational-containers-and-guides',
        indexAccountingFile=str(OUT / 'index_identity_accounting.json'))
    save(PLAN, plan)
    print(json.dumps({'phase': plan['phase'], 'indexEntries': len(index['entries']),
        'standaloneContainers': len(plan['standalone']), 'excludedOldReferences': exclusions,
        'activeCaptureConfigUnchanged': True}, ensure_ascii=True))


if __name__ == '__main__':
    main()
