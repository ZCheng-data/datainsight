"""One isolated B1 run. Profile generation and the old regression precede the no-query window."""
import argparse
from contextlib import contextmanager, redirect_stdout, redirect_stderr
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import test_public_evidence as public

ROOT, put, sha = public.ROOT, public.put, public.sha
B = ROOT / 'b1'
Q = ROOT / 'configs/pv-buy-coverage-question-v1.json'
OLD = ROOT / 'configs/w2a-question-v1.json'
CASES = []
CAPTURES = {}
ACTIVE = False
READS = []
BLOCKED = []
SOURCES = {}
METRICS = ('summary', 'columns', 'behaviours')


def read(path):
    return json.loads(path.read_bytes())


def regression():
    import test_diagnostics as diag
    import test_report as report
    strategy = public.regression()
    report.contrast()
    diag.cases(strategy)
    from datainsight import analysis as a
    report.reviews(report.controls(a.OUTPUT / 'normal'))
    diag.audit()


def prior_suite(batch):
    command = [sys.executable, '-B', '-m', 'test_coverage_planning', '--batch', batch,
               '--isolated', '--regression']
    with (ROOT.parent.parent/batch/'regression.log').open('xb') as stream:
        result = subprocess.call(command, stdout=stream, stderr=subprocess.STDOUT)
    cases = [json.loads(line)['case'] for line in (ROOT.parent.parent/batch/'regression.log').read_bytes().splitlines()
             if line.startswith(b'{"case":')]
    put(ROOT/'regression.json', dict(argv=command, exit_status=result, cases=cases))
    assert result == 0 and len(set(cases)) == len(cases) == 135
    print('135 distinct regression cases passed', flush=True)


def guard(event, args):
    if event.startswith(('socket.', 'subprocess.', 'os.system')):
        BLOCKED.append(event)
        raise AssertionError(event)
    if event != 'open' or not isinstance(args[0], str):
        return
    path = Path(args[0]).absolute()
    host = public.HOST
    if (path.is_relative_to(host) or path.is_relative_to(ROOT.parents[2])) and not any(path.is_relative_to(p) for p in
            (ROOT, host / '.venv', host / '.cache/tmp')):
        raise AssertionError('outside isolated project')
    if path.suffix.lower() == '.csv':
        if ACTIVE or path.parent != ROOT/'tests/fixtures/b1':
            BLOCKED.append('csv')
            raise AssertionError('unexpected CSV access')
    if ACTIVE and path.is_relative_to(ROOT) and args[1] in ('r', 'rb'):
        READS.append(path.relative_to(ROOT).as_posix())


@contextmanager
def no_source_probes():
    def observe(operation):
        def checked(path, *args, **kwargs):
            if isinstance(path, (str, bytes, os.PathLike)) and os.fsdecode(path).lower().endswith('.csv'):
                BLOCKED.append(operation.__name__)
                raise AssertionError('CSV metadata access in planning')
            return operation(path, *args, **kwargs)
        return checked
    with patch.object(os, 'stat', observe(os.stat)), patch.object(os, 'lstat', observe(os.lstat)), \
            patch.object(Path, 'resolve', observe(Path.resolve)):
        yield


