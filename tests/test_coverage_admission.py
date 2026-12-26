"""Local admission. Exercise normal selection independently of historical test modes."""
from contextlib import contextmanager, ExitStack
from pathlib import Path
from unittest.mock import patch
import argparse
import json
import multiprocessing as mp
import os
import subprocess
import sys
import duckdb
import test_coverage_registration as c
import test_coverage_planning as b
import test_coverage_execution as x
import test_public_evidence as public
from datainsight import analysis as a, feasibility as f, planning as p, profile
from datainsight import coverage_registration as reg, coverage_method as m

ROOT, put, sha, read = public.ROOT, public.put, public.sha, b.read
D = ROOT/'admission'
RUNS = {}
REPLAY = {}
EVENTS = []
PIN = 'e8afb0be134380e8bb69c4dd735041bd08431c73b89b9be2da7ac166fe8a5c2b'
METRIC = '3390022d7dda4b01e2ca4a31e6c7febb9f2fc85c5777db80bca1f78f0a4f20b5'
DENY = 'coverage_run_not_authorized'


# Run before the historical suites, without importing any test code.
PROBE = """
import sys,json
from pathlib import Path
from datainsight import planning as p, feasibility as f, coverage_registration as r, coverage_execution as ce
assert r.RUN is None and r.REHEARSAL is None and not (f.ROOT/'outputs').exists()
assert not any(name.startswith('test_') for name in sys.modules)
chosen = {q:p.registry_for(dict(question_ref=q)) for q in r.LOCAL_METHODS}
assert chosen[r.COUNT_QUESTION]['method_ids']==['M-BEHAVIOUR-RECORDS']
assert chosen[r.v1.QUESTION]==r.registry() and len(chosen)==2
actual = dict(question_v1=f.digest(f.read_bytes(f.ROOT/r.v1.QUESTION)),
              rule_v1=f.digest(f.read_bytes(f.ROOT/r.v1.SOURCE)),contract_v1=f.digest(f.read_bytes(f.CONTRACT)),
              metric=r.v1.digest(r.definition()),sql={k:f.digest(v['sql'].encode()) for k,v in ce.queries('').items()})
assert all(r.SPEC[k]==v for k,v in actual.items())
print(json.dumps(dict(identities=actual,registration=r.v1.digest(r.SPEC),catalog=r.LOCAL_METHODS,
      selected=chosen,executable=sys.executable,loaded={k:v.__file__ for k,v in sys.modules.items()
      if k.startswith('datainsight')},run=r.RUN,rehearsal=r.REHEARSAL)))
"""


def probe():
    process = subprocess.run([sys.executable,'-B','-c',PROBE],capture_output=True)
    put(D/'probe.json',dict(argv=process.args,exit_status=process.returncode,
        stdout=process.stdout.decode(),stderr=process.stderr.decode(errors='replace')))
    assert process.returncode==0 and not process.stderr
    actual = json.loads(process.stdout)
    assert actual['registration']==PIN and actual['identities']['metric']==METRIC
    assert all(Path(path).is_relative_to(ROOT/'src') for path in actual['loaded'].values())
    put(D/'catalog.json',actual)


@contextmanager
def source(key):
    # No change to catalog, recognition, decision checks, or run authority.
    _,root,path,legacy,version = RUNS[key]
    assert root==ROOT and path.parent==c.SOURCE and legacy.is_relative_to(ROOT/'outputs/W1-B')
    archive = legacy.parent.parent/'archive'
    with patch.object(profile,'PRODUCTION',path), patch.object(a,'SOURCE',path), \
         patch.object(f,'LEGACY',legacy), patch.object(f,'BASELINE',version), \
         patch.object(f,'ARCHIVE',archive), patch.object(f,'ACCEPTANCE_HASHES',
            {f.ACCEPTANCE:sha((archive/f.ACCEPTANCE.name).read_bytes())}):
        assert reg.REHEARSAL is None and reg.RUN is None
        yield


