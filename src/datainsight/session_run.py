"""Offline selection v2 counts. Only execute() starts an attempt. No ambient permissions."""
import json
import multiprocessing as mp
import os
import re
import sys
import time
import uuid
from pathlib import Path

from . import analysis as a, feasibility as f, session as s, report_review as report
from .inspection import check_components

ROOT = s.ROOT
RUNS = ROOT / 'outputs/count-runs'
PERMIT = 'a0b7ff4f5cb117d2b3899c75c4da8733f671b46021a8bba098627a59bfd3c916'
FORMAT = 'synthetic-counts-zh-v2'
SETTINGS = ("SELECT name, value FROM duckdb_settings() WHERE name IN "
            "('memory_limit','threads','temp_directory','extension_directory',"
            "'autoinstall_known_extensions','autoload_known_extensions',"
            "'allow_unsigned_extensions','enable_external_access')")
require = s.require
raw = f.encoded
digest = f.digest


def hash_doc(value):
    return digest(raw(value))


def allowed(state):
    path = ROOT / 'configs/count-scope.json'
    check_components(path)
    if not path.is_file():
        return False
    data = s.read(path)
    require(digest(data) == PERMIT, 'count_permission_changed', object=path.name)
    policy = json.loads(data)
    ctx = state['start']
    return (ctx['format'] == policy['selection'] and ctx['source'] in policy['sources']
            and ctx['question'] == 'count' and ctx['purpose'] == s.COUNT_PURPOSE
            and state['strategy']['decision'] == policy['strategy']
            and state['plans'][0]['method_id'] == policy['method'])


def bindings(state, policy=None):
    ctx = state['start']
    if policy is None:
        policy = s.read(ROOT/'configs/count-scope.json').decode()
    require(digest(policy.encode())==PERMIT and ctx['source'] in json.loads(policy)['sources'],
            'count_permission_changed')
    return dict(policy=policy,format=FORMAT, analysis=state['ref'], permit=PERMIT, start=ctx,
                source_path=str(ROOT / ctx['source']['path']), dataset_version=ctx['source']['sha256'],
                read_contract_hash=state['profile']['read_contract_sha256'],
                profile=state['profile'], fingerprint=state['fingerprint'],
                profile_terminal=state['profile_terminal'], diagnosis=state['diagnosis'],
                plan=state['plans'][0], decisions={k:state[k] for k in s.CHOICES},
                strategy_terminal=state['previous'])


def load(ref):
    state = s.recover(ref)
    require(state['next']=='blocked', 'strategy_required')
    require(allowed(state), 'count_not_authorized')
    return bindings(state)


def validate_snapshot(ref, b):
    """Recreate the immutable selection chain from the package alone."""
    ctx = b['start']
    g = ctx['source']
    require(ctx['analysis']==ref and ctx['question']=='count' and ctx['basis']==s.PINS
            and ctx['purpose']==s.COUNT_PURPOSE and ctx['format']==s.COUNT_FORMAT
            and ctx['s6']=='pending' and ctx['scope']=='synthetic_only'
            and ctx['request']==dict(schema_version='1.0', question_id='w2a-behaviour-records',
                question_version='v1', intent='behaviour_record_counts', requested_unit='raw_record')
            and ctx['registry']==s.methods.registered_methods() and g['contract']=='1.0'
            and g['purpose']=='synthetic_only' and g['path']=='synthetic/'+g['id']+'.csv'
            and 'selection' in g['operations'], 'invalid_selection')
    f.hash_value(g['sha256'])
    profile = b['profile']
    data = dict(settings=profile['settings'], totals=profile['totals'],
                rows={k:v['values'] for k,v in profile['metric_refs'].items()},
                before=b['fingerprint']['before'], after=b['fingerprint']['after'])
    reconstructed = dict(ref=ref, previous=None)
    for stage in s.STAGES:
        if stage=='start':
            obj = dict(start=ctx)
        elif stage=='profile':
            obj = s.profile_files(ctx, data)
        elif stage=='diagnose':
            obj = s.diagnose(ctx, reconstructed['profile'], reconstructed['profile_terminal'])
        elif stage=='plans':
            obj = s.plan(ctx, reconstructed['diagnosis'])
        else:
            approval = b['decisions'][stage]
            obj = s.decision(stage, ctx, reconstructed['previous'],
                    (s.CHOICES[stage][0], approval['actor'], approval['confirmed_at'], approval['recorded_at']))
        end = s.terminal(ref, stage, reconstructed['previous'], obj)
        reconstructed.update(obj, previous=s.identity(raw(end)))
        if stage=='profile':
            reconstructed['profile_terminal'] = end
    require(raw(bindings(reconstructed,b['policy']))==raw(b), 'package_binding_mismatch')


