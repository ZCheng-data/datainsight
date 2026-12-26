"""C rehearsal. Only test-side state supplies the isolated registration and run bindings."""
import argparse
from contextlib import contextmanager, ExitStack, nullcontext
from copy import deepcopy
import multiprocessing as mp
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch
import duckdb
import test_public_evidence as public
import test_coverage_execution as x
import test_coverage_planning as b
from datainsight import analysis as a, feasibility as f, planning as p, profile
from datainsight import coverage_execution as ce, coverage_review as cr, coverage_registration as reg
from datainsight.inspection import AccessPolicy, SourceRequest, validate_source

ROOT, put, sha, read = public.ROOT, public.put, public.sha, b.read
D = ROOT/'registration'
SOURCE = ROOT/'tests/fixtures/controlled'
PIN = 'e8afb0be134380e8bb69c4dd735041bd08431c73b89b9be2da7ac166fe8a5c2b'
OLD = '4f01956247430aa50218747abb79a2a0472f49eced767afafc8a6069c24b9251'
RUNS = {}
RESULTS = {}
BASIS = dict(question_v1=ROOT/ce.m.QUESTION, rule_v1=ROOT/ce.m.SOURCE, contract_v1=f.CONTRACT)


def variants():
    for key,path in BASIS.items():
        original = path.read_bytes()
        assert sha(original)==reg.SPEC[key]
        changed = original.replace(b'\r\n',b'\n').replace(b'\n',b'\r\n')
        if changed==original:
            changed = original+b'\n'
        if key=='question_v1':
            assert sha(changed)=='025540d89a56fa8327b0b6ce599db3186b790bbd2a9e8425bb61e6ad73c44ddb'
        if key!='rule_v1':
            assert f.parse(original)==f.parse(changed)
        put(D/'basis'/key/'alternate.bin',changed)


@contextmanager
def alternate(key):
    original = Path.open
    def overlay(path,*args,**kwargs):
        if path==BASIS[key]:
            path = D/'basis'/key/'alternate.bin'
        return original(path,*args,**kwargs)
    with patch.object(Path,'open',overlay):
        yield


def prepare():
    lines = public.A1.splitlines(keepends=True)
    left,right = (lines[i].split(b',',1) for i in (0,5))
    lines[0],lines[5] = right[0]+b','+left[1],left[0]+b','+right[1]
    samples = dict(a=public.A1,b=b''.join(lines),**x.extras(),change=public.A1,contract=public.A1)
    connect = duckdb.connect
    calls = []
    def limited(*args,**kw):
        calls.append(key)
        kw['config'] = dict(kw['config'],threads='1',memory_limit='256MiB')
        return connect(*args,**kw)
    for i,(key,raw) in enumerate(samples.items()):
        target = SOURCE/(key+'.csv')
        put(target,raw)
        version = sha(raw)
        x.VERSIONS[key] = version
        name = 'snapshot-'+str(51+i)
        original = profile.OUTPUT_POLICY.output_root/'prepared'/name
        source = validate_source(SourceRequest('textbook_userbehavior',target,'file',f.relative(f.CONTRACT)),
                                 AccessPolicy((),SOURCE,original.parent))
        with patch.object(duckdb,'connect',limited), (alternate('contract_v1') if key=='contract' else nullcontext()):
            profile.run_profile(source,profile.load_read_contract(),original)
            profile.verify_profile_references(original)
        folder = ROOT/'outputs/W1-B'/('accepted-'+str(i))/name
        for file in original.glob('*.json'):
            data = file.read_bytes()
            if file.name=='profile.json':
                data = f.encoded(dict(read(file),status='success'))
            put(folder/file.name,data)
        put(folder.parent/'production-commands.json',dict(synthetic=True))
        archive = folder.parent/'archive'/f.ACCEPTANCE.name
        put(archive,('synthetic registration '+version).encode())
        RUNS[key] = (PIN,ROOT,target,folder/'profile.json',version)
    put(D/'profiles.json',dict(runs={k:list(map(str,v)) for k,v in RUNS.items()},connections=calls))


