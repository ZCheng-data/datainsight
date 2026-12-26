"""F: preflight byte identity, independent replay and per-process read observations."""
import argparse
from contextlib import contextmanager, ExitStack
import io
import json
import multiprocessing as mp
import os
from pathlib import Path
import sys
from unittest.mock import patch

import duckdb
import test_coverage_readiness as e
import test_coverage_planning as b
import test_coverage_execution as x
import test_coverage_registration as c
import test_coverage_admission as d
import test_public_evidence as public
from datainsight import analysis as a, feasibility as f, coverage_registration as reg, planning as p

ROOT, put, sha, read = public.ROOT, public.put, public.sha, b.read
F = ROOT/'preflight'
ENCODING = 'coverage_profile_encoding'
TARGET = 'summary-evidence.json'
NAMES = ('profile.json', TARGET, 'diagnosis.json', 'decision.json')
RUNS = {}


def counts(record):
    paths = [path for path,mode in record['events'] if mode in ('r','rb')]
    return dict(total=len(paths),unique=len(set(paths)),
                selected=[sum(path.endswith('/'+name) for path in paths) for name in NAMES])


def collect(root):
    results = {'formal':counts(read(root/'admission/stops/deny_da.json'))}
    for name in ('small','repeat','high','again','long','large','memory','timeout'):
        parent = read(root/'readiness/runs'/('e_'+name+'.json'))
        child = read(root/'readiness'/('injections' if name=='timeout' else 'children')/('e_'+name+'.json'))
        results[name] = dict(parent=counts(parent),child=counts(child),seconds=parent['end']-parent['start'],
                             reason=parent['reason'],result=parent.get('result'))
    return results


def variant(grant, name, filename, transform):
    pin,root,target,legacy,version = grant
    base = legacy.parent.parent
    folder = base.with_name('fv-'+name)
    raw = legacy.with_name(filename).read_bytes()
    changed = transform(raw)
    assert changed!=raw and f.parse(changed)==f.parse(raw)
    updates = {filename:changed}
    if filename.endswith('-result.json'):
        evidence = filename.replace('-result','-evidence')
        doc = read(legacy.with_name(evidence))
        assert doc['result_sha256']==sha(raw)
        updates[evidence] = f.encoded(dict(doc,result_sha256=sha(changed)))
    for path in base.rglob('*'):
        if path.is_file():
            put(folder/path.relative_to(base),updates.get(path.name,path.read_bytes()))
    put(F/'variants'/(name+'.json'),dict(file=filename,before=sha(raw),after=sha(changed),
        bytes=[len(raw),len(changed)],same_value=True,updated=list(updates),files=e.files(folder)))
    return pin,root,target,folder/legacy.parent.name/legacy.name,version


@contextmanager
def no_execution(label):
    with ExitStack() as stack:
        db = [stack.enter_context(patch.object(duckdb,attr,side_effect=AssertionError('unexpected query')))
              for attr in ('connect','sql','execute')]
        spawn = stack.enter_context(patch.object(mp.get_context('spawn'),'Process',side_effect=AssertionError('spawn')))
        stack.enter_context(b.no_source_probes())
        x.EVENTS.clear()
        x.PHASE = 'planning'
        try:
            yield
        finally:
            x.PHASE = ''
        assert not b.BLOCKED and not spawn.call_count and not any(q.call_count for q in db)
        assert not any(path.lower().endswith('.csv') for path,_ in x.EVENTS)
        put(F/'guards'/(label+'.json'),dict(events=x.EVENTS.copy(),probes=b.BLOCKED,
                                          spawn=spawn.call_count,database=[q.call_count for q in db]))