def fingerprint(b, phase, end):
    a.remaining(end)
    source = b['start']['source']
    require(json.loads(s.fixed('configs/synthetic.json')).get(source['id'])==source
            and b['source_path']==str(ROOT/source['path']), 'source_not_allowed')
    actual = s.identity(s.read(ROOT/source['path']))
    expected = {k:source[k] for k in actual}
    reason = dict(parent='source_version_changed', child='worker_source_version_changed',
                  after='source_changed_during_execution')[phase]
    require(actual==expected, reason, expected=expected, actual=actual, object=source['id'])
    a.remaining(end)
    return actual


def calculate(ref,expected,b):
    require(raw(recheck(ref,expected,'worker'))==raw(b),'worker_binding_changed')
    import duckdb
    require(sys.version_info[:3]==(3,12,9) and duckdb.__version__=='1.4.1', 'dependency_version_mismatch')
    config = a.expected_configuration()
    for key in ('temp_directory','extension_directory'):
        f.path_check(Path(config[key]),ROOT).mkdir(parents=True,exist_ok=True)
    sql = dict(settings=SETTINGS, **a.fixed_sql())
    connection = duckdb.connect(':memory:',config=dict(config,memory_limit='256MiB'))
    try:
        def query(name):
            return connection.execute(sql[name],[b['source_path']])
        observed = dict(connection.execute(SETTINGS).fetchall())
        require(observed==config,'resource_configuration_mismatch')
        strict = query('strict').fetchone()
        schema = query('schema').description
        columns = [dict(name=i[0],type=str(i[1])) for i in schema]
        require(columns==s.SCHEMA,'read_schema_mismatch')
        cursor = query('behaviours')
        require(tuple(i[0] for i in cursor.description)==a.BUCKETS,'result_schema')
        rows = [dict(zip(a.BUCKETS,row)) for row in cursor.fetchmany(2)]
        s.p.validate_profile_result(s.templates.ProfileTemplateId.BEHAVIOURS,rows)
        total = query('summary').fetchone()[0]
        require(total==strict[0]==sum(rows[0].values()),'result_coverage')
        return dict(sql=sql, parameters=[b['source_path']], query_count=5,
                    engine_configuration=observed, read_schema=columns, strict=list(strict),
                    python_version=sys.version.split()[0], duckdb_version=duckdb.__version__,
                    result=dict(row_count=total,buckets=rows[0]))
    finally:
        connection.close()


def recheck(ref, expected, phase):
    try:
        actual = load(ref)
    except (ValueError, OSError, KeyError, TypeError, IndexError) as exc:
        details = getattr(exc,'details',{})
        kind = 'strategy' if details.get('failed_stage')=='strategy' else 'context'
        f.fail(phase+'_'+kind+'_changed', cause=str(exc), mismatch=details)
    require(hash_doc(actual['decisions']['strategy'])==expected[1],phase+'_strategy_changed')
    require(hash_doc(actual)==expected[0],phase+'_context_changed')
    return actual


def worker(sender, ref, expected, end):
    try:
        b = recheck(ref, expected, 'worker')
        fp = fingerprint(b,'child',end)
        data = calculate(ref,expected,b)
        a.remaining(end)
        sender.send_bytes(raw(dict(ok=True,calculation=data,child=fp,hashes=expected,pid=os.getpid())))
    except BaseException as exc:
        sender.send_bytes(raw(dict(ok=False,reason=str(exc) if isinstance(exc,f.BoundaryError)
                                  else 'worker_computation_failed',details=getattr(exc,'details',{}))))
    finally:
        sender.close()


