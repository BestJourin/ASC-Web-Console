"""Offline same-volume E history grouping; never deletes or rewrites raw data."""
from pathlib import Path
from datetime import datetime, timezone
from collections import defaultdict, Counter
import argparse
import hashlib
import json
import os
import shutil
import stat
import time
from asc_test.storage import run_storage as storage
from asc_test.storage.run_folder_guide import write_folder_guide

PROJECT=Path(__file__).resolve().parents[2]
ROOT=Path('E:/runs')
OUT=PROJECT/'reports'/'20261130_e_reorganization'
PLAN=OUT/'plan.json'

def now():return datetime.now(timezone.utc).isoformat()
def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))
def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.tmp')
    with temp.open('w',encoding='utf-8')as f:
        json.dump(value,f,ensure_ascii=False,indent=2);f.write(chr(10));f.flush();os.fsync(f.fileno())
    os.replace(temp,path)
def sha(path):
    h=hashlib.sha256()
    with path.open('rb')as f:
        for b in iter(lambda:f.read(4*1024*1024),b''):h.update(b)
    return h.hexdigest()
def safe(path):
    path=Path(os.path.abspath(path))
    if path.drive.upper()!='E:' or path==Path('E:/'):raise ValueError('Only E subdirectories can move')
    for part in (path,*path.parents):
        if part.exists():
            s=part.lstat()
            if stat.S_ISLNK(s.st_mode)or getattr(s,'st_file_attributes',0)&0x400:raise ValueError('Refusing link/junction '+str(part))
    return path
def walk_error(error):raise error
def snapshot(path):
    files=[];dirs=[]
    for base,names,leaves in os.walk(path,onerror=walk_error):
        for name in sorted(names):
            p=safe(Path(base)/name);dirs.append(p.relative_to(path).as_posix())
        for name in sorted(leaves):
            p=safe(Path(base)/name);s=p.stat();item={'path':p.relative_to(path).as_posix(),'bytes':s.st_size,'mtimeNs':s.st_mtime_ns,'inode':s.st_ino,'device':s.st_dev}
            if name in ('run.json','batch.json','.storage.json'):item['sha256']=sha(p)
            files.append(item)
    return {'files':files,'directories':dirs,'bytes':sum(f['bytes']for f in files),'fileCount':len(files)}
def verify(path,proof):
    for item in proof['files']:
        p=path/item['path'];s=p.stat()
        if(s.st_size,s.st_mtime_ns,s.st_ino,s.st_dev)!=(item['bytes'],item['mtimeNs'],item['inode'],item['device']):raise RuntimeError('Moved file identity/size/time differs '+str(p))
        if item.get('sha256')and sha(p)!=item['sha256']:raise RuntimeError('Moved manifest bytes differ '+str(p))
    for d in proof['directories']:
        if not(path/d).is_dir():raise RuntimeError('Moved directory missing '+d)
def identity(path,manifest):
    if(path/'.storage.json').is_file():return read(path/'.storage.json')['logicalId']
    return manifest.get('id')or manifest.get('runName')or path.name
def add(plan,src,dst,role,**extra):
    src,dst=safe(src),safe(dst)
    if dst.exists():raise FileExistsError(str(dst))
    item={'number':len(plan['moves'])+1,'source':str(src),'destination':str(dst),'role':role,'state':'planned',**extra}
    plan['moves'].append(item)