def location_checks(small):
    expected = {
        'size':(TARGET,'file_missing_or_size_boundary','超过 131072 字节上限','文件大小限制'),
        'fingerprints':('fingerprints.json','inconsistent_fingerprints','一致性检查未通过','前后指纹'),
        'status':('profile.json','legacy_acceptance_mismatch','画像状态不符合','成功状态'),
        'version':('profile.json','legacy_acceptance_mismatch','数据版本与验收依据不符','数据版本')}
    results = {}

    def check(label,reply,filename,reason,issue,action):
        assert reply['exit_status']==2 and reply['reason_code']==reason
        assert reply['phase']=='input_validation' and reply['object']==filename
        assert issue in reply['actual'] and action in reply['next_step']
        assert '保留原件' in reply['next_step'] and not reply['failure_evidence_persisted']
        assert not (f.OUTPUT/label).exists()
        for value in (str(ROOT),small[4],'DO_NOT_ECHO','computed_pending_finalization','0'*64):
            assert value not in str(reply)
        results[label] = reply

    for key,spec in expected.items():
        # Check the original E command and replay its exact new fixture through local selection.
        record = read(e.E/'upstream/cli'/('e_'+key+'.json'))
        assert record['exit_status']==2 and not record['stderr']
        check('e_'+key,json.loads(record['stdout']),*spec)
        name = 'f_location_'+key
        legacy = small[3]
        folder = legacy.parent.parent.with_name('evariant-'+key)
        d.RUNS[name] = (*small[:3],folder/legacy.parent.name/legacy.name,small[4])
        with d.source(name),no_execution(name):
            check(name,b.diagnose(name,reason=spec[1]),*spec)

    def remove_field(raw):
        doc = json.loads(raw)
        if filename=='fingerprints.json':
            if nested:
                del doc['before']['sha256']
            else:
                del doc['consistent']
        elif filename.endswith('-result.json'):
            doc[0].pop(next(iter(doc[0])))
        else:
            del doc['template_version']
        return f.encoded(doc)

    names = [metric+'-'+kind+'.json' for metric in ('summary','columns','behaviours')
             for kind in ('evidence','result')] + ['fingerprints.json']*2
    for i,filename in enumerate(names):
        name = 'f_structure_'+str(i)
        nested = i==7
        d.RUNS[name] = e.variant(small,name,filename,remove_field)
        with d.source(name),no_execution(name):
            reason = 'invalid_object_keys'
            check(name,b.diagnose(name,reason=reason),filename,reason,'字段结构不匹配','格式')
    put(F/'locations.json',results)


def cases(small):
    cases = [metric+'-'+kind+'.json' for metric in ('summary','columns','behaviours')
             for kind in ('evidence','result')] + ['fingerprints.json']
    for i,filename in enumerate(cases):
        name = 'f_bytes_'+str(i)
        grant = variant(small,name,filename,lambda raw:raw.replace(b'\n',b'\r\n') if i%2==0 else b' '+raw)
        d.RUNS[name] = grant
        with d.source(name), no_execution(name):
            reply = b.diagnose(name,reason=ENCODING)
            assert reply['object']==filename and '保留原件' in reply['next_step']
            assert not (f.OUTPUT/(name+'_accept')).exists() and not (a.OUTPUT/('keep_'+name)).exists()
            assert not (a.OUTPUT/('run_'+name)).exists()
        if not i:
            legacy = grant
    other = variant(small,'f_other','duplicates-evidence.json',lambda raw:b' '+raw)
    d.RUNS['other'] = other
    with d.source('other'),no_execution('f_other'):
        b.diagnose('f_other')
        f.load_diagnosis(f.OUTPUT/'f_other/diagnosis.json',require_coverage=True)
    # Build only the historical inputs with E's missing preflight. All checks below
    # run after restoration, using the original decision and manifest bytes.
    with d.source('f_bytes_0'),no_execution('f_historical'):
        with patch.object(f,'check_reconstruction',return_value=None):
            review = c.chain('f_history')
            receipt = x.strategy('keep_f_history',review)
        ref = f.relative(legacy[3].with_name(TARGET))
        bound = [item['sha256'] for item in read(receipt.with_name('bindings.json'))['files'] if item['path']==ref]
        assert bound==[sha((ROOT/ref).read_bytes())]
        for check,path in [(f.verify_decision,f.OUTPUT/'f_history_accept/decision.json'),
                           (p.verify_review,review),(a.load_strategy,receipt)]:
            try:
                check(path)
            except f.BoundaryError as exc:
                assert str(exc)==ENCODING and exc.details['object']==TARGET
            else:
                raise AssertionError('stale input accepted')
        folder = x.execute('f_old_stop',receipt,ENCODING)
        assert not folder.exists() and not a.WORKER_OBSERVATION
        put(F/'historical.json',dict(bound=bound,ref=ref,checks=['S2','S3','strategy','execute'],reason=ENCODING))
    with patch.object(reg,'local',return_value=False),c.binding(legacy),no_execution('f_rehearsal'):
        b.diagnose('f_rehearsal',reason=ENCODING)