@contextmanager
def binding(grant, run=None):
    _,root,target,legacy,version = grant
    assert ROOT==root and target.parent==SOURCE and legacy.is_relative_to(ROOT/'outputs/W1-B')
    archive = legacy.parent.parent/'archive'
    with ExitStack() as stack:
        for module,field,value in [(reg,'REHEARSAL',grant),(reg,'RUN',run),(a,'SOURCE',target),
                (profile,'PRODUCTION',target),(f,'LEGACY',legacy),(f,'BASELINE',version),
                (f,'ARCHIVE',archive),(f,'ACCEPTANCE_HASHES',{f.ACCEPTANCE:sha((archive/f.ACCEPTANCE.name).read_bytes())})]:
            stack.enter_context(patch.object(module,field,value))
        yield


def child(grant, run, label, mode, *args):
    x.SOURCE = SOURCE
    sys.addaudithook(x.guard)
    with binding(grant,run), patch.object(reg,'local',return_value=False):
        paths = x.loaded()
        if mode=='wrong_pin':
            reg.REHEARSAL = ('0'*64,*grant[1:])
        reads = []
        raw = Path.read_bytes
        def question_bytes(path):
            # Upstream JSON uses open(). Only the independent W3 read sees
            # the alternate bytes, after the child's normal strategy replay.
            if path==BASIS['question_v1']:
                data = raw(D/'basis/question_v1/alternate.bin')
                reads.append(dict(current=sha(data),fixed=reg.SPEC['question_v1']))
                return data
            return raw(path)
        x.PHASE = 'child'
        try:
            with ExitStack() as stack:
                if mode=='basis':
                    stack.enter_context(patch.object(Path,'read_bytes',question_bytes))
                    stack.enter_context(b.no_source_probes())
                a._worker(*args)
        finally:
            x.PHASE = ''
            put(D/'child'/(label+'.json'),dict(pid=os.getpid(),loaded=paths,queries=a.QUERY_COUNT,
                registration=reg.REHEARSAL[0],run=run,events=x.EVENTS,basis=reads,probes=b.BLOCKED))


@contextmanager
def worker(key, name, label, mode='ok'):
    ctx = mp.get_context('spawn')
    factory = ctx.Process
    run = (sha((p.OUTPUT/(name+'_approve')/'s3-review.json').read_bytes()),
           sha((a.OUTPUT/('keep_'+name)/'strategy.json').read_bytes()))
    def spawn(**kw):
        assert kw['target'] is a._worker
        return factory(target=child,args=(RUNS[key],run,label,mode,*kw['args']))
    with binding(RUNS[key],run), patch.object(ctx,'Process',spawn):
        yield


def chain(name):
    b.diagnose(name+'_diagnose')
    decision = b.decide(name+'_accept',name+'_diagnose')
    folder = p.OUTPUT/(name+'_plans')
    reply = b.invoke(name+'_plans',p,['candidates','--s2-decision',decision],folder)
    plan_file = folder/'candidate-plans.json'
    plan, = read(plan_file)['candidates']
    assert reply['registration']==reg.identity() and reply['plan_version']=='v2'
    assert plan['metric_definition_hash']==reg.SPEC['metric']!=OLD and plan['execution_allowed'] is False
    assert all(plan[k]=='v2' for k in ('method_version','plan_version','metric_definition_version'))
    review = b.review(name+'_approve',plan_file)
    if name=='ca':
        args = ['review','--plan-set',plan_file,'--decision','approve','--actor','synthetic',
                '--confirmed-at',f.now(),'--selected-plan-id',plan['plan_id'],'--selected-plan-version','v2',
                '--metric-definition-hash',OLD,'--confirm-metric-definition']
        b.invoke('c_old_metric',p,args,p.OUTPUT/'c_old_metric','metric_hash_mismatch')
        b.review('c_rejected',plan_file,'reject')
    return review