def observe(event,args):
    if event in ('subprocess.Popen','os.system') or event.startswith('socket.'):
        raise AssertionError(event)
    if event=='open' and isinstance(args[0],str):
        path = Path(args[0]).absolute()
        assert path.suffix.lower()!='.csv'
        if path.is_relative_to(ROOT):
            EVENTS.append([f.relative(path),args[1]])


def stop(label,receipt,reason):
    start = len(EVENTS)
    directory = x.execute(label,receipt,reason)
    assert not directory.exists() and not a.WORKER_OBSERVATION and a.QUERY_COUNT==0
    put(D/'stops'/(label+'.json'),dict(reason=reason,events=EVENTS[start:],directory_exists=False,
        worker=a.WORKER_OBSERVATION,queries=a.QUERY_COUNT,source_probes=list(b.BLOCKED)))


def normal(name):
    start = len(EVENTS)
    diag = b.diagnose(name+'_diagnose')
    assert diag['local_registration']==reg.identity()
    accepted = b.decide(name+'_accept',name+'_diagnose')
    output = p.OUTPUT/(name+'_plans')
    reply = b.invoke(name+'_plans',p,['candidates','--s2-decision',accepted],output)
    path = output/'candidate-plans.json'
    plans = read(path)
    plan, = plans['candidates']
    assert reply['purpose']==plan['purpose']==reg.PURPOSE
    assert reply['registration']==plan['registration']==reg.identity()
    assert plan['method_id']==m.METHOD and plan['plan_id']==m.PLAN
    assert all(plan[k]=='v2' for k in ('plan_version','method_version','metric_definition_version'))
    assert reply['metric_definition_hash']==plan['metric_definition_hash']==METRIC
    assert sha(f.encoded(plan['metric_definition']))==METRIC
    assert len(reply['prerequisites'])==6 and reply['limitations']==plan['limitations']
    assert not reply['execution_allowed'] and not plan['execution_allowed']
    review = b.review(name+'_approve',path)
    receipt = x.strategy('keep_'+name,review)
    context,policy = a.load_strategy(receipt)
    s2 = f.verify_decision(accepted,require_coverage=True)
    s3 = p.verify_review(review)
    assert s3==context.bindings['review'] and s3['purpose']==policy.value['purpose']==reg.PURPOSE
    assert s3['s2_receipt_hash']==sha(accepted.read_bytes()) and s2['decision']=='accept'
    assert policy.value['decision']=='preserve_all' and policy.value['bindings_hash']==sha(f.encoded(context.bindings))
    assert s3['confirm_metric_definition'] and s3['acceptance_scope']=='S3_plan_and_metric_only'
    for label in [name+'_'+v for v in ('diagnose','accept','plans','approve')]+['keep_'+name]:
        raw = read((D if label.startswith('keep_') else b.B)/'cli'/(label+'.json'))['stdout']
        assert '合成登记演练' not in raw and 'rehearsal' not in raw
    REPLAY[name] = dict(s2=s2,s3=s3,strategy=policy.value,events=EVENTS[start:])
    put(D/'replay'/(name+'.json'),REPLAY[name])
    stop('deny_'+name,receipt,DENY)


def decisions():
    plan = p.OUTPUT/'da_plans/candidate-plans.json'
    for choice in ('reject','cancel','request_data'):
        decision = b.decide('ds2_'+choice,'da_diagnose',choice)
        b.candidates('halt_'+choice,decision,'s2_not_accepted')
    for choice in ('reject','cancel'):
        refused = b.review('ds3_'+choice,plan,choice)
        x.strategy('halt_s3_'+choice,refused,status=1,reason='s3_not_approved')
        path = x.strategy('dchoice_'+choice,p.OUTPUT/'da_approve/s3-review.json',choice)
        stop('halt_policy_'+choice,path,'preservation_not_approved')
    b.review('no_confirmation',plan,reason='metric_confirmation_required',fault='confirm')
    b.review('wrong_metric',plan,reason='metric_hash_mismatch',fault='hash')
    for intent,unit in [('strict_funnel','ordered_user_conversion'),('gmv','currency_amount'),('natural_people','person')]:
        with b.alternate(b.OLD,'d_'+intent,f.encoded(dict(read(b.OLD),intent=intent,requested_unit=unit))):
            assert b.diagnose('d_'+intent,b.OLD)['eligible_method_ids']==[]
            b.decide('d_deny_'+intent,'d_'+intent,reason='accept_prerequisites_unmet')
    assert b.diagnose('d_count',b.OLD)['eligible_method_ids']==['M-BEHAVIOUR-RECORDS']