def supervise(ref, expected, end, observation):
    ctx = mp.get_context('spawn')
    receiver,sender = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=worker,args=(sender,ref,expected,end))
    proc.start()
    sender.close()
    observation.update(pid=proc.pid,terminated=False)
    try:
        if not receiver.poll(a.remaining(end)):
            f.fail('worker_timeout')
        try:
            reply = json.loads(receiver.recv_bytes(a.LIMIT))
        except (EOFError,OSError,ValueError):
            f.fail('worker_response_invalid')
        proc.join(a.remaining(end))
        require(not proc.is_alive(),'worker_timeout')
        require(proc.exitcode==0,'worker_exit_failed')
        if not reply['ok']:
            f.fail(reply['reason'],**reply['details'])
        require(reply['hashes']==expected and reply['pid']==proc.pid,'worker_binding_changed')
        return reply
    finally:
        if proc.is_alive():
            observation['terminated']=True
            proc.terminate()
            proc.join(5)
            if proc.is_alive():
                proc.kill()
                proc.join(5)
        observation.update(reaped=not proc.is_alive(),exitcode=proc.exitcode)
        receiver.close()
        require(observation['reaped'],'worker_reap_failed')
        proc.close()


def reconcile(b, result):
    refs = b['profile']['metric_refs']
    expected = dict(row_count=refs['summary']['values'][0]['row_count'],
                    buckets=refs['behaviours']['values'][0])
    require(raw(expected)==raw(result), 'profile_reconciliation_failed',expected=expected,actual=result)
    return dict(profile=b['profile']['profile_identity'], profile_terminal=hash_doc(b['profile_terminal']),
                diagnosis=hash_doc(b['diagnosis']), metrics={k:refs[k] for k in ('summary','behaviours')},
                expected=expected, delta={k:0 for k in a.BUCKETS})


def evidence(directory, b, calculation, fps, worker_info):
    result = calculation['result']
    require(type(result['row_count']) is int and result['row_count']==sum(result['buckets'].values())
            and result['row_count']==calculation['strict'][0], 'result_coverage')
    s.p.validate_profile_result(s.templates.ProfileTemplateId.BEHAVIOURS,[result['buckets']])
    require(worker_info['reaped'] is True and worker_info['terminated'] is False
            and type(worker_info['pid']) is int and worker_info['exitcode']==0, 'invalid_worker')
    expected = b['fingerprint']['before']
    require(raw(fps)==raw(dict.fromkeys(('parent','child','after'),expected)),'execution_fingerprint')
    sql = dict(settings=SETTINGS,**a.fixed_sql())
    require(raw(calculation)==raw(dict(result=result,sql=sql,parameters=[b['source_path']],
            strict=b['profile']['totals'],query_count=5,engine_configuration=a.expected_configuration(),
            read_schema=s.SCHEMA,python_version='3.12.9',duckdb_version='1.4.1')),'execution_evidence')
    audit = reconcile(b,result)
    strategy = b['decisions']['strategy']
    claims = a.claims_for(result)
    value = dict(status='success',analysis=b['analysis'],run_id=directory.name,report_format=FORMAT,
            calculation=calculation,output_dir=str(directory),result=result,result_hash=hash_doc(result),
            before=dict(sha256=fps['parent']['sha256'],bytes_read=fps['parent']['bytes']),
            after=dict(sha256=fps['after']['sha256'],bytes_read=fps['after']['bytes']),
            fingerprints=fps,worker=worker_info,
            strict_row_count=calculation['strict'][0],read_schema=s.SCHEMA,deadline_seconds=180,
            bindings_hash=hash_doc(b),strategy_hash=hash_doc(strategy),strategy_receipt=strategy,
            strategy_ref='outputs/selections/'+b['analysis']+'/strategy/strategy.json',
            plan_hash=hash_doc(b['plan']),read_contract_hash=b['read_contract_hash'],
            claims=claims.values,reconciliation=audit,query_count=5,sql=a.fixed_sql(),
            parameters=[b['source_path']],sql_hashes={k:digest(v.encode()) for k,v in a.fixed_sql().items()},
            python_version='3.12.9',duckdb_version='1.4.1',engine_configuration=a.expected_configuration())
    layers = a.validate_s5(a.ExecutionContext(b),a.StrategyReceipt(strategy),a.CalculationEvidence(value),
                           retained_result=raw(result)).value
    require(all(item['state']=='pass' for item in layers.values()),'layer_failed',layers=layers)
    value['validation']=layers
    return value