def normal():
    for key in (*RUNS,'again'):
        if key=='contract':
            continue
        name = 'c'+key
        key = 'a' if key=='again' else key
        with binding(RUNS[key]):
            x.PHASE = 'planning'
            x.EVENTS.clear()
            with b.no_source_probes(), ExitStack() as stack:
                for op in ('connect','sql','execute'):
                    stack.enter_context(patch.object(duckdb,op,side_effect=AssertionError('unexpected query')))
                review = chain(name)
            x.PHASE = ''
            put(D/'planning'/(name+'.json'),x.EVENTS.copy())
            receipt = x.strategy('keep_'+name,review)
        if key=='change':
            continue
        expected = x.oracle(key)
        with worker(key,name,'run_'+name):
            folder = x.execute('run_'+name,receipt)
        actual = read(folder/'result.json')
        assert f.encoded(actual)==f.encoded(expected)
        assert reg.REHEARSAL is None and reg.RUN is None
        for metric in ce.METRICS:
            reply = x.verify(name+'_'+metric,folder,metric)
            assert reply['value']==expected[metric] and reply['registration']==reg.identity()
            assert reply['report_format']=='coverage-zh-v2' and reply['method_version']=='v2'
        RESULTS[name] = dict(version=x.VERSIONS[key],expected=expected,actual=actual,review=f.relative(review),
                            strategy=f.relative(receipt),directory=f.relative(folder))
        put(D/'reference'/(name+'.json'),RESULTS[name])
    assert RESULTS['ca']['actual']['both']==1 and RESULTS['cb']['actual']['both']==0
    assert RESULTS['ccontrast']['actual']['neither']==11
    assert RESULTS['cexact']['actual']==RESULTS['creversed']['actual']
    assert RESULTS['cabsent']['actual']['pv_rate']['percent'] is None
    assert RESULTS['cother']['actual']['pv_rate']['percent']=='0.00'
    assert RESULTS['crounding']['actual']['pv_rate']['percent']=='3.13'