def samples(extra=None):
    from datainsight import profile, feasibility as f
    from datainsight.inspection import AccessPolicy, SourceRequest, validate_source
    import duckdb
    lines = public.A1.splitlines(keepends=True)
    left, right = (lines[i].split(b',', 1) for i in (0, 5))
    lines[0], lines[5] = right[0]+b','+left[1], left[0]+b','+right[1]
    data = {'a':public.A1, 'b':b''.join(lines), 'empty':b',21,8,pv,12\n"",21,8,buy,13\n'}
    if extra:
        data = extra
    connect = duckdb.connect
    connections = []

    def limited(*args, **kwargs):
        connections.append('profile')
        kwargs['config'] = dict(kwargs['config'], threads='1', memory_limit='256MiB')
        return connect(*args, **kwargs)

    for key, raw in data.items():
        source = ROOT/'tests/fixtures/b1'/(key+'.csv')
        SOURCES[key] = source
        put(source, raw)
        folder = profile.OUTPUT_POLICY.output_root / ('b1-'+key)
        request = SourceRequest('textbook_userbehavior', source, 'file', f.relative(profile.CONTRACT_PATH))
        valid = validate_source(request, AccessPolicy((), source.parent, folder.parent))
        with patch.object(duckdb, 'connect', side_effect=limited):
            profile.run_profile(valid, profile.load_read_contract(), folder)
        profile.verify_profile_references(folder)
        assert read(folder/'profile.json')['dataset_version'] == sha(raw)
        material = {file.name:file.read_bytes() for file in folder.glob('*.json')}
        material['profile.json'] = f.encoded(dict(read(folder/'profile.json'), status='success'))
        package(key, key, material)
    first, second = [read(B/'sources'/key/('b1-'+key)/'profile.json') for key in ('a','b')]
    assert first['dataset_version'] != second['dataset_version']
    assert all(v['values'] == second['metrics'][k]['values'] for k,v in first['metrics'].items())
    result_hashes = {}
    for key, source in SOURCES.items():
        folder = B/'sources'/key/('b1-'+key)
        result_hashes[key] = {}
        for metric in METRICS:
            evidence = read(folder/(metric+'-evidence.json'))
            assert evidence['dataset_version'] == sha(data[key])
            assert evidence['source_path'] == str(source) and evidence['parameters'] == [str(source)]
            result_hashes[key][metric] = sha((folder/(metric+'-result.json')).read_bytes())
            assert result_hashes[key][metric] == evidence['result_sha256']
    if not extra:
        assert SOURCES['a'] != SOURCES['b'] and result_hashes['a'] == result_hashes['b']
    put(B/('extra.json' if extra else 'profiles.json'), dict(digests={k:sha(v) for k,v in data.items()}, equal_metrics=list(first['metrics']),
        declared_inputs={k:f.relative(v) for k,v in SOURCES.items()}, result_hashes=result_hashes,
        preparation_connections=len(connections)))
    return {k:sha(v) for k,v in data.items()}


def package(label, key, contents):
    from datainsight import feasibility as f
    base = B/'sources'/label
    for name, raw in contents.items():
        put(base/('b1-'+key)/name, raw)
    put(base/'production-commands.json', dict(synthetic=True))
    put(base/'acceptance'/f.ACCEPTANCE.name,
        ('synthetic ' + json.loads(contents['profile.json'])['dataset_version']).encode())


@contextmanager
def binding(label, key, version):
    from datainsight import feasibility as f, profile
    base = B/'sources'/label
    archive = base/'acceptance'
    digest = sha((archive/f.ACCEPTANCE.name).read_bytes())
    with patch.object(profile, 'PRODUCTION', SOURCES[key]), \
            patch.object(f, 'LEGACY', base/('b1-'+key)/'profile.json'), patch.object(f,'BASELINE',version), \
            patch.object(f,'ARCHIVE',archive), patch.object(f,'ACCEPTANCE_HASHES',{f.ACCEPTANCE:digest}):
        yield


def passed(name):
    assert name not in CASES
    CASES.append(name)
    print(json.dumps(dict(b1=name)), flush=True)


def invoke(label, module, args, directory, reason=None):
    assert label not in CAPTURES
    argv = [module.__name__, *map(str,args), '--output-dir', str(directory)]
    stdout, stderr = io.StringIO(), io.StringIO()
    start = len(READS)
    with patch.object(sys, 'argv', argv), redirect_stdout(stdout), redirect_stderr(stderr):
        code = module.main()
    raw = stdout.getvalue()
    record = dict(argv=argv, stdout=raw, stderr=stderr.getvalue(), exit_status=code,
                  reads=sorted(set(READS[start:])))
    put(B/'cli'/(label+'.json'), record)
    CAPTURES[label] = code
    assert code == (2 if reason else 0) and not stderr.getvalue() and len(raw.splitlines()) == 1, (label, raw)
    value = json.loads(raw)
    if reason:
        assert value['reason_code'] == reason and value['status']=='failed', (label, value)
        assert all(value[field] for field in ('object','next_step','impact'))
        assert 'DO_NOT_ECHO' not in raw and str(ROOT) not in raw
        if reason != 'output_exists':
            assert not directory.exists()
    else:
        assert value['status']=='success'
        final = read(directory/'final-status.json')
        assert final['run_id']==directory.name and final['command']==args[0]
        assert final['exit_status']==0 and final['status']=='success'
        if 'content_hashes' in final:
            assert all(sha((directory/k).read_bytes())==h for k,h in final['content_hashes'].items())
    passed(label)
    return value