def build():
    stamp=datetime.now().strftime('%Y%m%d_%H%M%S')
    plan={'version':1,'createdAt':now(),'sourceRoot':str(ROOT),'backupRoot':str(Path('E:/')/('历史副本_整理前_'+stamp)),'analysisRoot':'E:/analysis','moves':[],'batches':[],'standalone':[],'phase':'planned'}
    batches=defaultdict(list);runs=defaultdict(list);analysis=[]
    parents=list(ROOT.iterdir())
    for p in parents:
        if not p.is_dir():continue
        if(p/'batch.json').is_file():
            m=read(p/'batch.json');batches[m['id']].append((p,m))
        elif(p/'run.json').is_file():
            m=read(p/'run.json');runs[identity(p,m)].append((p,m))
        else:analysis.append(p)
    for batch_id,options in sorted(batches.items()):
        options.sort(key=lambda pair:(len(list(pair[0].iterdir())),(pair[0]/'conditions').is_dir()),reverse=True)
        parent,m=options[0];dest=ROOT/storage.batch_folder_name(batch_id,m)
        info={'id':batch_id,'oldPath':str(parent),'path':str(dest),'manifest':m,'groups':[]}
        for duplicate,_ in options[1:]:add(plan,duplicate,Path(plan['backupRoot'])/('重复批次_'+duplicate.name),'duplicate-batch')
        nested=parent/'conditions'
        for ordinal,job in enumerate(m.get('jobs',[]),1):
            run_id=job.get('runName');candidates=list(runs.get(run_id,[]))if run_id else []
            if run_id and nested.is_dir():
                for child in nested.iterdir():
                    if(child/'run.json').is_file():
                        r=read(child/'run.json')
                        if identity(child,r)==run_id or r.get('batchContext')=={'batchId':batch_id,'jobId':job['id']}:candidates.append((child,r))
            name=storage._condition_folder_name(ordinal,storage._measurement_time(batch_id,m),job)
            group={'jobId':job['id'],'ordinal':ordinal,'name':name,'runId':run_id,'runManifest':None}
            if candidates:
                # Full flat originals outrank prior incomplete nested copies.
                candidates.sort(key=lambda pair:(pair[0].parent==ROOT,len(list(pair[0].iterdir()))),reverse=True)
                source,run=candidates[0];group['runManifest']=run
                add(plan,source,parent/name,'group',batchId=batch_id,jobId=job['id'],logicalId=run_id)
                for duplicate,_ in candidates[1:]:add(plan,duplicate,Path(plan['backupRoot'])/(batch_id+'_旧分组副本')/duplicate.name,'duplicate-group')
                runs.pop(run_id,None)
            elif run_id:group['sourceMissing']=True
            info['groups'].append(group)
        add(plan,parent,dest,'batch',logicalId=batch_id)
        plan['batches'].append(info)
    for run_id,options in sorted(runs.items()):
        options.sort(key=lambda pair:(pair[0]/'.storage.json').is_file(),reverse=True)
        source,m=options[0]
        if m.get('batchContext'):raise RuntimeError('Orphan batch child '+run_id)
        when=storage._measurement_time(run_id,m);dest=ROOT/f'{when:%Y-%m-%d_%H-%M-%S}_T06单组测试_1组'
        name=storage._condition_folder_name(1,when,m)
        add(plan,source,dest/name,'standalone-group',logicalId=run_id)
        for duplicate,_ in options[1:]:add(plan,duplicate,Path(plan['backupRoot'])/('重复单组_'+duplicate.name),'duplicate-standalone')
        plan['standalone'].append({'id':run_id,'path':str(dest),'groupPath':str(dest/name),'manifest':m})
    for p in analysis:
        if 'analysis'not in p.name.lower():raise RuntimeError('Unknown source directory requires inspection '+str(p))
        dest=Path(plan['analysisRoot'])/p.name.replace('_analysis','')
        add(plan,p,dest,'analysis')
    return plan
def move_all(plan):
    for item in plan['moves']:
        if item['state']=='verified':continue
        source,dest=Path(item['source']),Path(item['destination']);proof_path=OUT/'proofs'/f"{item['number']:03d}.json"
        if not proof_path.exists():
            proof=snapshot(source);save(proof_path,proof);item.update(fileCount=proof['fileCount'],bytes=proof['bytes']);save(PLAN,plan)
        else:proof=read(proof_path)
        if source.exists():
            if dest.exists():raise FileExistsError('Both rename endpoints exist '+str(dest))
            dest.parent.mkdir(parents=True,exist_ok=True);safe(dest.parent);source.rename(dest)
        elif not dest.is_dir():raise FileNotFoundError(str(source))
        verify(dest,proof);item.update(state='verified',verifiedAt=now());save(PLAN,plan)
        print(json.dumps({'moved':item['number'],'role':item['role'],'files':proof['fileCount'],'bytes':proof['bytes']},ensure_ascii=True),flush=True)
    plan['phase']='moved';save(PLAN,plan)