def controls():
    receipt = a.OUTPUT/'keep_ca/strategy.json'
    review = p.OUTPUT/'ca_approve/s3-review.json'
    x.execute('c_default',receipt,'registration_mismatch')
    with patch.object(ce,'synthetic_grant',return_value=(ROOT,SOURCE/'a.csv',x.VERSIONS['a'],ce.m.METHOD,sha(review.read_bytes()))):
        x.execute('c_old_permission',receipt,'registration_mismatch')
    with worker('a','ca','c_parent'):
        x.strategy('c_v1_review',p.OUTPUT/'a_approve/s3-review.json',status=1,reason='coverage_profile_source')
        x.execute('c_v1_strategy',a.OUTPUT/'keep_a/strategy.json','coverage_profile_source')
        x.strategy('c_denied',p.OUTPUT/'c_rejected/s3-review.json',status=1,reason='s3_not_approved')
        b.invoke('c_count',p,['candidates','--s2-decision',f.OUTPUT/'old_accept/decision.json'],
                 p.OUTPUT/'c_count','coverage_decision_required')
        for choice in ('reject','cancel'):
            declined = x.strategy('c_choice_'+choice,review,choice)
            x.execute('c_stop_'+choice,declined,'preservation_not_approved')
        x.execute('c_cross',a.OUTPUT/'keep_cagain/strategy.json','registration_mismatch')
        with patch.object(a,'SOURCE',SOURCE/'b.csv'):
            x.execute('c_target',receipt,'registration_mismatch')
        with patch.object(reg,'REHEARSAL',(*RUNS['a'][:2],SOURCE/'b.csv',*RUNS['a'][3:])):
            x.execute('c_expected',receipt,'coverage_source_path')
        with patch.object(ce,'MAIN',ce.MAIN+' '):
            x.execute('c_template',receipt,'registration_mismatch')
        original = Path.open
        for name in ('summary','columns','behaviours','profile_run','all_paths'):
            changes = {}
            metrics = ('summary','columns','behaviours') if name=='all_paths' else (
                'summary' if name=='profile_run' else name,)
            for metric in metrics:
                target = f.LEGACY.with_name(metric+'-evidence.json')
                doc = read(target)
                if name=='profile_run':
                    doc['run_id']='different'
                else:
                    doc['parameters']=[str(SOURCE/'b.csv')]
                    if name=='all_paths':
                        doc['source_path']=doc['parameters'][0]
                changes[target] = D/'inputs'/name/target.name
                put(changes[target],f.encoded(doc))
            def overlay(path,*args,**kwargs):
                return original(changes.get(path,path),*args,**kwargs)
            with patch.object(Path,'open',overlay):
                reason = {'profile_run':'evidence_reference_mismatch','all_paths':'coverage_source_path'}.get(name,'coverage_parameters')
                x.execute('c_'+name,receipt,reason)
    with worker('a','ca','c_child','wrong_pin'):
        x.execute('c_child',receipt,'registration_mismatch')
        observation = read(D/'child/c_child.json')
        assert observation['queries']==0 and not any(path.endswith('.csv') for path,_ in observation['events'])
    supervise = a.supervised
    for fault in ('lost','changed','groups','missing'):
        label = 'c_fault_'+fault
        key = 'change' if fault=='changed' else 'a'
        name = 'c'+key
        def inject(*args):
            result = supervise(*args)
            before = deepcopy(result)
            if fault=='lost':
                reg.REHEARSAL = None
            elif fault=='changed':
                with a.SOURCE.open('ab') as stream:
                    stream.write(b'4,11,1,x,42\n')
            elif fault=='groups':
                result['result'].update(both=0,pv_only=1,buy_only=1,neither=2)
            else:
                result['result'].update(pv_missing=0,buy_missing=1)
            put(D/'faults'/(fault+'.json'),dict(original=before,actual=result,registration=reg.REHEARSAL is not None,
                version=sha(a.SOURCE.read_bytes()) if fault=='changed' else x.VERSIONS[key]))
            return result
        reason = {'lost':'registration_mismatch','changed':'profile_version_mismatch'}.get(fault,'coverage_independent_mismatch')
        with worker(key,name,label), patch.object(a,'supervised',inject):
            x.execute(label,a.OUTPUT/('keep_'+name)/'strategy.json',reason)


def reports():
    def swap(e,binding,r):
        claims = e['claims']
        claims['pv_ids']['value_ref'],claims['buy_ids']['value_ref'] = (
            claims['buy_ids']['value_ref'],claims['pv_ids']['value_ref'])
    def template(key):
        def change(e,binding,r):
            q = e['queries'][key]
            q['sql'] += ' LIMIT 1'
            q['sha256'] = sha(q['sql'].encode())
        return change
    def metric(e,binding,r):
        plan = binding['plan']
        plan['metric_definition']['percentage']='records'
        plan['metric_definition_hash'] = sha(f.encoded(plan['metric_definition']))
    def stage(e,binding,r):
        binding['files'][-1] = read(a.OUTPUT/'run_cagain/bindings.json')['files'][-1]
    def reorder(e,binding,r):
        files = binding['files']
        files[1],files[2] = files[2],files[1]
    cases = [('metric','coverage_definition_mismatch',metric),('stage','coverage_manifest_mismatch',stage),
             ('order','coverage_manifest_mismatch',reorder),('swap','coverage_claim_mismatch',swap),
             ('duplicate','coverage_identity_mismatch',lambda e,b,r:b['files'].append(b['files'][0])),
             ('missing','coverage_manifest_mismatch',lambda e,b,r:b['files'].pop()),
             ('extra','coverage_manifest_mismatch',lambda e,b,r:b['files'].append(dict(path='extra',sha256='1'*64))),
             ('text','coverage_report_mismatch',lambda *args:None),
             ('format','unsupported_format',lambda e,b,r:e.update(report_format='coverage-zh-v1'))]
    for key in ('main','independent'):
        cases.append((key,'coverage_query_mismatch',template(key)))
    for label,reason,change in cases:
        x.corrupt_report('c_'+label,reason,change,'ca')
    x.corrupt_report('c_legacy','unsupported_format',lambda e,b,r:e.update(report_format='coverage-zh-v2'))
    x.verify('c_legacy_ok',a.OUTPUT/'run_a','both')
    with patch.object(a,'OUTPUT',ROOT/'outputs/synthetic/runs'):
        x.verify('c_count_ok',a.OUTPUT/'normal',options=['--bucket','pv'])