def diagnose(name, question=Q, reason=None):
    from datainsight import feasibility as f
    args = ['diagnose'] + (['--question',question] if question else [])
    folder = f.OUTPUT/name
    reply = invoke(name,f,args,folder,reason)
    if not reason and question==Q:
        assert reply['eligible_method_ids']==['M-PV-BUY-ID-COVERAGE']
        assert not reply['can_generate_plan'] and not reply['execution_allowed']
        assert reply['human_decision']=='pending'
        checks = read(folder/'diagnosis.json')['prerequisite_checks']
        assert len(checks)==len({x['premise'] for x in checks})==6
        assert all(x['state']=='met' and x['evidence'] for x in checks)
    return reply


def decide(name, source, choice='accept', reason=None):
    from datainsight import feasibility as f
    folder = f.OUTPUT/name
    when = f.now()
    reply = invoke(name, f, ['decide','--diagnosis',f.OUTPUT/source/'diagnosis.json','--decision',choice,
                   '--actor','synthetic','--confirmed-at',when],folder,reason)
    if not reason:
        receipt = f.verify_decision(folder/'decision.json')
        assert (receipt['actor'],receipt['confirmed_at'],receipt['decision']) == ('synthetic',when,choice)
        if 'can_generate_plan' in reply:
            assert reply['can_generate_plan']==(choice=='accept') and not reply['execution_allowed']
    return folder/'decision.json'


def candidates(name, decision, reason=None):
    from datainsight import planning as p
    folder = p.OUTPUT/name
    args = ['candidates'] + (['--s2-decision',decision] if decision else [])
    reply = invoke(name,p,args,folder,reason)
    if not reason:
        plans = read(folder/'candidate-plans.json')
        plan, = plans['candidates']
        assert not reply['execution_allowed'] and reply['human_review_state']=='pending'
        assert reply['metric_definition_hash']==plan['metric_definition_hash']
        assert reply['plan_id']==plan['plan_id']=='P-PV-BUY-ID-COVERAGE'
        assert plan['method_id']=='M-PV-BUY-ID-COVERAGE' and not plan['execution_allowed']
        assert all(plan[k]=='v1' for k in ('method_version','metric_definition_version','plan_version'))
        assert plans['question_identity']['ref']=='configs/pv-buy-coverage-question-v1.json'
        assert plans['question_identity']['hash']==sha(Q.read_bytes())
        assert plans['diagnostic_rules_identity']['id']=='R-PV-BUY-ID-COVERAGE'
        metric = plan['metric_definition']
        assert sha((json.dumps(metric, sort_keys=True, indent=2)+'\n').encode())==plan['metric_definition_hash']
        fields = {'records','identified','unidentified','universe','both','pv_only','buy_only','neither'}
        for code in ('pv','buy'):
            fields.update(code+'_'+k for k in ('records','ids','missing','rate'))
            ratio = metric['outputs'][code+'_rate']
            assert ratio['numerator']==code+'_ids' and ratio['denominator']=='universe'
        assert len(fields)==16 and fields==set(metric['outputs'])==set(plan['expected_output_schema'])
        assert metric['rounding']=='ROUND_HALF_UP' and metric['decimal_places']==2
        assert '不适用' in metric['percentage'] and '0.00%' in metric['percentage']
        assert all(s not in json.dumps(plan) for s in ('"values"', '"row_count"', '"cardinality"', '"null_count"'))
        assert [c['evidence'] for c in plan['prerequisites']]==plan['satisfied_evidence']
        assert plans['human_review_state']=='pending'
    return folder/'candidate-plans.json'


