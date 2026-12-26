"""B2 isolation, independent CSV oracle, spawned workers and package mutations."""
import argparse
from contextlib import redirect_stdout, redirect_stderr, contextmanager, ExitStack
from copy import deepcopy
import csv
import io
import json
import multiprocessing as mp
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch
import duckdb
import test_public_evidence as public
import test_coverage_planning as b
from datainsight import analysis as a, feasibility as f, planning as p, profile
from datainsight import coverage_execution as ce, coverage_review as cr, coverage_method as m

ROOT, put, sha, read = public.ROOT, public.put, public.sha, b.read
D = ROOT/'b2'
COMMANDS = {}
EVENTS = []
PHASE = ''
VERSIONS = {}
SOURCE = ROOT/'tests/fixtures/b1'


def loaded():
    inv = read(ROOT/'inventory.json')
    paths = {k:v.__file__ for k,v in sys.modules.items() if k.startswith(('datainsight','test_coverage_')) or
             k in ('__main__','test_public_evidence')}
    assert all(Path(v).relative_to(ROOT).as_posix() in inv for v in paths.values())
    assert all(sha((ROOT/k).read_bytes())==v for k,v in inv.items())
    assert not any('identifier_coverage' in k for k in sys.modules)
    return paths


def guard(event, args):
    if PHASE=='verify-report' and event in ('os.mkdir','os.rename','os.remove','os.rmdir','subprocess.Popen'):
        raise AssertionError(event)
    if event.startswith('socket.') or event=='os.system':
        raise AssertionError(event)
    if event!='open' or not isinstance(args[0], str):
        return
    path = Path(args[0]).absolute()
    if path.suffix.lower()=='.csv':
        assert path.parent==SOURCE and PHASE not in ('strategy','verify-report','planning')
    if PHASE and path.is_relative_to(ROOT):
        EVENTS.append((f.relative(path),args[1]))
        if PHASE=='verify-report':
            assert path.parent.parent==a.OUTPUT and path.name in (*a.report_review.FILES,'final-status.json')
            assert args[1] in ('rb','r')


def extras():
    rows = [('01','pv'),('01','buy'),('01','buy'),('1','pv'),(' A','pv'),('A ','pv'),
            ('NA','buy'),('NULL','BUY'),('B','buy '),('b',' pv'),(' ','other'),('x',''),('x','fav'),
            ('','pv'),('""','buy')]
    def data(values):
        return ''.join(f'{uid},21,8,{code},12\n' for uid,code in values).encode()
    return dict(contrast=public.CONTRAST, exact=data(rows), reversed=data(reversed(rows)),
                absent=data([('','pv'),('""','buy')]), other=data([('1',''),('2','x'),('','buy')]),
                rounding=data([(i,'pv' if i==1 else 'fav') for i in range(1,33)]))


def oracle(key):
    path = SOURCE/(key+'.csv')
    raw = path.read_bytes()
    assert sha(raw)==VERSIONS[key]
    rows = list(csv.reader(io.StringIO(raw.decode()), strict=True))
    u = {row[0] for row in rows if row[0]}
    n = sum(bool(row[0]) for row in rows)
    result = dict(records=len(rows),identified=n,unidentified=len(rows)-n,universe=len(u))
    sets = {}
    for code in ('pv','buy'):
        ids = [r[0] for r in rows if r[3]==code]
        sets[code] = set(ids)-{''}
        x,d = len(sets[code]),len(u)
        points = (20000*x+d)//(2*d) if d else None
        result[code+'_records'] = len(ids)
        result[code+'_missing'] = ids.count('')
        result[code+'_ids'] = x
        result[code+'_rate'] = dict(numerator=x,denominator=d,percent=f'{points//100}.{points%100:02d}' if d else None)
    x,y = sets.values()
    result.update(both=len(x&y), pv_only=len(x-y), buy_only=len(y-x), neither=len(u-x-y))
    return result


@contextmanager
def bind(key):
    target = SOURCE/(key+'.csv')
    b.SOURCES[key] = target
    with b.binding(key,key,VERSIONS[key]), patch.object(a,'SOURCE',target):
        yield