def package(directory,b,e):
    draft = report.render(directory,e).decode().replace('# 全文件','# 合成样本专用 · 全文件')
    draft = draft.replace('datainsight.analysis verify-report --run-dir "<执行目录>" --bucket buy',
                         'datainsight.session verify-report "<执行目录>" buy')
    draft += ('\n合成分析 '+b['analysis']+'，运行目录标识 '+directory.name+
              '。禁止推断自然人数、支付或转化。S6 pending。\n')
    obj = dict(command='execute',format=FORMAT,analysis=b['analysis'],run_id=directory.name,
               purpose=s.COUNT_PURPOSE,scope='synthetic_only',human_review_state='pending',
               worker=e['worker'],permit=PERMIT,deadline_seconds=180,model_usage='none')
    return {'bindings.json':raw(b),'operation.json':raw(obj),report.CALC:raw(e),
            'validation.json':raw(e['validation']),'result.json':raw(e['result']),'report.md':draft.encode()}


def terminal(directory,files,failure=None):
    return dict(schema_version='session-count-1.0' if failure is None else 'session-count-1.1',
                command='execute',analysis=directory.parent.name,run_id=directory.name,
                human_review_state='pending',format=FORMAT,status='success' if failure is None else 'failed',
                exit_status=0 if failure is None else 1,failure=failure,
                required_hashes={n:digest(data) for n,data in files.items()})


def inspect(directory):
    ref = directory.parent.name
    require(directory.parent.parent==RUNS and re.fullmatch('[0-9a-f]{32}',ref)
            and re.fullmatch('[0-9]{6}-[0-9a-f]{32}',directory.name),'wrong_target')
    check_components(directory)
    require(directory.is_dir(),'wrong_target')
    path = directory/report.FINAL
    check_components(path)
    if not path.exists():
        return dict(status='unverified',reason='missing_terminal',reviewable=False)
    t = json.loads(a.read(path))
    if t['status']=='failed':
        fault = t['failure']
        require(isinstance(fault,dict) and fault.get('reason') and fault.get('phase') and
                raw(terminal(directory,{},fault))==a.read(path),'invalid_failure_terminal')
        return dict(status='run_failed',failure=fault,reviewable=False)
    files = {name:a.read(directory/name) for name in report.FILES}
    require(a.read(path)==raw(terminal(directory,files)), 'terminal_mismatch')
    b = json.loads(files['bindings.json'])
    e = json.loads(files[report.CALC])
    validate_snapshot(ref,b)
    rebuilt = evidence(directory,b,e['calculation'],e['fingerprints'],e['worker'])
    expected = package(directory,b,rebuilt)
    for name,value in files.items():
        require(value==expected[name],'package_changed',object=name)
    return dict(status='success',reviewable=True,b=b,e=e)


def verify(directory,bucket):
    require(bucket in a.BUCKETS,'not_checked')
    try:
        state = inspect(directory)
    except Exception as exc:
        if isinstance(exc,f.BoundaryError) and str(exc)=='wrong_target':
            raise
        f.fail('unverified',cause=str(exc),mismatch=getattr(exc,'details',{}))
    if state['status']!='success':
        f.fail(state['status'],attempt=state)
    b,e = state['b'],state['e']
    index = a.BUCKETS.index(bucket)
    return dict(status='success',reviewable=True,human_review_state='pending',analysis=b['analysis'],
                run_id=directory.name,run_tag=report.tag(directory),directory=str(directory),bucket=bucket,
                value=e['result']['buckets'][bucket],row_count=e['result']['row_count'],
                definition=b['plan']['metric_definition'],claim=e['claims'][index],
                claim_ref=report.CALC+'#/claims/'+str(index),result_ref='result.json#/buckets/'+bucket,
                queries=e['calculation']['sql'],reconciliation=e['reconciliation'],validation=e['validation'],
                files=json.loads(a.read(directory/report.FINAL))['required_hashes'])


def link(directory):
    return dict(analysis=directory.parent.name, run_id=directory.name,
                terminal=s.identity(a.read(directory/report.FINAL)))