def review(name, source, choice='approve', reason=None, fault=None):
    from datainsight import feasibility as f, planning as p
    folder = p.OUTPUT/name
    args = ['review','--plan-set',source,'--decision',choice,'--actor','synthetic','--confirmed-at',f.now()]
    if choice=='approve':
        plan = read(source)['candidates'][0]
        args += ['--selected-plan-id','P-BEHAVIOUR-RECORDS' if fault=='id' else plan['plan_id'],
                 '--selected-plan-version',plan['plan_version'],'--metric-definition-hash',
                 '0'*64 if fault=='hash' else plan['metric_definition_hash']]
        if fault!='confirm':
            args.append('--confirm-metric-definition')
    reply = invoke(name,p,args,folder,reason)
    if not reason:
        receipt = p.verify_review(folder/'s3-review.json')
        assert receipt['decision']==reply['decision']==choice and not reply['execution_allowed']
        assert receipt['acceptance_scope']=='S3_plan_and_metric_only'
        assert receipt['plan_set_ref']==f.relative(source)
        if choice!='approve':
            assert receipt['selected_plan_id'] is None and not receipt['confirm_metric_definition']
    return folder/'s3-review.json'


def refusal(label, expected, fn, *args):
    from datainsight import feasibility as f
    start = len(READS)
    try:
        fn(*args)
    except f.BoundaryError as error:
        assert str(error)==expected, (label,str(error))
        put(B/'refusals'/(label+'.json'), dict(call=fn.__name__, reason_code=str(error),
            details=error.details,
            reads=sorted(set(READS[start:]))))
        passed(label)
    else:
        raise AssertionError(label)


@contextmanager
def alternate(path, label, raw):
    """Keep both byte versions. Restore the original by rename, without overwriting."""
    folder = B/'variants'/label
    folder.mkdir(parents=True)
    held = folder/'held'
    path.rename(held)
    try:
        put(path, raw)
        yield
    finally:
        if path.exists():
            path.rename(folder/path.name)
        held.rename(path)


def questions():
    from datainsight import feasibility as f
    assert diagnose('old', OLD)['eligible_method_ids']==['M-BEHAVIOUR-RECORDS']
    assert diagnose('unspecified',None)['request_state']=='needs_question'
    other = B/'question.json'
    put(other,Q.read_bytes())
    diagnose('wrong_path',other,'question_path_not_allowed')
    for field,value in [('requested_unit','raw_record'),('question_version','v2'),
                        ('question_id','wrong'),('intent','other')]:
        label = 'bad_'+field
        with alternate(Q,label,f.encoded(dict(read(Q),**{field:value}))):
            diagnose(label,Q,'coverage_question_invalid')
    with alternate(OLD,'misplaced',Q.read_bytes()):
        diagnose('misplaced',OLD,'coverage_question_invalid')
    for intent,unit in [('strict_funnel','ordered_user_conversion'),('gmv','currency_amount')]:
        with alternate(OLD,intent,f.encoded(dict(read(OLD),intent=intent,requested_unit=unit))):
            response = diagnose(intent,OLD)
            assert response['capability']=='unsupported' and response['eligible_method_ids']==[]
            decide('deny_'+intent,intent,reason='accept_prerequisites_unmet')
    old = decide('old_accept','old')
    candidates('wrong_accept',old,'coverage_decision_required')
    candidates('no_fallback',None,'file_missing_or_size_boundary')
    candidates('wrong_location',B/'decision.json','path_outside_policy')
    candidates('nested',f.OUTPUT/'other/inner/decision.json','invalid_stage_path')


def profile_controls(version):
    from datainsight import feasibility as f
    base = B/'sources/a/b1-a'
    for label,reason in dict(no_user='reading_schema',no_behaviour='reading_schema',
            missing_summary='coverage_profile_missing',missing_columns='coverage_profile_missing',
            missing_behaviours='coverage_profile_missing',version='evidence_reference_mismatch',
            digest='result_hash_or_values_mismatch',template='coverage_template_mismatch',
            nulls='coverage_column_conflict',cardinality='coverage_column_conflict',
            impossible_zero='coverage_column_conflict',groups='coverage_behaviour_conflict').items():
        files = {p.name:p.read_bytes() for p in base.glob('*.json')}
        profile = json.loads(files['profile.json'])
        if label.startswith('no_'):
            profile['reading_schema'].pop(0 if label=='no_user' else 3)
        elif label.startswith('missing_'):
            del files[label[8:]+'-result.json']
        elif label in ('version','digest','template'):
            name = 'columns-evidence.json'
            evidence = json.loads(files[name])
            evidence[dict(version='dataset_version',digest='result_sha256',template='template_sha256')[label]]='0'*64
            files[name] = f.encoded(evidence)
        else:
            metric = 'behaviours' if label=='groups' else 'columns'
            rows = profile['metrics'][metric]['values']
            if label=='groups':
                rows[0]['pv']+=1
            else:
                rows[0].update({'nulls':dict(null_count=11),'cardinality':dict(cardinality=10),
                                'impossible_zero':dict(cardinality=0)}[label])
            raw = files[metric+'-result.json'] = f.encoded(rows)
            name = metric+'-evidence.json'
            files[name] = f.encoded(dict(json.loads(files[name]),result_sha256=sha(raw)))
        files['profile.json'] = f.encoded(profile)
        package(label,'a',files)
        with binding(label,'a',version):
            diagnose('profile_'+label,Q,reason)