def replay(small):
    d.RUNS['normal'] = small
    with d.source('normal'),no_execution('replay'):
        review = c.chain('f_replay')
        receipt = x.strategy('keep_f_replay',review)
        before,_ = a.load_strategy(receipt)
        context = p.load_s2_accept(f.OUTPUT/'f_replay_accept/decision.json',explicit=True)
        target = f.LEGACY.with_name(TARGET)
        raw = target.read_bytes()
        changed = raw[:-1]+b' '
        assert changed!=raw and json.loads(changed)==json.loads(raw)
        # Only this run's synthetic file is touched. Retain both generations.
        put(F/'replay/original.bin',raw)
        put(F/'replay/changed.bin',changed)
        info = target.stat()
        def replace(data):
            target.write_bytes(data)
            os.utime(target,ns=(info.st_atime_ns,info.st_mtime_ns))
            assert target.stat().st_mtime_ns==info.st_mtime_ns and target.stat().st_size==info.st_size
        outcomes = {}
        def reject(key,reason,op,*args):
            try:
                op(*args)
            except f.BoundaryError as error:
                assert str(error)==reason,(key,str(error))
                outcomes[key] = reason
            else:
                raise AssertionError(key)
        x.execute('f_before',receipt,d.DENY)
        try:
            replace(changed)
            x.execute('f_changed',receipt,ENCODING)
            reject('stale',ENCODING,p.build_candidate_plans,context,p.registry_for(context))
            reject('plain','unverified_context',p.build_candidate_plans,dict(context),p.registry_for(context))
        finally:
            replace(raw)
        # Change only the second read in one reconstruction, without changing
        # the first parsed object or the stored manifest.
        original = Path.open
        hits = []
        def change(path,*args,**kwargs):
            if path==target:
                hits.append(len(hits)+1)
                if len(hits)>1:
                    return io.BytesIO(changed)
            return original(path,*args,**kwargs)
        with patch.object(Path,'open',change):
            reject('mixed','verification_input_changed',a.load_strategy,receipt)
        assert len(hits)==2 and a.load_strategy(receipt)[0].bindings==before.bindings
        x.execute('f_restored',receipt,d.DENY)
        put(F/'replay/checks.json',dict(outcomes=outcomes,hits=hits,size=info.st_size,mtime=info.st_mtime_ns,
            original=sha(raw),changed=sha(changed),restored=sha(target.read_bytes())))


@contextmanager
def overlay(mapping, hits):
    original = Path.open
    def substitute(path,*args,**kw):
        if path in mapping:
            hits.append(f.relative(path))
            return original(mapping[path],*args,**kw)
        return original(path,*args,**kw)
    with patch.object(Path,'open',substitute):
        yield


def child(grant,run,label,mapping,*args):
    hits = []
    with overlay(mapping,hits):
        e.child(grant,run,label,'upstream' if mapping else 'normal',*args)
    put(F/'child'/(label+'.json'),hits)


