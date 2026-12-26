"""Batch E. Windows-only measurements inside a fresh synthetic rehearsal tree."""
import io
import json
from contextlib import redirect_stdout, redirect_stderr
from collections import Counter
from contextlib import contextmanager, ExitStack
import ctypes
import multiprocessing as mp
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
from time import perf_counter as clock, sleep
from unittest.mock import patch

import duckdb
import test_public_evidence as public
import test_coverage_planning as b
import test_coverage_execution as x
import test_coverage_registration as c
import test_coverage_admission as d
from datainsight import analysis as a, feasibility as f, profile
from datainsight import coverage_execution as ce, coverage_registration as reg
from datainsight.inspection import AccessPolicy, SourceRequest, validate_source

ROOT, put, sha, read = public.ROOT, public.put, public.sha, b.read
E = ROOT/'readiness'
CACHE = ROOT/'.cache/duckdb'
PACKAGES = {}
SAMPLES = {}
RUNS = {}


def files(folder):
    return {f.relative(p):dict(bytes=p.stat().st_size,sha256=sha(p.read_bytes()))
            for p in folder.rglob('*') if p.is_file()}


def cache():
    tmp = CACHE/'tmp'
    try:
        state = dict(tmp=tmp.is_dir(),extensions=(CACHE/'extensions').is_dir())
        if state['tmp']:
            sizes = [p.stat().st_size for p in tmp.rglob('*') if p.is_file()]
            state.update(count=len(sizes),bytes=sum(sizes))
        return state
    except OSError as exc:
        return dict(error=type(exc).__name__)


class Counters(ctypes.Structure):
    _fields_ = [('cb',ctypes.c_ulong),('faults',ctypes.c_ulong)] + [
        (k,ctypes.c_size_t) for k in ('peak_ws','ws','peak_paged','paged','peak_nonpaged',
                                      'nonpaged','pagefile','peak_pagefile','private')]


@contextmanager
def monitor(series, parent=False):
    info = ctypes.WinDLL('psapi',use_last_error=True).GetProcessMemoryInfo
    info.argtypes = [ctypes.c_void_p,ctypes.POINTER(Counters),ctypes.c_ulong]
    info.restype = ctypes.c_int
    done = Event()

    def sample():
        row = dict(t=clock())
        stats = Counters(cb=ctypes.sizeof(Counters))
        if info(-1,ctypes.byref(stats),stats.cb):
            row.update(peak_ws=stats.peak_ws,ws=stats.ws,private=stats.private)
        else:
            row['error'] = ctypes.get_last_error()
        if parent:
            row['cache'] = cache()
        series.append(row)

    def observe():
        while not done.wait(.05):
            sample()

    thread = Thread(target=observe)
    sample()
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()
        sample()


def trace(stack,steps,module,name):
    original = getattr(module,name)

    def measured(*args,**kwargs):
        step = dict(step=name,start=clock())
        steps.append(step)
        try:
            result = original(*args,**kwargs)
            if name=='fingerprint':
                step['value'] = result
            return result
        finally:
            step['end'] = clock()

    stack.enter_context(patch.object(module,name,measured))


def child(grant,run,name,mode,*args):
    record = dict(start=clock(),pid=os.getpid(),steps=[],samples=[],run=run,mode=mode)
    x.SOURCE = c.SOURCE
    sys.addaudithook(x.guard)
    record['loaded'] = x.loaded()
    x.PHASE = 'child'

    def inject(*args,**kwargs):
        put(E/'injections'/(name+'.json'),dict(record,at=clock(),queries=a.QUERY_COUNT,events=x.EVENTS))
        if mode=='timeout':
            sleep(200)
        raise MemoryError('synthetic connect failure')

    def observe(frame,event,arg):
        if frame.f_code.co_name=='run' and frame.f_globals.get('__name__')==ce.__name__:
            if event=='call':
                record['steps'].append(dict(step=frame.f_locals['key'],start=clock()))
            elif event=='return':
                record['steps'][-1]['end'] = clock()

    with monitor(record['samples']), c.binding(grant,run), patch.object(reg,'local',return_value=False), ExitStack() as stack:
        for module,method in ((a,'load_strategy'),(a,'fingerprint'),(ce,'calculate')):
            trace(stack,record['steps'],module,method)
        if mode in ('timeout','memory'):
            stack.enter_context(patch.object(duckdb,'connect',inject))
        sys.setprofile(observe)
        try:
            a._worker(*args)
        finally:
            sys.setprofile(None)
            x.PHASE = ''
    put(E/'children'/(name+'.json'),dict(record,end=clock(),queries=a.QUERY_COUNT,events=x.EVENTS))