def chain(tag, source=None):
    from datainsight import feasibility as f, planning as p
    if source is None:
        source = tag+'_diagnose'
        diagnose(source)
    decision = decide(tag+'_accept',source)
    plan = candidates(tag+'_plans',decision)
    receipt = review(tag+'_approve',plan)
    value = p.verify_review(receipt)
    assert value['s2_receipt_ref']==f.relative(decision) and value['s2_receipt_hash']==sha(decision.read_bytes())
    assert value['diagnosis_ref']==f.relative(f.OUTPUT/source/'diagnosis.json')
    assert value['plan_set_hash']==sha(plan.read_bytes())
    assert value['dataset_version']==f.BASELINE
    return decision,plan,receipt


def decisions(first):
    from datainsight import feasibility as f, planning as p, analysis, explanation
    decision, plan, receipt = first
    for choice in ('request_data','reject','cancel'):
        skipped = decide('s2_'+choice,'a_diagnose',choice)
        candidates('stop_'+choice,skipped,'s2_not_accepted')
    for choice in ('reject','cancel'):
        review('s3_'+choice,plan,choice)
    for fault,code in [('confirm','metric_confirmation_required'),('id','selected_plan_not_found'),
                       ('hash','metric_hash_mismatch')]:
        review('review_'+fault,plan,reason=code,fault=fault)
    refusal('execution_closed','s3_source_not_allowed',analysis.load_w3_context,receipt)
    refusal('explanation_closed','explanation_review_source_not_allowed',explanation.load_approved_plan,receipt)
    initial = {path.name:sha(path.read_bytes()) for path in plan.parent.iterdir()}
    invoke('duplicate_output',p,['candidates','--s2-decision',decision],plan.parent,'output_exists')
    assert initial=={path.name:sha(path.read_bytes()) for path in plan.parent.iterdir()}
    assert not (ROOT/'outputs/W3').exists()
    assert not p.S2.exists() and not p.DIAGNOSIS.exists()


def altered(label, source, change, *, rehash=True):
    """Independent, marked fault copies only. Never used as successful decisions."""
    from datainsight import feasibility as f
    dest = source.parent.parent/('fault_'+label)
    dest.mkdir()
    files = {path.name:read(path) for path in source.parent.iterdir()}
    terminal = files['final-status.json']
    terminal['run_id'] = files[source.name]['run_id'] = dest.name
    change(files)
    for name, value in files.items():
        if name!='final-status.json':
            put(dest/name,f.encoded(value))
    actual = {name:sha((dest/name).read_bytes()) for name in terminal['content_hashes']}
    if rehash:
        terminal['content_hashes']=actual
    put(dest/'final-status.json',f.encoded(terminal))
    put(B/'faults'/(label+'.json'),dict(source=f.relative(source),target=f.relative(dest/source.name),
        outer_matches=terminal['content_hashes']==actual,observed=actual))
    return dest/source.name