def fault(small,mode,reason):
    name = 'f_'+mode
    with c.binding(small),no_execution(name):
        review = c.chain(name)
        receipt = x.strategy('keep_'+name,review)
        initial,policy = a.load_strategy(receipt)
    run = (sha(review.read_bytes()),sha(receipt.read_bytes()))
    mapping = {}
    if mode=='strategy':
        terminal = receipt.with_name('final-status.json')
        final = read(terminal)
        raw = f.encoded(dict(read(receipt),actor='alternate'))
        final['required_hashes']['strategy.json'] = sha(raw)
        for target,data in [(receipt,raw),(terminal,f.encoded(final))]:
            mapping[target] = F/mode/target.name
            put(mapping[target],data)
    else:
        target = small[3].with_name(TARGET)
        mapping[target] = F/mode/TARGET
        put(mapping[target],target.read_bytes()+b' ')
    ctx = mp.get_context('spawn')
    factory = ctx.Process
    original = a.supervised
    hits = []
    def spawn(**kw):
        assert kw['target'] is a._worker
        return factory(target=child,args=(small,run,name,mapping if mode=='child' else {},*kw['args']))
    with c.binding(small,run),patch.object(ctx,'Process',spawn),ExitStack() as stack:
        def supervise(*args):
            result = original(*args)
            assert mode!='child' and result['query_count']==3
            stack.enter_context(overlay(mapping,hits))
            return result
        stack.enter_context(patch.object(a,'supervised',supervise))
        folder = x.execute(name,receipt,reason)
    worker = read(e.E/'children'/(name+'.json'))
    observed = read(F/'child'/(name+'.json'))
    assert a.WORKER_OBSERVATION['reaped'] and worker['pid']==a.WORKER_OBSERVATION['pid']
    if mode!='strategy':
        assert read(folder/'final-status.json')['object']==TARGET
    assert not (folder/'report.md').exists() and not mp.active_children()
    if mode=='child':
        assert observed and not hits and worker['queries']==0
        assert not any(path.endswith('.csv') for path,_ in worker['events'])
    else:
        assert hits and not observed and worker['queries']==3
    RUNS[name] = dict(queries=worker['queries'],pid=worker['pid'],hits=hits,child=observed,
                      reason=reason,residual=e.files(folder),worker=a.WORKER_OBSERVATION)
    x.verify('verify_'+name,folder,'both','run_failed')
    with c.binding(small),b.no_source_probes():
        restored,latest = a.load_strategy(receipt)
        assert restored.bindings==initial.bindings and latest.value==policy.value
        RUNS[name]['restored'] = True


def isolated(batch):
    e.isolated(batch)
    prior = read(e.E/'audit.json')
    assert prior['queries']==18 and prior['processes']==8 and len(prior['unchanged'])==6
    assert prior['profile_queries']==65 and prior['upstream']['e_crlf']==2
    old_cli,old_upstream = set(x.COMMANDS),set(b.CAPTURES)
    x.D,b.B = F,F/'upstream'
    small = (d.PIN,ROOT,c.SOURCE/'small.csv',ROOT/'outputs/W1-B/eaccepted-small/ep-small/profile.json',
             prior['inputs']['small']['version'])
    before = e.files(small[3].parent.parent)
    with patch.object(f,'environment',return_value=read(ROOT/'b1/audit.json')['environment']):
        location_checks(small)
        cases(small)
        replay(small)
        with patch.object(reg,'local',return_value=False):
            fault(small,'child',ENCODING)
            fault(small,'parent',ENCODING)
            fault(small,'strategy','strategy_changed_during_execution')
    assert reg.local() and not reg.active() and not mp.active_children() and not b.BLOCKED
    assert before==e.files(small[3].parent.parent)
    assert all(x.identity(path)==identity for path,identity in e.PACKAGES.items())
    assert all(sha((c.SOURCE/(key+'.csv')).read_bytes())==s['version'] for key,s in e.SAMPLES.items())
    put(F/'audit.json',dict(loaded=x.loaded(),profile=before,upstream={k:v for k,v in b.CAPTURES.items() if k not in old_upstream},
        commands={k:v for k,v in x.COMMANDS.items() if k not in old_cli},faults=RUNS,
        queries=sum(r['queries'] for r in RUNS.values()),workers=len(RUNS),probes=b.BLOCKED,
        restored=True,unchanged=prior['unchanged']))
    print('F complete',len(b.CAPTURES)-len(old_upstream),len(x.COMMANDS)-len(old_cli),len(RUNS),flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch',required=True,choices=[public.BATCH])
    parser.add_argument('--isolated',action='store_true')
    args = parser.parse_args()
    environment = public.environment()
    if args.isolated:
        assert ROOT.parts[-3:]==('outputs','_scratch',args.batch)
        put(ROOT/'runtime.json',environment)
        isolated(args.batch)
        return 0
    code = public.assemble(args.batch)
    out = ROOT/'outputs'/args.batch
    tree = ROOT/'outputs/_scratch'/args.batch
    inventory = read(out/'inventory.json')
    assert len(inventory)==40 and inventory==read(tree/'inventory.json')
    for path,digest in inventory.items():
        assert sha((ROOT/path).read_bytes())==digest==sha((tree/path).read_bytes())
    put(out/'launch.json',dict(argv=sys.argv,environment=environment,exit_status=code))
    if code==0:
        put(out/'observations.json',dict(names=NAMES,observations=collect(tree)))
    return code


if __name__=='__main__':
    raise SystemExit(main())