def child(key, grant, label, mode, *args):
    global PHASE
    sys.addaudithook(guard)
    PHASE = 'child'
    VERSIONS[key] = grant[2]
    with bind(key), patch.object(ce,'synthetic_grant',return_value=grant), patch.object(ce.reg,'local',return_value=False):
        paths = loaded()
        if mode=='timeout':
            time.sleep(200)
        if mode=='source':
            profile.PRODUCTION = SOURCE/'b.csv'
        if mode=='deny':
            ce.synthetic_grant = lambda: None
        try:
            a._worker(*args)
        finally:
            PHASE = ''
            put(D/'children'/(label+'.json'),dict(pid=os.getpid(), paths=paths, queries=a.QUERY_COUNT,
                source=str(profile.PRODUCTION),grant=list(map(str,grant)),mode=mode,events=EVENTS))


@contextmanager
def grant_for(key, review, label, mode='normal'):
    grant = (ROOT,SOURCE/(key+'.csv'),VERSIONS[key],m.METHOD,sha(review.read_bytes()))
    ctx = mp.get_context('spawn')
    factory = ctx.Process
    def spawn(**kw):
        assert kw['target'] is a._worker
        return factory(target=child,args=(key,grant,label,mode,*kw['args']))
    with patch.object(ce,'synthetic_grant',return_value=grant), patch.object(ctx,'Process',spawn):
        yield


def invoke(label, args, status=0, reason=None):
    global PHASE
    assert label not in COMMANDS
    out, err = io.StringIO(), io.StringIO()
    args = list(map(str,args))
    a.WORKER_OBSERVATION = {}
    a.QUERY_COUNT = 0
    EVENTS.clear()
    PHASE = args[0]
    try:
        with redirect_stdout(out), redirect_stderr(err), ExitStack() as stack:
            for attr in ('connect','execute','sql'):
                stack.enter_context(patch.object(duckdb,attr,side_effect=AssertionError('parent query')))
            if PHASE!='execute':
                stack.enter_context(b.no_source_probes())
            try:
                code = a.main(args)
            except SystemExit as exc:
                code = exc.code
    finally:
        PHASE = ''
    put(D/'cli'/(label+'.json'),dict(argv=args,stdout=out.getvalue(),stderr=err.getvalue(),exit_status=code,
        worker=a.WORKER_OBSERVATION,parent_observed_queries=a.QUERY_COUNT,events=EVENTS.copy()))
    print('B2',label,code,err.getvalue()[:120],flush=True)
    assert code==status and bool(out.getvalue())==(code==0) and bool(err.getvalue())==(code!=0)
    reply = json.loads(out.getvalue() or err.getvalue())
    if reason:
        assert reply['reason_code']==reason, reply
    if status==2:
        assert not EVENTS and reply['status']=='not_checked' and reply['package_checked'] is False
    if a.WORKER_OBSERVATION:
        assert a.WORKER_OBSERVATION['reaped']
    COMMANDS[label] = dict(code=code,reason=reply['reason_code'],command=args[0],worker=a.WORKER_OBSERVATION)
    return reply


def strategy(label, review, choice='preserve_all', status=0, reason=None):
    folder = a.OUTPUT/label
    invoke(label,['strategy','--s3-review',review,'--decision',choice,'--actor','synthetic',
                  '--confirmed-at',f.now(),'--output-dir',folder],status,reason)
    return folder/'strategy.json'


def execute(label, receipt, reason=None):
    folder = a.OUTPUT/label
    invoke(label,['execute','--strategy',receipt,'--output-dir',folder],int(bool(reason)),reason)
    if reason and folder.exists() and reason!='output_exists':
        assert read(folder/'final-status.json')['status']=='failed'
    return folder


def identity(folder):
    return {p.name:[sha(p.read_bytes()),p.stat().st_ino,p.stat().st_mtime_ns] for p in folder.iterdir()}


def verify(label, folder, metric='records', reason=None, options=None, invalid=False):
    before = identity(folder) if folder.is_dir() else {}
    value = invoke(label,['verify-report','--run-dir',folder,*(options if options is not None else ['--metric',metric])],
                   2 if invalid else int(bool(reason)),reason)
    after = identity(folder) if folder.is_dir() else {}
    assert before==after
    put(D/'readonly'/(label+'.json'),dict(before=before,after=after))
    return value