def same_profile():
    with binding(RUNS['a']), patch.object(reg,'REHEARSAL',None):
        _,_,review = b.chain('same_v1')
        old = x.strategy('keep_same_v1',review)
        before,receipt = a.load_strategy(old)
        assert p.verify_review(review)==before.bindings['review']
    with worker('a','ca','same_rejection'):
        new,_ = a.load_strategy(a.OUTPUT/'keep_ca/strategy.json')
        keys = ('source_path','dataset_version','profile_ref','profile_queries','read_contract_hash')
        assert all(before.bindings[k]==new.bindings[k] for k in keys)
        assert before.bindings['plan']['method_version']=='v1' and new.bindings['plan']['method_version']=='v2'
        reason = 'diagnosis_or_rules_changed'
        x.strategy('same_review',review,status=1,reason=reason)
        x.execute('same_strategy',old,reason)
        assert not a.WORKER_OBSERVATION
    with binding(RUNS['a']), patch.object(reg,'REHEARSAL',None):
        again,replayed = a.load_strategy(old)
        assert again.bindings==before.bindings and replayed.value==receipt.value
        put(D/'same.json',dict(profile_sha256=sha(f.LEGACY.read_bytes()),common={k:new.bindings[k] for k in keys},
            versions=[obj.bindings['review'] for obj in (before,new)],old_replayed=True))


def fixed_basis():
    fixed = {k:reg.SPEC[k] for k in BASIS}
    for key in BASIS:
        source = 'contract' if key=='contract_v1' else 'a'
        name = 'basis_'+key
        with alternate(key), binding(RUNS[source]):
            review = chain(name)
            receipt = x.strategy('keep_'+name,review)
            bindings = read(receipt.with_name('bindings.json'))
            bound = dict(question_v1=bindings['review']['question_identity']['hash'],
                         rule_v1=bindings['review']['diagnostic_rules_identity']['hash'],
                         contract_v1=bindings['read_contract_hash'])
            assert bound=={k:sha(path.read_bytes()) for k,path in BASIS.items()}
            assert [k for k in BASIS if bound[k]!=fixed[k]]==[key]
            with worker(source,name,name):
                x.execute(name,receipt,'registration_basis_mismatch')
            capture = read(D/'cli'/(name+'.json'))
            assert not capture['worker'] and capture['parent_observed_queries']==0
            assert not any(path.endswith('.csv') for path,_ in capture['events'])
            put(D/'basis'/key/'comparison.json',dict(fixed=fixed,bound=bound,receipt=f.relative(receipt),
                review=f.relative(review),phase='parent_before_source',registration=PIN))