def mutations(a, twice, b):
    from datainsight import feasibility as f, planning as p
    decision,plan,receipt = a
    for label in ('denominator','reference','file_change'):
        def change(files):
            item = files['candidate-plans.json']['candidates'][0]
            if label=='reference':
                ref = item['prerequisites'][-1]['evidence']
                ref['result_ref']=item['prerequisites'][-2]['evidence']['result_ref']
                item['satisfied_evidence'][-1]=deepcopy(ref)
            else:
                item['metric_definition']['outputs']['buy_rate']['denominator']='records'
                item['metric_definition_hash']=sha(f.encoded(item['metric_definition']))
                keys = ('method_id','method_version','rule_version','metric_definition_hash','execution_allowed')
                item['method_hash']=sha(f.encoded({k:item[k] for k in keys}))
        bad = altered(label,plan,change,rehash=label!='file_change')
        reason = 'coverage_stage_changed' if label=='file_change' else 'candidate_plan_changed'
        review('reject_'+label,bad,reason=reason)
        def reroute(files):
            for name in ('s3-review.json','reference-check.json'):
                files[name].update(plan_set_ref=f.relative(bad),plan_set_hash=sha(bad.read_bytes()))
            files['s3-review.json']['metric_definition_hash']=read(bad)['candidates'][0]['metric_definition_hash']
        stale = altered('link_'+label,receipt,reroute)
        refusal('reread_'+label,reason,p.verify_review,stale)
    for label,other in [('same_source',twice),('across_inputs',b)]:
        def swap(files):
            files['s3-review.json'].update(s2_receipt_ref=f.relative(other[0]),
                                          s2_receipt_hash=sha(other[0].read_bytes()))
        bad = altered(label,receipt,swap)
        refusal(label,'s3_receipt_binding_changed',p.verify_review,bad)
    def context_swap(files):
        files['accepted-context.json']['s2_receipt_ref']=f.relative(twice[0])
        files['accepted-context.json']['s2_receipt_hash']=sha(twice[0].read_bytes())
        new = sha(f.encoded(files['accepted-context.json']))
        files['candidate-plans.json']['accepted_context_hash']=files['reference-check.json']['context_hash']=new
    bad = altered('context',plan,context_swap)
    review('reject_context',bad,reason='stored_context_changed')
    bad = altered('invalid_command',decision,lambda files:files['final-status.json'].update(command='diagnose'))
    candidates('reject_command',bad,'invalid_success_terminal')
    bad = altered('actor',decision,lambda files:files['decision.json'].update(actor='other'))
    candidates('reject_actor',bad,'coverage_choice_changed')
    bad = altered('s3_actor',receipt,lambda files:files['s3-review.json'].update(actor='other'))
    refusal('reject_s3_actor','coverage_choice_changed',p.verify_review,bad)
    bad = altered('bad_ref',decision,lambda files:files['decision.json'].update(diagnosis_ref='docs/DO_NOT_ECHO.json'))
    candidates('invalid_ref',bad,'invalid_stage_path')
    assert not any('DO_NOT_ECHO' in v for v in READS)
    diag = f.OUTPUT/'a_diagnose/diagnosis.json'
    def fixture(files):
        files['reference-check.json']['profile_identity'].update(profile_ref='tests/fixtures/w2a/fake/profile.json')
    bad = altered('fixture',diag,fixture)
    decide('fixture_denied',bad.parent.name,reason='coverage_profile_source')
    with alternate(Q,'changed_question',Q.read_bytes()+b' '):
        refusal('question_changed','question_changed',p.verify_review,receipt)
    profile = f.LEGACY.parent/'columns-result.json'
    with alternate(profile,'changed_profile',profile.read_bytes()+b' '):
        refusal('profile_changed','result_hash_or_values_mismatch',p.verify_review,receipt)
    assert p.verify_review(receipt)==read(receipt)