def history(state):
    ref = state['ref']
    root = RUNS/ref
    check_components(root)
    records = []
    if not root.exists():
        return records
    entries = sorted(root.iterdir())
    attempts = [p for p in entries if not p.name.endswith('.link')]
    require(all(not p.name.endswith('.link') or p.with_suffix('') in attempts for p in entries),
            'run_navigation_conflict')
    for index,d in enumerate(attempts,1):
        require(d.name.startswith('%06d-'%index),'run_order_conflict')
        marker = d.with_suffix('.link')
        check_components(marker)
        exists = marker.exists()
        try:
            obj = inspect(d)
            if exists:
                require(s.read(marker)==raw(link(d)),'run_navigation_conflict')
            if obj['status']=='success':
                require(index==len(attempts) and raw(obj['b'])==raw(bindings(state,obj['b']['policy'])),'run_owner_conflict')
            records.append(dict(run_id=d.name,directory=str(d),navigation=exists,
                                **{k:v for k,v in obj.items() if k not in ('b','e')}))
        except Exception as exc:
            f.fail('run_navigation_conflict' if str(exc)=='run_navigation_conflict' else 'unverified',
                   object=d.name,cause=str(exc),mismatch=getattr(exc,'details',{}),last_trusted='strategy')
    return records


def write(path,data):
    with path.open('xb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def publish(directory,t,end=None):
    target = directory/report.FINAL
    temp = directory/('pending-'+uuid.uuid4().hex)
    write(temp,raw(t))
    if end is not None:
        a.remaining(end)
    require(not target.exists(),'existing_terminal')
    temp.rename(target)


def execute(ref):
    end = time.monotonic()+180
    b = load(ref)
    past = history(s.recover(ref))
    require(not past or past[-1]['status']!='success','already_completed')
    folder = RUNS/ref/('%06d-'%(len(past)+1)+uuid.uuid4().hex)
    check_components(folder)
    folder.mkdir(parents=True)
    observation = {}
    phase = 'source'
    try:
        expected = [hash_doc(b),hash_doc(b['decisions']['strategy'])]
        before = fingerprint(b,'parent',end)
        phase = 'worker'
        reply = supervise(ref,expected,end,observation)
        phase = 'postcheck'
        after = fingerprint(b,'after',end)
        recheck(ref,expected,'post')
        phase = 'validation'
        validate_snapshot(ref,b)
        value = evidence(folder,b,reply['calculation'],dict(parent=before,child=reply['child'],after=after),observation)
        files = package(folder,b,value)
        phase = 'write'
        for name,data in files.items():
            write(folder/name,data)
        phase = 'publication'
        recheck(ref,expected,'publish')
        for name,data in files.items():
            require(a.read(folder/name)==data,'publication_changed',object=name)
        publish(folder,terminal(folder,files),end)
    except Exception as exc:
        reason = str(exc) if isinstance(exc,f.BoundaryError) else ('write_failed' if isinstance(exc,OSError) else 'execution_failed')
        fault = dict(phase=phase,reason=reason,details=getattr(exc,'details',{}),worker=observation)
        if not (folder/report.FINAL).exists():
            try:
                publish(folder,terminal(folder,{},fault))
            except Exception:
                f.fail('unverified',run_id=folder.name,failure=fault)
        f.fail('run_failed',run_id=folder.name,failure=fault)
    try:
        write(folder.with_suffix('.link'),raw(link(folder)))
    except OSError:
        f.fail('navigation_interrupted',run_id=folder.name)
    return verify(folder,'buy')


def progress(state):
    records = history(state)
    if records and records[-1]['status']=='success':
        return dict(next='review',instruction='已成功，按引用和组名复核，勿重复执行。',attempts=records)
    if not allowed(state):
        return dict(next='wait',instruction='缺本次合成计数许可。保留决定，等待许可。',attempts=records)
    hint = '本次决定有效，需明确发起 execute。'
    if records:
        hint = '上次失败或缺终态，不能送审。保留现场并排除故障，再明确发起新尝试。'
        reason = records[-1].get('failure',{}).get('reason','')
        if 'source' in reason:
            hint = '决定只对原版本有效。核实并恢复原版本后另行发起，换版须新建分析并重新决定。'
        elif 'context' in reason or 'strategy' in reason:
            hint = '证据曾变化。核实完整原件后方可重试，无法恢复须新建分析并重新决定。'
    return dict(next='execute',instruction=hint,attempts=records)


def review(ref,bucket):
    require(bucket in a.BUCKETS,'not_checked')
    state = s.recover(ref)
    require(state['start']['question']=='count' and state['next']=='blocked','wrong_target')
    past = history(state)
    require(past,'wrong_target')
    return verify(Path(past[-1]['directory']),bucket)