def generate(key,n,u,width):
    # Each complete two-pass cycle visits all slots once per pass.
    assert n%(2*u)==0 and u%20==0
    pairs = [('pv','buy')]*3 + [('pv','fav')]*2 + [('buy','other')]*2 + [('',''),('other','other')]
    raw = bytearray()
    counts = Counter()
    for j in range(n):
        i,second = j%u,(j//u)%2
        missing = i%10==9 and second==1
        uid = '' if missing else str(i).zfill(width)
        code = pairs[i%10][second] if i%10!=9 else (('pv','buy')[(i//10)%2] if missing else '')
        counts[code or 'empty'] += 1
        raw.extend(f'{uid},21,8,{code},12\n'.encode())
    target = c.SOURCE/(key+'.csv')
    put(target,bytes(raw))
    x.VERSIONS[key] = sha(raw)
    expected = x.oracle(key)
    assert expected['records']==n and expected['universe']==u and expected['unidentified']==n//20
    assert [expected[k] for k in ('both','pv_only','buy_only','neither')]==[u*i//10 for i in (3,2,2,3)]
    SAMPLES[key] = dict(n=n,u=u,width=width,bytes=len(raw),version=sha(raw),behaviours=counts,expected=expected)
    put(E/'inputs'/(key+'.json'),SAMPLES[key])
    return target


def prepare(key,n,u,width):
    target = generate(key,n,u,width)
    version = SAMPLES[key]['version']
    original = profile.OUTPUT_POLICY.output_root/'eprepared'/('ep-'+key)
    connection = duckdb.connect
    stats = dict(before=cache(),queries=0,connections=0,samples=[])

    class ProfileConnection:
        """Forward actual DuckDB calls. Native execute can be invisible to sys.setprofile."""
        def __init__(self,db):
            self.db = db

        def execute(self,sql,*args,**kwargs):
            stats['queries'] += 1
            stats.setdefault('sql_sha256',[]).append(sha(sql.encode()))
            return self.db.execute(sql,*args,**kwargs)

        def close(self):
            self.db.close()

    def limited(*args,**kw):
        kw['config'] = dict(kw['config'],threads='1',memory_limit='256MiB')
        stats['connections'] += 1
        stats['config'] = kw['config']
        for k in ('temp_directory','extension_directory'):
            assert kw['config'][k]==a.expected_configuration()[k]
        return ProfileConnection(connection(*args,**kw))

    with monitor(stats['samples'],True), patch.object(duckdb,'connect',limited):
        stats['start'] = clock()
        source = validate_source(SourceRequest('textbook_userbehavior',target,'file',f.relative(f.CONTRACT)),
                                 AccessPolicy((),c.SOURCE,original.parent))
        profile.run_profile(source,profile.load_read_contract(),original)
        profile.verify_profile_references(original)
        assert stats['connections']==6 and stats['queries']==13
        stats.update(end=clock(),after=cache())
    folder = ROOT/'outputs/W1-B'/('eaccepted-'+key)/original.name
    for path in original.glob('*.json'):
        data = f.encoded(dict(read(path),status='success')) if path.name=='profile.json' else path.read_bytes()
        put(folder/path.name,data)
    put(folder.parent/'production-commands.json',dict(synthetic=True))
    put(folder.parent/'archive'/f.ACCEPTANCE.name,('synthetic '+version).encode())
    put(E/'profiles'/(key+'.json'),dict(stats,original=files(original),legacy=files(folder.parent)))
    return (d.PIN,ROOT,target,folder/'profile.json',version)


def inspect_package(folder,key,record,worker):
    sample = SAMPLES[key]
    a.terminal(folder,'execute')
    assert set(x.identity(folder))=={*a.report_review.FILES,'final-status.json'}
    result = read(folder/'result.json')
    evidence = read(folder/'calculation-evidence.json')
    assert len(result)==16 and f.encoded(result)==f.encoded(sample['expected'])
    assert evidence['independent']=={k:result[k] for k in ce.CHECKS}
    assert evidence['reconciliation']['independent_delta']==dict.fromkeys(ce.CHECKS,0)
    margins = read(folder/'validation.json')['metric']['profile']
    assert margins and all(result[k]==v for k,v in margins.items())
    assert evidence['dataset_version']==sample['version'] and evidence['deadline_seconds']==180
    assert evidence['configuration']==a.expected_configuration() and worker['queries']==evidence['query_count']==3
    assert record['worker']['exitcode']==0 and not record['worker']['terminated']
    fingerprints = [s['value'] for r in (record,worker) for s in r['steps'] if s['step']=='fingerprint']
    assert len(fingerprints)==3 and all(v['sha256']==sample['version'] and v['bytes_read']==sample['bytes']
                                        for v in fingerprints)
    record.update(result=result,independent=evidence['independent'],profile=margins,config=evidence['configuration'])
    PACKAGES[folder] = x.identity(folder)


def measure(key,grant,name,mode='normal'):
    record = dict(key=key,mode=mode,steps=[],samples=[],approval_start=clock())
    with c.binding(grant), b.no_source_probes():
        review = c.chain(name)
        receipt = x.strategy('keep_'+name,review)
        a.load_strategy(receipt)
    record.update(approval_end=clock(),review=f.relative(review),receipt=f.relative(receipt))
    record['upstream'] = {k['path']:(ROOT/k['path']).stat().st_size
                          for k in read(receipt.parent/'bindings.json')['files']
                          if k['path']!=f.relative(f.ACCEPTANCE)}
    record['strategy_files'] = files(receipt.parent)
    run = (sha(review.read_bytes()),sha(receipt.read_bytes()))
    folder = a.OUTPUT/('run_'+name)
    ctx = mp.get_context('spawn')
    factory = ctx.Process

    def spawn(**kw):
        assert kw['target'] is a._worker
        return factory(target=child,args=(grant,run,name,mode,*kw['args']))

    args = ['execute','--strategy',str(receipt),'--output-dir',str(folder)]
    out,err = io.StringIO(),io.StringIO()
    a.WORKER_OBSERVATION = {}
    x.EVENTS.clear()
    with c.binding(grant,run),patch.object(ctx,'Process',spawn),ExitStack() as stack:
        for method in ('start','terminate','join','kill'):
            trace(stack,record['steps'],factory,method)
        if mode=='timeout':
            stack.enter_context(patch.object(a,'DEADLINE',15))
        record.update(deadline=a.DEADLINE,run=run,argv=args)
        for module,names in [(a,'execute_verified_plan load_strategy fingerprint supervised check_context save success record_failure'),
                             (ce,'reconcile validate'),(a.cr,'render')]:
            for method in names.split():
                trace(stack,record['steps'],module,method)
        with monitor(record['samples'],True),redirect_stdout(out),redirect_stderr(err):
            x.PHASE = 'execute'
            record['start'] = clock()
            try:
                status = a.main(args)
            finally:
                record['end'] = clock()
                x.PHASE = ''
    record.update(exit_status=status,stdout=out.getvalue(),stderr=err.getvalue(),
                  worker=a.WORKER_OBSERVATION,events=x.EVENTS.copy(),artifacts=files(folder))
    put(E/'cli'/('run_'+name+'.json'),record)
    reply = json.loads(out.getvalue() or err.getvalue())
    reason = reply['reason_code']
    print('E',name,status,reason,record['end']-record['start'],flush=True)
    assert record['worker']['reaped'] and not mp.active_children()
    worker = read(E/('injections' if mode=='timeout' else 'children')/(name+'.json'))
    assert worker['pid']==record['worker']['pid']
    record.update(reason=reason,queries=worker['queries'],directory=f.relative(folder))
    if status:
        assert status==1 and read(folder/'final-status.json')['status']=='failed'
        assert not (folder/'report.md').exists()
        x.verify('verify_'+name,folder,'both','run_failed')
        if mode!='normal':
            assert reason==dict(memory='worker_computation_failed',timeout='worker_timeout_reaped')[mode]
            assert worker['queries']==0
            assert record['worker']['terminated']==(mode=='timeout')
    else:
        assert mode=='normal' and reply['human_review_state']=='pending'
        inspect_package(folder,key,record,worker)
        check = x.verify('verify_'+name,folder,'both')
        assert check['human_review_state']=='pending' and check['value']==record['result']['both']
    put(E/'runs'/(name+'.json'),record)
    RUNS[name] = dict(key=key,mode=mode,queries=worker['queries'],status=status,reason=reason,
                      worker=record['worker'],seconds=record['end']-record['start'])
    return status==0


def variant(grant,label,filename,change):
    pin,root,target,legacy,version = grant
    folder = legacy.parent.parent.with_name('evariant-'+label)
    for path in legacy.parent.parent.rglob('*'):
        if path.is_file():
            data = path.read_bytes()
            if path.name==filename:
                data = change(data)
                if data is None:
                    continue
            put(folder/path.relative_to(legacy.parent.parent),data)
    put(E/'variants'/(label+'.json'),files(folder))
    return (pin,root,target,folder/legacy.parent.name/legacy.name,version)


def compatibility(grant):
    assert f.LIMIT==131072 and a.LIMIT==1048576
    for reader,limit,reason in ((f.read_bytes,f.LIMIT,'file_missing_or_size_boundary'),
                                (a.read,a.LIMIT,'evidence_missing_or_size')):
        for size in (limit,limit+1):
            target = E/'limits'/(str(size)+'.json')
            put(target,b'{}'.ljust(size))
            try:
                assert len(reader(target))==size
            except f.BoundaryError as error:
                assert size>limit and str(error)==reason
            else:
                assert size==limit
            put(E/'limits'/(str(size)+'.outcome'),dict(bytes=size,reason=reason if size>limit else 'ok'))

    def edit(**changes):
        return lambda data:f.encoded(dict(json.loads(data),**changes))

    def crlf(data):
        altered = data.replace(b'\n',b'\r\n')
        assert altered!=data and json.loads(altered)==json.loads(data)
        return altered

    cases = [
        ('source_id','summary-evidence.json',edit(source_id='other'),'coverage_source_id'),
        ('source_path','summary-evidence.json',edit(source_path=str(c.SOURCE/'a.csv')),'coverage_source_path'),
        *(('param_'+metric,metric+'-evidence.json',edit(parameters=[]),'coverage_parameters')
          for metric in ('summary','columns','behaviours')),
        ('status','profile.json',edit(status='computed_pending_finalization'),'legacy_acceptance_mismatch'),
        ('version','profile.json',edit(dataset_version='0'*64),'legacy_acceptance_mismatch'),
        ('missing','duplicates-result.json',lambda data:None,'file_missing_or_size_boundary'),
        ('size','summary-evidence.json',lambda data:data.ljust(f.LIMIT+1),'file_missing_or_size_boundary'),
        ('template','summary-evidence.json',edit(template_sha256='0'*64),'coverage_template_mismatch'),
        ('fingerprints','fingerprints.json',edit(consistent=False),'inconsistent_fingerprints'),
        ('stale','summary-result.json',crlf,'result_hash_or_values_mismatch')]
    for label,path,change,reason in cases:
        altered = variant(grant,label,path,change)
        with c.binding(altered),b.no_source_probes():
            b.diagnose('e_'+label,reason=reason)
    altered = variant(grant,'crlf','summary-evidence.json',crlf)
    with c.binding(altered),b.no_source_probes():
        issue = b.diagnose('e_crlf',reason='coverage_profile_encoding')
        assert issue['object']=='summary-evidence.json'
        assert not (a.OUTPUT/'run_e_crlf').exists() and not (E/'children/e_crlf.json').exists()
    measure('small',grant,'e_memory','memory')
    measure('small',grant,'e_timeout','timeout')
    with c.binding(grant),b.no_source_probes():
        empty = E/'absent'
        other = E/'other'
        put(other/f.ACCEPTANCE.name,b'different')
        data = (f.ARCHIVE/f.ACCEPTANCE.name).read_bytes()
        b.diagnose('e_archive')
        with patch.object(f,'ARCHIVE',empty):
            b.diagnose('e_absent',reason='acceptance_missing')
        with patch.object(f,'ARCHIVE',other):
            b.diagnose('e_hash',reason='acceptance_identity_changed')
        assert f.ACCEPTANCE.is_relative_to(ROOT)
        put(f.ACCEPTANCE,data)
        b.diagnose('e_same')
        with patch.object(f,'ARCHIVE',empty):
            b.diagnose('e_logical')
        with patch.object(f,'ARCHIVE',other):
            b.diagnose('e_conflict',reason='acceptance_conflict')


def isolated(batch):
    assert ROOT.parts[-3:]==('outputs','_scratch',batch)
    assert Path(sys.executable)==public.HOST/'.venv/Scripts/python.exe'
    assert all(Path(os.environ[k])==public.HOST/'.cache/tmp' for k in ('TEMP','TMP','TMPDIR'))
    assert os.environ['PYTHONPATH']==os.pathsep.join(str(ROOT/n) for n in ('src','tests'))
    initial = cache()
    command = [sys.executable,'-B','-m','test_coverage_admission','--batch',batch,'--isolated']
    with (ROOT.parent.parent/batch/'admission.log').open('xb') as log:
        code = subprocess.call(command,stdout=log,stderr=subprocess.STDOUT)
    assert code==0
    prior = read(d.D/'audit.json')
    assert len(prior['upstream'])==33 and len(prior['commands'])==26
    assert not any(prior[k] for k in ('spawn','csv','probes')) and not any(prior['database'])
    env = read(b.B/'audit.json')['environment']
    x.D,x.SOURCE,b.B = E,c.SOURCE,E/'upstream'
    sys.addaudithook(x.guard)
    loaded = x.loaded()
    after_d = cache()
    for label in ('basis_child','c_fault_changed'):
        folder = a.OUTPUT/label
        put(E/'prior-failures'/(label+'.json'),files(folder))
        x.verify('verify_'+label,folder,'both','run_failed')
    with patch.object(reg,'local',return_value=False),patch.object(f,'environment',return_value=env):
        small = prepare('small',10000,1000,12)
        if measure('small',small,'e_small'):
            for key,n,u,width in [('repeat',100000,1000,12),('high',100000,50000,12),
                                  ('long',100000,50000,64),('large',500000,250000,12)]:
                grant = prepare(key,n,u,width)
                if key=='long':
                    assert SAMPLES[key]['expected']==SAMPLES['high']['expected']
                if not measure(key,grant,'e_'+key):
                    break
                if key=='high' and not measure(key,grant,'e_again'):
                    break
        compatibility(small)
    assert reg.local() and not reg.active() and reg.RUN is None and not b.BLOCKED
    assert all(x.identity(path)==identity for path,identity in PACKAGES.items())
    assert all(sha((c.SOURCE/(key+'.csv')).read_bytes())==s['version'] for key,s in SAMPLES.items())
    x.loaded()
    put(E/'audit.json',dict(loaded=loaded,previous=command,exit_status=code,initial=initial,after_d=after_d,
        final=cache(),upstream=b.CAPTURES,commands=x.COMMANDS,runs=RUNS,inputs=SAMPLES,
        profile_queries=sum(read(E/'profiles'/(key+'.json'))['queries'] for key in SAMPLES),
        queries=sum(r['queries'] for r in RUNS.values()),processes=len(RUNS),unchanged=list(map(str,PACKAGES))))
    print('E complete',len(b.CAPTURES),len(x.COMMANDS),len(RUNS),flush=True)