def write_metadata(plan):
    index={'layoutVersion':1,'entries':{}}
    backup=Path(plan['backupRoot']);backup.mkdir(parents=True,exist_ok=True)
    for name in ['.storage-index.json','.storage-config.json']:
        p=ROOT/name
        if p.is_file()and not(OUT/('original'+name)).exists():shutil.copy2(p,OUT/('original'+name))
    def record(identity,path,kind,campaign,simple=False):
        old=read(path/'.storage.json')if(path/'.storage.json').is_file()else {}
        value={**old,'layoutVersion':1,'logicalId':identity,'kind':kind,'campaignId':campaign}
        if simple:value['physicalLayout']=storage.SIMPLE_LAYOUT
        if(path/'.storage.json').is_file():
            p=OUT/'original_sidecars'/(identity+'.json')
            if not p.exists():shutil.copy2(path/'.storage.json',p)if p.parent.exists()else(save(p,old))
        save(path/'.storage.json',value)
        index['entries'][identity]={'path':path.relative_to(ROOT).as_posix(),'kind':kind,'campaignId':campaign}
    for info in plan['batches']:
        path=Path(info['path']);m=info['manifest'];bid=info['id'];record(bid,path,'batch',bid,True)
        legacy_conditions=path/'conditions'
        if legacy_conditions.is_dir():
            if any(legacy_conditions.iterdir()):raise RuntimeError('Unaccounted old condition content')
            legacy_conditions.rmdir()
        for ordinal,job in enumerate(m['jobs'],1):
            detail=info['groups'][ordinal-1];group=path/detail['name'];group.mkdir(exist_ok=True)
            slot=storage._planned_fields(bid,job['id'],ordinal,job,m,storage._measurement_time(bid,m).isoformat());slot['status']=job['status']
            if job.get('skipReason'):slot['skipReason']=job['skipReason']
            if detail['runManifest']is not None:slot['runName']=detail['runId']
            if detail.get('sourceMissing'):slot['sourceMissing']=True
            save(group/storage.CONDITION_NAME,slot);doc=storage._group_document(slot,job)
            if detail['runManifest']is not None:
                run=detail['runManifest'];record(detail['runId'],group,'run',bid,True)
                doc.update(runName=detail['runId'],actualPath=str(group),actualStartedAt=run.get('startedAt'),actualEndedAt=run.get('endedAt'),actualStatus=run.get('status'),actualCompletedCaptures=len(run.get('captures',[])))
            if detail.get('sourceMissing'):doc.update(sourceMissing=True,note='原计划登记了运行，但整理时未在E盘找到对应源目录。没有生成测量数据。')
            save(group/storage.GROUP_NAME,doc)
            write_folder_guide(group,detail['runId']or job['id'],{**job,'thresholdEncoding':m.get('thresholdEncoding'),'batchContext':{'batchId':bid,'jobId':job['id']},'physicalLayout':storage.SIMPLE_LAYOUT,'plannedAt':slot['plannedAt']},'run')
        write_folder_guide(path,bid,m,'batch')
    for info in plan['standalone']:
        parent,group=Path(info['path']),Path(info['groupPath']);m=info['manifest'];record(info['id'],group,'run',info['id'])
        save(parent/'单次测试说明.json',{'logicalId':info['id'],'sourceGroup':group.name,'originalTestItem':m.get('testItem'),'captures':len(m.get('captures',[])),'originalRunManifestPreserved':True})
        write_folder_guide(group,info['id'],m,'run')
        write_folder_guide(parent,info['id'],m,'run')
    # Analysis entries no longer live in measurement root; no bogus run IDs.
    with storage._locked(ROOT):save(ROOT/storage.INDEX_NAME,index)
    save(OUT/'final_index.json',index)
    # Only empty obsolete directories are removed; no source file deletion.
    plan.update(phase='complete',completedAt=now(),indexedMeasurements=len(index['entries']));save(PLAN,plan)
    save(ROOT/'整理位置对照.json',{'createdAt':now(),'reportDirectory':str(OUT),'moves':[{k:i[k]for k in ['source','destination','role','state']}for i in plan['moves']],'duplicatesPreservedAt':plan['backupRoot'],'analysisRoot':plan['analysisRoot'],'rawFileContentsChanged':False})
    (ROOT/'README_目录说明.txt').write_text('本目录已按一轮大测试→第001组等条件→code阈值源数据整理。'+chr(10)+'重复及未完成副本未删除，保留在'+plan['backupRoot']+chr(10)+'分析结果在'+plan['analysisRoot']+chr(10)+'原始CSV、截图、run.json和batch.json内容未改；位置对照见整理位置对照.json。'+chr(10)+'新采集仍在D盘raw_data，本次不修改D盘已有数据。'+chr(10),encoding='utf-8')
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--execute',action='store_true');args=parser.parse_args();OUT.mkdir(parents=True,exist_ok=True)
    plan=read(PLAN)if PLAN.exists()else build();save(PLAN,plan)
    print(json.dumps({'phase':plan['phase'],'moves':len(plan['moves']),'batches':len(plan['batches']),'standalone':len(plan['standalone']),'backup':plan['backupRoot']},ensure_ascii=True),flush=True)
    if args.execute:
        move_all(plan);write_metadata(plan)
if __name__=='__main__':main()