def corrupt_report(label, reason, change, key='a'):
    source = a.OUTPUT/('run_'+key)
    folder = a.OUTPUT/('fault_'+label)
    docs = {k:read(source/k) for k in a.report_review.FILES if k!='report.md'}
    e = docs[a.report_review.CALC]
    e['output_dir'] = str(folder)
    report = (source/'report.md').read_bytes().replace(a.report_review.tag(source).encode(),a.report_review.tag(folder).encode())
    terminal = read(source/'final-status.json')
    terminal['run_id'] = folder.name
    change(e,docs['bindings.json'],docs['result.json'])
    e['bindings_hash'] = sha(f.encoded(docs['bindings.json']))
    e['plan_hash'] = sha(f.encoded(docs['bindings.json']['plan']))
    e['strategy_receipt']['bindings_hash'] = e['bindings_hash']
    e['strategy_hash'] = sha(f.encoded(e['strategy_receipt']))
    e['result_hash'] = sha(f.encoded(docs['result.json']))
    e['result'] = docs['result.json']
    if label in ('text','c_text'):
        report += b'changed'
    docs['report.md'] = report
    for name, value in docs.items():
        raw = value if isinstance(value,bytes) else f.encoded(value)
        terminal['required_hashes'][name] = sha(raw)
        put(folder/name,raw)
    if label=='partial':
        terminal['required_hashes'].pop('operation.json')
    put(folder/'final-status.json',f.encoded(terminal))
    verify('inspect_'+label,folder,reason=reason)


def reports():
    normal = a.OUTPUT/'run_a'
    def swap(e,binding,r):
        x,y = e['claims']['pv_ids'],e['claims']['buy_ids']
        x['value_ref'],y['value_ref'] = y['value_ref'],x['value_ref']
    def wrong_input(e,binding,r):
        other = read(a.OUTPUT/'run_b/bindings.json')
        binding['profile_queries'] = other['profile_queries']
    corrupt_report('swap','coverage_claim_mismatch',swap)
    corrupt_report('denominator','coverage_rate_mismatch',lambda e,b,r:r['pv_rate'].update(denominator=r['records'],percent='10.00'))
    corrupt_report('groups','coverage_independent_mismatch',lambda e,b,r:r.update(both=0,pv_only=1,buy_only=1,neither=2))
    corrupt_report('input','coverage_profile_mismatch',wrong_input)
    corrupt_report('independent','coverage_independent_mismatch',lambda e,b,r:e['independent'].update(both=0))
    corrupt_report('strategy','coverage_strategy_mismatch',lambda e,b,r:e['strategy_receipt'].update(run_id='another'))
    corrupt_report('version','coverage_definition_mismatch',lambda e,b,r:b['plan'].update(metric_definition_version='v2'))
    corrupt_report('sql','coverage_query_mismatch',lambda e,b,r:e['queries']['main'].update(parameters=['../outside.csv']))
    corrupt_report('validation','coverage_validation_mismatch',lambda e,b,r:e['validation']['metric'].update(partition=0))
    corrupt_report('format','unsupported_format',lambda e,b,r:e.update(report_format='unknown'))
    corrupt_report('noformat','unsupported_format',lambda e,b,r:e.pop('report_format'))
    for label,reason in [('partial','invalid_terminal'),('text','coverage_report_mismatch')]:
        corrupt_report(label,reason,lambda *args:None)
    for label,opts in [('missing',[]),('dual',['--metric','both','--bucket','buy']),
                       ('unknown',['--metric','bad']),('extra',['--metric','both','--sql','text']),
                       ('repeat',['--metric','both','--metric','records'])]:
        verify(label,normal,options=opts,invalid=True,reason='invalid_arguments')
    verify('wrong_selector',normal,options=['--bucket','pv'],reason='unsupported_format')
    verify('strategy_target',a.OUTPUT/'keep_a',reason='wrong_target')
    verify('outside',ROOT/'b2/references',reason='wrong_target')
    verify('failed',a.OUTPUT/'bad_groups',reason='run_failed')
    put(a.OUTPUT/'draft/final-status-success.tmp',(normal/'final-status.json').read_bytes())
    verify('draft',a.OUTPUT/'draft',reason='unreadable')
    with patch.object(a,'OUTPUT',ROOT/'outputs/synthetic/runs'):
        verify('old_metric',a.OUTPUT/'normal',reason='unsupported_format')
        verify('old_bucket',a.OUTPUT/'normal',options=['--bucket','buy'])