def source_controls(version):
    """Each copy differs from this batch's A1 only at the listed evidence fields."""
    from datainsight import feasibility as f
    base = B/'sources/a/b1-a'
    original = {p.name:p.read_bytes() for p in base.glob('*.json')}
    a, b = str(SOURCES['a']), str(SOURCES['b'])
    scenarios = [('args_'+metric, (metric,), {'parameters':[b]}, 'parameters') for metric in METRICS]
    for name, value in [('missing',None), ('empty',[]), ('extra',[a,b]), ('blank',['']),
                        ('null',[None]), ('type',[12]), ('scalar',a), ('mapping',{'path':'DO_NOT_ECHO'})]:
        scenarios.append(('args_'+name, ('columns',), {'parameters':value}, 'parameters'))
    scenarios.extend([
        ('wrong_source_id', ('behaviours',), {'source_id':'DO_NOT_ECHO'}, 'source_id'),
        ('path_alone', ('summary',), {'source_path':b}, 'source_path'),
        ('one_source', ('columns',), {'source_path':b, 'parameters':[b]}, 'source_path'),
        ('all_sources', METRICS, {'source_path':b, 'parameters':[b]}, 'source_path')])
    ledger = {}
    for label, metrics, updates, field in scenarios:
        files = original.copy()
        changes = {}
        for metric in metrics:
            name = metric+'-evidence.json'
            before = json.loads(original[name])
            after = dict(before, **updates)
            if label=='args_missing':
                del after['parameters']
            diff = {k for k in before if k not in after or before[k]!=after[k]}
            assert diff == set(updates)
            files[name] = f.encoded(after)
            changes[metric] = dict(fields=sorted(diff), original_sha256=sha(original[name]),
                fault_sha256=sha(files[name]), unchanged_result=before['result_sha256'],
                unchanged_template=before['template_sha256'], unchanged_version=before['dataset_version'])
        package(label,'a',files)
        clone = B/'sources'/label/'b1-a'
        assert {p.name:p.read_bytes() for p in clone.glob('*.json')} == files
        assert {k for k in files if files[k]!=original[k]} == {m+'-evidence.json' for m in metrics}
        with binding(label,'a',version):
            reply = diagnose(label,Q,'coverage_'+field)
            assert reply['phase']=='input_validation' and reply['object']==metrics[0]+' 画像 '+field
            assert all(token not in str(reply) for token in ('a.csv','b.csv','UserBehavior.csv','1,11,3,'))
            if label=='args_columns':
                assert diagnose('count_route', OLD)['eligible_method_ids']==['M-BEHAVIOUR-RECORDS']
        ledger[label] = dict(changes=changes, expected_source='a', reason=reply['reason_code'],
                             object=reply['object'], phase=reply['phase'])
    assert original == {p.name:p.read_bytes() for p in base.glob('*.json')}
    put(B/'source-controls.json',ledger)


def recheck_sources(chain_paths):
    from datainsight import feasibility as f, planning as p, profile
    decision, plan, receipt = chain_paths
    folders = [f.LEGACY.parent.parent, f.OUTPUT/'a_diagnose', *(v.parent for v in chain_paths)]
    def identities():
        return {f.relative(path):dict(sha256=sha(path.read_bytes()),mtime=path.stat().st_mtime_ns,
                                     identity=path.stat().st_ino)
                for folder in folders for path in folder.rglob('*') if path.is_file()}

    assert profile.PRODUCTION == SOURCES['a']
    before = identities()
    assert p.verify_review(receipt) == read(receipt)
    code = 'coverage_source_path'
    with patch.object(profile, 'PRODUCTION', SOURCES['b']):
        decide('bound_decide','a_diagnose',reason=code)
        candidates('bound_candidates',decision,code)
        review('bound_review',plan,reason=code)
        refusal('bound_verify',code,p.verify_review,receipt)
        for label in ('bound_decide','bound_candidates','bound_review'):
            capture = read(B/'cli'/(label+'.json'))
            assert json.loads(capture['stdout'])['object']=='summary 画像 source_path'
            assert f.relative(f.LEGACY.parent/'summary-evidence.json') in capture['reads']
        assert read(B/'refusals/bound_verify.json')['details']['object']=='summary 画像 source_path'
        during = identities()
    assert profile.PRODUCTION == SOURCES['a']
    start = len(READS)
    restored = p.verify_review(receipt)
    assert restored==read(receipt)
    after = identities()
    assert before==during==after
    put(B/'source-recheck.json',dict(expected_sequence=['a','b','a'],before=before,during=during,after=after,
        restored_receipt=f.relative(receipt), decision=restored['decision'], reads=sorted(set(READS[start:]))))
    passed('bound_restored')