def altered(label, original, change):
    folder = a.OUTPUT/('copy_'+label)
    terminal = read(original/'final-status.json')
    terminal['run_id'] = folder.name
    strategy = read(original/'strategy.json')
    bindings = read(original/'bindings.json')
    change(strategy,bindings)
    strategy.update(run_id=folder.name,bindings_hash=sha(f.encoded(bindings)))
    for name,value in [('bindings.json',bindings),('strategy.json',strategy),
                       ('operation.json',read(original/'operation.json'))]:
        put(folder/name,f.encoded(value))
        terminal['required_hashes'][name] = sha(f.encoded(value))
    put(folder/'final-status.json',f.encoded(terminal))
    a.terminal(folder,'strategy')
    return folder/'strategy.json'


def isolation():
    real = a.OUTPUT/'keep_da'
    old = a.OUTPUT/'keep_same_v1'
    rehearsal = a.OUTPUT/'keep_ca'
    docs = [read(path/'bindings.json') for path in (old,rehearsal,real)]
    for field in ('profile_ref','profile_queries','source_path','dataset_version','read_contract_hash'):
        assert docs[0][field]==docs[1][field]==docs[2][field]
    assert docs[1]['plan']['metric_definition_hash']==docs[2]['plan']['metric_definition_hash']==METRIC
    put(D/'same.json',dict(profile=sha(f.LEGACY.read_bytes()),bindings=docs))
    reason = 'diagnosis_or_rules_changed'
    for key,folder in [('v1',old),('exercise',rehearsal)]:
        review = ROOT/read(folder/'bindings.json')['s3_ref']
        x.strategy('reject_'+key,review,status=1,reason=reason)
        stop('reject_policy_'+key,folder/'strategy.json',reason if key=='v1' else 'coverage_purpose_mismatch')
    def promote(s,bindings):
        del s['rehearsal']
        s['purpose'] = reg.PURPOSE
        bindings['plan']['purpose'] = reg.PURPOSE
    stop('promote',altered('promote',rehearsal,promote),reason)
    stop('strip',altered('strip',rehearsal,lambda s,v:s.pop('rehearsal')),'coverage_purpose_mismatch')
    stop('mixed',altered('mixed',real,lambda s,v:v.update(s3_ref='outputs/W2-B1/dagain_approve/s3-review.json')),
         'strategy_binding_changed')
    grant = (docs[1]['s3_hash'],sha((rehearsal/'strategy.json').read_bytes()))
    with patch.object(reg,'REHEARSAL',RUNS['a']),patch.object(reg,'RUN',grant), \
            patch.object(a.ce,'synthetic_grant',return_value=(ROOT,a.SOURCE,f.BASELINE,m.METHOD,docs[2]['s3_hash'])):
        stop('old_permit',real/'strategy.json',DENY)
    # Reverse direction only: restore historical rehearsal conditions.
    with patch.object(reg,'local',return_value=False),c.binding(RUNS['a'],grant):
        x.strategy('reverse_review',ROOT/docs[2]['s3_ref'],status=1,reason=reason)
        stop('reverse_strategy',real/'strategy.json','coverage_purpose_mismatch')
        def demote(s,bindings):
            del s['purpose']
            s['rehearsal'] = reg.NOTICE
            del bindings['plan']['purpose']
        stop('demote',altered('demote',real,demote),reason)