def wrong_strategy(label, change, reason):
    original = a.OUTPUT/'keep_a'
    folder = a.OUTPUT/('alter_'+label)
    final = read(original/'final-status.json')
    final['run_id'] = folder.name
    bindings = read(original/'bindings.json')
    strategy_doc = read(original/'strategy.json')
    change(bindings,strategy_doc)
    strategy_doc.update(run_id=folder.name,bindings_hash=sha(f.encoded(bindings)))
    for name,doc in [('bindings.json',bindings),('strategy.json',strategy_doc),
                     ('operation.json',read(original/'operation.json'))]:
        put(folder/name,f.encoded(doc))
        final['required_hashes'][name] = sha(f.encoded(doc))
    put(folder/'final-status.json',f.encoded(final))
    execute(label,folder/'strategy.json',reason)


def negatives():
    review = p.OUTPUT/'a_approve/s3-review.json'
    receipt = a.OUTPUT/'keep_a/strategy.json'
    execute('default',receipt,'coverage_not_authorized')
    strategy('denied',p.OUTPUT/'s3_reject/s3-review.json',status=1,reason='s3_not_approved')
    for decision in ('reject','cancel'):
        path = strategy('choice_'+decision,review,decision)
        execute('stop_'+decision,path,'preservation_not_approved')
    with grant_for('a',review,'parent'):
        wrong_strategy('method',lambda b,s:b['plan'].update(method_id='bad'),'s3_source_not_allowed')
        wrong_strategy('scope',lambda b,s:s.update(scope='S3'),'strategy_identity_changed')
        wrong_strategy('definition',lambda b,s:b['plan'].update(metric_definition_version='v2'),'strategy_binding_changed')
        wrong_strategy('same',lambda b,s:b.update(s3_ref='outputs/W2-B1/again_approve/s3-review.json'),'strategy_binding_changed')
        wrong_strategy('cross',lambda b,s:b.update(s3_ref='outputs/W2-B1/b_approve/s3-review.json'),'coverage_profile_source')
        with patch.object(profile,'PRODUCTION',SOURCE/'b.csv'):
            strategy('expected_strategy',review,status=1,reason='coverage_source_path')
            execute('expected_parent',receipt,'coverage_source_path')
        target = f.LEGACY.with_name('columns-evidence.json')
        fault = b.B/'sources/args_columns/b1-a/columns-evidence.json'
        original = Path.open
        def altered(path,*args,**kwargs):
            return original(fault if path==target else path,*args,**kwargs)
        with patch.object(Path,'open',altered):
            strategy('parameter_strategy',review,status=1,reason='coverage_parameters')
            execute('parameter_parent',receipt,'coverage_parameters')
        before = identity(a.OUTPUT/'run_a')
        invoke('existing',['execute','--strategy',receipt,'--output-dir',a.OUTPUT/'run_a'],1,'output_exists')
        assert before==identity(a.OUTPUT/'run_a')
    for mode,reason in [('source','coverage_source_path'),('deny','coverage_not_authorized'),
                        ('timeout','worker_timeout_reaped')]:
        label = 'child_'+mode
        with grant_for('a',review,label,mode), patch.object(a,'DEADLINE',12 if mode=='timeout' else 180):
            execute(label,receipt,reason)
            if mode!='timeout':
                assert read(D/'children'/(label+'.json'))['queries']==0
            else:
                assert a.WORKER_OBSERVATION['terminated']
    original = a.supervised
    for label,change in [('bad_groups',dict(both=0,pv_only=1,buy_only=1,neither=2)),
                         ('bad_missing',dict(pv_missing=0,buy_missing=1))]:
        def inject(*args):
            value = original(*args)
            normal = deepcopy(value['result'])
            r = value['result']
            r.update(change)
            checks = dict(total=sum(r[k] for k in ('both','pv_only','buy_only','neither'))==r['universe'],
                          missing=r['pv_missing']+r['buy_missing']==r['unidentified'],
                          margins=all(r[c+'_ids']==r['both']+r[c+'_only'] for c in ('pv','buy')))
            assert all(checks.values())
            put(D/(label+'.json'),dict(normal=normal,fault=r,relations=checks,independent=value['independent']))
            return value
        with grant_for('a',review,label), patch.object(a,'supervised',inject):
            execute(label,receipt,'coverage_independent_mismatch')