def isolated(batch):
    global ACTIVE
    prior_suite(batch)
    sys.addaudithook(guard)
    import duckdb
    from datainsight import feasibility as f, planning as p, analysis, planning_methods
    assert ROOT == f.ROOT == p.ROOT == analysis.ROOT
    assert sys.version_info[:3]==(3,12,9) and duckdb.__version__=='1.4.1'
    assert planning_methods.registered_methods()['method_ids']==['M-BEHAVIOUR-RECORDS']
    original = p.S2,p.DIAGNOSIS
    versions = samples()
    host = public.HOST
    assert Path(sys.executable)==host/'.venv/Scripts/python.exe'
    assert all(Path(os.environ[k])==host/'.cache/tmp' for k in ('TEMP','TMP','TMPDIR'))
    assert os.environ['PYTHONPATH']==os.pathsep.join(str(ROOT/n) for n in ('src','tests'))
    env = dict(schema_version='1.0', synthetic_environment=True, executable=sys.executable,
               cwd=str(ROOT), temp_directory=str(host/'.cache/tmp'), python_version=sys.version,
               variables={k:os.environ[k] for k in ('TEMP','TMP','TMPDIR','PYTHONPATH','PYTHONDONTWRITEBYTECODE')},
               product_model_usage='not_applicable')
    ACTIVE = True
    with no_source_probes(), patch.object(f,'environment',return_value=env), \
            patch.object(duckdb,'connect',side_effect=AssertionError('unexpected database')) as connect, \
            patch.object(duckdb,'sql',side_effect=AssertionError('unexpected SQL')) as sql, \
            patch.object(duckdb,'execute',side_effect=AssertionError('unexpected execute')) as execute, \
            patch.object(analysis,'calculate',side_effect=AssertionError('unexpected calculation')) as compute:
        with binding('a','a',versions['a']):
            questions()
            a = chain('a')
            twice = chain('again','a_diagnose')
            decisions(a)
        profile_controls(versions['a'])
        with binding('b','b',versions['b']):
            b = chain('b')
            refusal('prior_profile_denied','coverage_profile_source',p.verify_review,a[2])
        with binding('empty','empty',versions['empty']):
            empty = chain('empty')
            cols = read(f.LEGACY)['metrics']['columns']['values'][0]
            assert cols['cardinality']==0 and cols['null_count']==2
        chains = [a,twice,b,empty]
        assert len({read(v[2])['metric_definition_hash'] for v in chains})==1
        assert len({read(v[2])['s2_receipt_hash'] for v in chains})==4
        assert len({read(v[2])['plan_set_hash'] for v in chains})==4
        with binding('a','a',versions['a']):
            mutations(a,twice,b)
        inherited = CASES.copy()
        assert len(inherited) == 75
        source_controls(versions['a'])
        with binding('a','a',versions['a']):
            recheck_sources(a)
        counters = dict(connect=connect.call_count, sql=sql.call_count, execute=execute.call_count,
                        calculate=compute.call_count, csv=sum(v.lower().endswith('.csv') for v in READS))
        assert not any(counters.values()) and not BLOCKED and not analysis.QUERY_COUNT
    ACTIVE = False
    assert (p.S2,p.DIAGNOSIS)==original
    assert not any('identifier_coverage' in k for k in sys.modules)
    inv = read(ROOT/'inventory.json')
    loaded = {k:v.__file__ for k,v in sys.modules.items() if k.startswith('datainsight') or
              k in ('__main__','test_public_evidence')}
    assert all(Path(path).relative_to(ROOT).as_posix() in inv for path in loaded.values())
    assert all(sha((ROOT/n).read_bytes())==h for n,h in inv.items())
    put(B/'audit.json', dict(cases=CASES, cli=CAPTURES, environment=env, versions=versions, hashes=inv,
        inherited=inherited, added=CASES[len(inherited):], source_probe_attempts=BLOCKED,
        loaded=loaded, planning_counts=counters, blocked=BLOCKED, reads=sorted(set(READS)),
        fixed_references=[f.relative(path) for path in original],
        chains=[[f.relative(path) for path in chain_paths] for chain_paths in chains]))
    print('B1 checks passed',len(CASES),len(CAPTURES),flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch',required=True,choices=[public.BATCH])
    parser.add_argument('--isolated',action='store_true',required=True)
    parser.add_argument('--regression', action='store_true')
    args = parser.parse_args()
    if not __debug__ or os.name!='nt' or ROOT!=Path.cwd() or not sys.dont_write_bytecode:
        raise RuntimeError('windows_project_root_and_assertions_required')
    env = public.environment()
    assert ROOT.parts[-3:]==('outputs','_scratch',args.batch)
    put(ROOT/'environment'/(__spec__.name+('-regression' if getattr(args,'regression',False) else '')+'.json'),env)
    if args.regression:
        regression()
    else:
        from datainsight import coverage_registration as reg
        with patch.object(reg,'local',return_value=False):
            isolated(args.batch)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