def isolated(batch):
    assert ROOT.parts[-3:]==('outputs','_scratch',batch)
    assert Path(sys.executable)==public.HOST/'.venv/Scripts/python.exe'
    assert all(Path(os.environ[k])==public.HOST/'.cache/tmp' for k in ('TEMP','TMP','TMPDIR'))
    assert os.environ['PYTHONPATH']==os.pathsep.join(str(ROOT/n) for n in ('src','tests'))
    probe()
    command = [sys.executable,'-B','-m','test_coverage_registration','--batch',batch,'--isolated']
    with (ROOT.parent.parent/batch/'registration.log').open('xb') as log:
        code = subprocess.call(command,stdout=log,stderr=subprocess.STDOUT)
    assert code==0
    prior = read(c.D/'audit.json')
    assert len(prior['commands'])==210 and len(prior['planning'])==59 and prior['workers']==15
    assert prior['pin']==PIN and not prior['rehearsal']
    env = read(b.B/'audit.json')['environment']
    for key,items in read(c.D/'profiles.json')['runs'].items():
        pin,root,target,legacy,version = items
        assert pin==PIN and Path(root)==ROOT
        RUNS[key] = (pin,ROOT,Path(target),Path(legacy),version)
    b.B = D/'upstream'
    x.D = D
    sys.addaudithook(observe)
    sys.addaudithook(x.guard)
    with b.no_source_probes(),patch.object(f,'environment',return_value=env),ExitStack() as stack:
        db = [stack.enter_context(patch.object(duckdb,op,side_effect=AssertionError('database access')))
              for op in ('execute','connect','sql')]
        spawn = stack.enter_context(patch.object(mp.get_context('spawn'),'Process',side_effect=AssertionError('spawn')))
        for name,key in [('da','a'),('db','b'),('dagain','a')]:
            with source(key):
                normal(name)
        assert len({r['strategy']['bindings_hash'] for r in REPLAY.values()})==3
        assert len({r['s3']['s2_receipt_hash'] for r in REPLAY.values()})==3
        with source('a'):
            decisions()
            isolation()
        for key in c.BASIS:
            with source('contract' if key=='contract_v1' else 'a'),c.alternate(key):
                b.diagnose('drift_'+key,reason='registration_basis_mismatch')
        with source('a'):
            with patch.object(a.ce,'INDEPENDENT',a.ce.INDEPENDENT+' '):
                issue = b.diagnose('drift_query',reason='registration_mismatch')
                assert issue['object']=='覆盖 v2 登记依据' and '演练' not in str(issue)
            x.verify('old_v2',a.OUTPUT/'run_ca','both')
            x.verify('old_v1',a.OUTPUT/'run_a','both')
        with patch.object(a,'OUTPUT',ROOT/'outputs/synthetic/runs'):
            x.verify('counts',a.OUTPUT/'normal',options=['--bucket','pv'])
        assert not b.BLOCKED and not spawn.call_count and not any(q.call_count for q in db)
    assert reg.local() and not reg.active() and not mp.active_children()
    put(D/'audit.json',dict(loaded=x.loaded(),previous=command,exit_status=code,upstream=b.CAPTURES,
        commands=x.COMMANDS,probes=b.BLOCKED,spawn=spawn.call_count,database=[q.call_count for q in db],
        csv=[path for path,mode in EVENTS if path.lower().endswith('.csv')],events=EVENTS.copy()))
    print('D complete',len(b.CAPTURES),len(x.COMMANDS),flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch',required=True,choices=[public.BATCH])
    parser.add_argument('--isolated',action='store_true',required=True)
    args = parser.parse_args()
    if not __debug__ or os.name!='nt' or ROOT!=Path.cwd() or not sys.dont_write_bytecode:
        raise RuntimeError('Windows project root and assertions required')
    env = public.environment()
    assert ROOT.parts[-3:]==('outputs','_scratch',args.batch)
    put(ROOT/'environment'/(__spec__.name+('-regression' if getattr(args,'regression',False) else '')+'.json'),env)
    if args.isolated:
        isolated(args.batch)
        return 0


if __name__=='__main__':
    raise SystemExit(main())