def supplement():
    old_commands,old_planning = set(x.COMMANDS),set(b.CAPTURES)
    assert len(old_commands)==200 and len(old_planning)==43
    x.PHASE = 'planning'
    with b.no_source_probes(), ExitStack() as stack:
        for op in ('connect','sql','execute'):
            stack.enter_context(patch.object(duckdb,op,side_effect=AssertionError('unexpected query')))
        same_profile()
        fixed_basis()
    x.PHASE = ''
    with worker('a','ca','basis_child','basis'):
        x.execute('basis_child',a.OUTPUT/'keep_ca/strategy.json','registration_basis_mismatch')
    obs = read(D/'child/basis_child.json')
    assert obs['registration']==PIN and obs['queries']==0 and not obs['probes']
    assert obs['basis']==[dict(current=sha((D/'basis/question_v1/alternate.bin').read_bytes()),
                               fixed=reg.SPEC['question_v1'])]
    assert not any(path.endswith('.csv') for path,_ in obs['events'])
    parent = read(D/'cli/basis_child.json')
    assert parent['worker']['reaped'] and parent['worker']['pid']==obs['pid']
    assert any(path.endswith('.csv') for path,_ in parent['events'])
    assert not mp.active_children()
    put(D/'additional.json',dict(commands=sorted(set(x.COMMANDS)-old_commands),
        planning=sorted(set(b.CAPTURES)-old_planning),probes=b.BLOCKED))


def isolated(batch):
    assert ROOT.parts[-3:]==('outputs','_scratch',batch)
    assert Path(sys.executable)==public.HOST/'.venv/Scripts/python.exe'
    assert all(Path(os.environ[k])==public.HOST/'.cache/tmp' for k in ('TEMP','TMP','TMPDIR'))
    assert os.environ['PYTHONPATH']==os.pathsep.join(str(ROOT/n) for n in ('src','tests'))
    assert reg.trusted() and not reg.active() and PIN==reg.PIN
    command = [sys.executable,'-B','-m','test_coverage_execution','--batch',batch,'--isolated']
    with (ROOT.parent.parent/batch/'execution.log').open('xb') as log:
        code = subprocess.call(command,stdout=log,stderr=subprocess.STDOUT)
    assert code==0
    previous = read(ROOT/'b2/audit.json')
    assert len(previous['commands'])==210 and previous['workers']==15 and len(previous['results'])==9
    assert len(read(ROOT/'regression.json')['cases'])==135
    prior = read(b.B/'audit.json')
    assert len(prior['cases'])==96 and not any(prior['planning_counts'].values())
    x.SOURCE,x.D = SOURCE,D
    sys.addaudithook(x.guard)
    variants()
    prepare()
    put(D/'spec.json',f.encoded(reg.SPEC))
    put(D/'definition.json',f.encoded(reg.definition()))
    with patch.object(f,'environment',return_value=prior['environment']):
        normal()
        controls()
    assert not reg.active() and not mp.active_children()
    reports()
    with patch.object(f,'environment',return_value=prior['environment']):
        supplement()
    small = [cr.display(ce.rate(1,d)) for d in (20000,20001)]
    assert '0.01%' in small[0] and '非零' in small[1] and '0.00%' in small[1]
    assert not b.BLOCKED
    put(D/'audit.json',dict(paths=x.loaded(),prior_command=command,prior_exit=code,small=small,commands=x.COMMANDS,
        planning=b.CAPTURES,results=RESULTS,workers=sum(bool(v['worker']) for v in x.COMMANDS.values()),
        registered=a.methods.registered_methods(),rehearsal=reg.active(),pin=PIN))
    print('C complete',len(x.COMMANDS),len(b.CAPTURES),flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch',required=True,choices=[public.BATCH])
    parser.add_argument('--isolated',action='store_true',required=True)
    args = parser.parse_args()
    if not __debug__ or os.name!='nt' or ROOT!=Path.cwd() or not sys.dont_write_bytecode:
        raise RuntimeError('Windows root with assertions required')
    env = public.environment()
    assert ROOT.parts[-3:]==('outputs','_scratch',args.batch)
    put(ROOT/'environment'/(__spec__.name+('-regression' if getattr(args,'regression',False) else '')+'.json'),env)
    if args.isolated:
        with patch.object(reg,'local',return_value=False):
            isolated(args.batch)
        return 0


if __name__=='__main__':
    raise SystemExit(main())