def change_input():
    review = p.OUTPUT/'change_approve/s3-review.json'
    receipt = strategy('keep_change',review)
    original = a.supervised
    def changed(*args):
        value = original(*args)
        with a.SOURCE.open('ab') as stream:
            stream.write(b'2,1,1,x,20\n')
        put(D/'change.json',dict(before=VERSIONS['change'],after=sha(a.SOURCE.read_bytes())))
        return value
    with grant_for('change',review,'changed'), patch.object(a,'supervised',changed):
        execute('changed',receipt,'profile_version_mismatch')


def isolated(batch):
    global PHASE
    assert ROOT.parts[-3:]==('outputs','_scratch',batch)
    assert Path(sys.executable)==public.HOST/'.venv/Scripts/python.exe'
    assert all(Path(os.environ[k])==public.HOST/'.cache/tmp' for k in ('TEMP','TMP','TMPDIR'))
    assert os.environ['PYTHONPATH']==os.pathsep.join(str(ROOT/n) for n in ('src','tests'))
    command = [sys.executable,'-B','-m','test_coverage_planning','--batch',batch,'--isolated']
    with (ROOT.parent.parent/batch/'planning.log').open('xb') as log:
        code = subprocess.call(command,stdout=log,stderr=subprocess.STDOUT)
    assert code==0
    prior = read(b.B/'audit.json')
    assert len(prior['cases'])==96 and len(read(ROOT/'regression.json')['cases'])==135
    assert not any(prior['planning_counts'].values())
    sys.addaudithook(guard)
    VERSIONS.update(prior['versions'])
    extra = extras()
    extra['change'] = public.A1
    VERSIONS.update(b.samples(extra))
    PHASE = 'planning'
    with patch.object(f,'environment',return_value=prior['environment']), b.no_source_probes(), ExitStack() as stack:
        for attr in ('connect','execute','sql'):
            stack.enter_context(patch.object(duckdb,attr,side_effect=AssertionError('planning query')))
        for key in extra:
            with bind(key):
                b.chain(key)
    PHASE = ''
    put(D/'planning.json',dict(commands=b.CAPTURES,reads=EVENTS.copy()))
    results = {}
    for name in ('a','b','again','contrast','exact','reversed','absent','other','rounding'):
        key = 'a' if name=='again' else name
        expected = oracle(key)
        review = p.OUTPUT/(name+'_approve')/'s3-review.json'
        with bind(key):
            receipt = strategy('keep_'+name,review)
            with grant_for(key,review,'run_'+name):
                folder = execute('run_'+name,receipt)
            actual = read(folder/'result.json')
            results[name] = dict(expected=expected,actual=actual,version=VERSIONS[key],review=f.relative(review),
                                 strategy=f.relative(receipt),run=f.relative(folder))
            put(D/'references'/(name+'.json'),results[name])
            assert f.encoded(actual)==f.encoded(expected)
            for metric in ce.METRICS:
                assert verify(name+'_'+metric,folder,metric)['value']==expected[metric]
    assert results['exact']['actual']==results['reversed']['actual']
    tiny = cr.display(ce.rate(1,20001))
    assert '非零' in tiny and '0.00%' in tiny
    with bind('a'):
        negatives()
    with bind('change'):
        change_input()
    reports()
    assert not b.BLOCKED and not mp.active_children()
    put(D/'audit.json',dict(paths=loaded(),planning=command,prior_exit=code,commands=COMMANDS,
        results=results,small_positive=tiny,blocked=b.BLOCKED,workers=sum(bool(v['worker']) for v in COMMANDS.values())))
    print('passed',len(COMMANDS),flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch',required=True,choices=[public.BATCH])
    parser.add_argument('--isolated',action='store_true',required=True)
    args = parser.parse_args()
    if not __debug__ or os.name!='nt' or ROOT!=Path.cwd() or not sys.dont_write_bytecode:
        raise RuntimeError('requires Windows project root with assertions')
    env = public.environment()
    assert ROOT.parts[-3:]==('outputs','_scratch',args.batch)
    put(ROOT/'environment'/(__spec__.name+('-regression' if getattr(args,'regression',False) else '')+'.json'),env)
    if args.isolated:
        with patch.object(ce.reg,'local',return_value=False):
            isolated(args.batch)
        return 0


if __name__=='__main__':
    raise SystemExit(main())
