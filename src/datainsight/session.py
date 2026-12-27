"""Offline synthetic selection. Single writer, trusted installation and local receipts."""
import argparse
import json
import re
import sys
import uuid
from hashlib import sha256

from . import coverage_method as coverage, coverage_registration as registration
from . import feasibility as f, feasibility_rules as counts, planning_methods as methods
from . import profile as p, profile_templates as templates
from .inspection import BoundaryError, check_components

ROOT = p.ROOT
COUNT_FORMAT = 'synthetic-count-selection-v2'
COUNT_PURPOSE = 'synthetic_count_review'
HOME = ROOT / 'outputs/selections'
QUESTIONS = {'count': registration.COUNT_QUESTION, 'coverage': coverage.QUESTION}
STAGES = ('start', 'profile', 'recognize', 'diagnose', 's2', 'plans', 's3', 'strategy')
CHOICES = {'recognize': ['recognize', 'reject'], 's2': ['accept', 'supplement', 'reject'],
           's3': ['approve_definition', 'reject'], 'strategy': ['preserve_all', 'reject']}
SCHEMA = [dict(name=name, type='VARCHAR') for name in p.COLUMNS]
# Reviewed working bytes, independent of operator requests.
PINS = {
    "configs/pv-buy-coverage-question-v1.json": "43d27d1ac7da19126ae9e2261582b7037bbfa03c07d843cc53e2993b139fc915",
    "configs/w1b-read-contract-v1.json": "42d635817eb6aa558f514ef5cfe2dcda980387cb0fb21076b9f04c2f41ad4c08",
    "configs/w2a-question-v1.json": "200ae28ffb5492c3bc891eec16896f85ca103324ec8117a4885ea867d7fa9889",
    "src/datainsight/__init__.py": "464ada1612147f1a01c68b865459ecd89141a77bba9337d622d2325b7b127e45",
    "src/datainsight/analysis.py": "1d47b2e5d5562589b2adc3367f0ad1dca8ae7867d888743f77fd73553ff7c380",
    "src/datainsight/coverage_execution.py": "46e79ce41de8d600db21ce223c126dd70bb0cedd396dbb7705ebc6f0137f6615",
    "src/datainsight/coverage_method.py": "1b10260098e9ce653b4177e84fdc81d83b6fd39b1bd91bb8aa5f2b5b4ec92c05",
    "src/datainsight/coverage_registration.py": "b336a0a24a81dc42822af167a049db39f3115c1bc01e648fd48bbde1a5db98fd",
    "src/datainsight/diagnostics.py": "d2e1dade1397c54bdeef43ff0cdce947dc6778d97d84e8b7b060f99496fd78bc",
    "src/datainsight/feasibility.py": "a0c4c785a861e8bf09b425c10de238b7f0c64f7ecc8a7d09ff567f4b1e423048",
    "src/datainsight/feasibility_rules.py": "5b373b52fb33f509f2f73892697aff2c22d1cf35ea2533a1c51b8fd0f04675a7",
    "src/datainsight/inspection.py": "a4a1213b1adabbd1c593c5e3abbcfb934f955635709d68a89d0a8b58e5eb3b4e",
    "src/datainsight/planning.py": "36480c7085088b902599dad41876190ef075a4abd3cfa0a5f4fcdd7c25037c02",
    "src/datainsight/planning_methods.py": "c158f87f997a07404d9faddfa578a72f19f56c607b8d2316f86db80f2b9cbc30",
    "src/datainsight/profile.py": "df69d33e5c3e304d98c29e3b4f7e4617ff92f00df78322b8a70399b670cfed01",
    "src/datainsight/profile_templates.py": "70521852cfb16d90cf5d8bf1fcdb62edc9fa7f4b4cc794d41d1b412a2da5e904",
    "configs/synthetic.json": "d2e01e85926cedc3dcf59f56ce8dea87e6319d3cce0f9b516176b7bf0f62cd86"
}

def require(ok, reason, **details):
    if not ok:
        f.fail(reason, **details)


def identity(data):
    return dict(bytes=len(data), sha256=sha256(data).hexdigest())


def read(path):
    check_components(path)
    require(path.is_file() and path.stat().st_nlink == 1, 'missing_or_alias', object=str(path))
    return path.read_bytes()


def fixed(name):
    data = read(ROOT / name)
    require(identity(data)['sha256'] == PINS[name], 'basis_changed', object=name)
    return data


def start(ref, source, question):
    require(question in QUESTIONS, 'question_not_allowed')
    grant = json.loads(fixed('configs/synthetic.json')).get(source)
    require(grant and grant['id'] == source and 'profile' in grant['operations'],
            'source_not_allowed')
    for name in PINS:
        fixed(name)
    p.check_contract(p.load_read_contract())
    q = QUESTIONS[question]
    return dict(format=COUNT_FORMAT if question=='count' else 'synthetic-selection-v1', analysis=ref, source=grant, basis=PINS,
                question=question, request=json.loads(fixed(q)), registry=registration.select(q),
                purpose=COUNT_PURPOSE if question=='count' else registration.PURPOSE, scope='synthetic_only', s6='pending')


def fingerprint(grant):
    allowed = json.loads(fixed('configs/synthetic.json')).get(grant['id'])
    require(allowed == grant and 'profile' in grant['operations'], 'source_not_allowed')
    path = ROOT / grant['path']
    actual = identity(read(path))
    require(all(actual[k] == grant[k] for k in actual), 'source_version_changed',
            expected=grant, actual=actual)
    return actual


def compute(grant):
    p.check_contract(p.load_read_contract())
    before = fingerprint(grant)
    source = str(ROOT / grant['path'])
    conn, settings = p.connect_profile()
    try:
        def query(sql):
            return conn.execute(sql, [source])

        strict = 'SELECT COUNT(*), ' + ', '.join('COUNT(' + c + ')' for c in p.COLUMNS)
        totals = query(strict + ' FROM ' + p.READ_RELATION).fetchone()
        schema = query('SELECT * FROM ' + p.READ_RELATION + ' LIMIT 0').description
        require([dict(name=c[0], type=str(c[1])) for c in schema] == SCHEMA, 'reading_schema')
        rows = {}
        for t in templates.ProfileTemplateId:
            cursor = query(templates.build_template(t))
            fields = tuple(c[0] for c in cursor.description)
            require(fields == templates.FIELDS[t], 'profile_result_schema')
            rows[t.value] = [dict(zip(fields, r)) for r in cursor.fetchmany(101)]
        return dict(before=before, after=fingerprint(grant), settings=settings,
                    totals=list(totals), rows=rows)
    except p.duckdb.Error:
        f.fail('strict_csv_parse_failed')
    finally:
        conn.close()


def profile_files(context, raw):
    g = context['source']
    expected = {k: g[k] for k in ('bytes', 'sha256')}
    require(raw['before'] == raw['after'] == expected, 'fingerprint_conflict')
    result = dict(fingerprint=dict(source=g, before=expected, after=expected))
    refs = {}
    prefix = 'outputs/selections/' + context['analysis'] + '/profile/'
    for t in templates.ProfileTemplateId:
        key = t.value
        rows = p.validate_profile_result(t, raw['rows'][key]).rows
        result[key] = rows
        evidence = key + '-query'
        result[evidence] = dict(template=key, version=templates.VERSION,
                                template_sha256=templates.template_hash(t),
                                sql=templates.build_template(t), parameters=[str(ROOT / g['path'])],
                                settings=raw['settings'], result=identity(f.encoded(rows)))
        refs[key] = dict(result_ref=prefix + key + '.json', values=rows,
                         evidence_ref=prefix + evidence + '.json',
                         result_sha256=identity(f.encoded(rows))['sha256'],
                         evidence_sha256=identity(f.encoded(result[evidence]))['sha256'])
    n = result['summary'][0]['row_count']
    cols = result['columns']
    ts = result['timestamp'][0]
    require(raw['totals'] == [n] + [n-c['null_count'] for c in cols]
            and all(0 <= c['cardinality'] <= n-c['null_count'] for c in cols)
            and sum(result['behaviours'][0].values()) == n
            and result['behaviours'][0]['missing'] == cols[3]['null_count']
            and ts['null_count'] == cols[4]['null_count']
            and sum(ts[k] for k in ('null_count','format_failed','range_failed','valid_integer')) == n,
            'profile_conflict')
    result['profile'] = dict(status='computed_pending_finalization', analysis=context['analysis'],
        dataset_version=g['sha256'], metric_refs=refs, reading_schema=SCHEMA,
        profile_identity=dict(profile_ref=prefix+'profile.json'),
        read_contract_sha256=PINS['configs/w1b-read-contract-v1.json'],
        totals=raw['totals'], settings=raw['settings'], fingerprint=identity(f.encoded(result['fingerprint'])))
    return result


def rebuild_profile(directory, context):
    body = json.loads(read(directory/'profile.json'))
    fp = json.loads(read(directory/'fingerprint.json'))
    rows = {t.value: json.loads(read(directory/(t.value+'.json'))) for t in templates.ProfileTemplateId}
    return profile_files(context, dict(**{k: body[k] for k in ('totals','settings')},
                         before=fp['before'], after=fp['after'], rows=rows))


def diagnose(context, profile, terminal):
    require('selection' in context['source']['operations'], 'selection_not_allowed')
    snap = dict(profile, input_manifest=dict(files=terminal['files']))
    if context['question'] == 'coverage':
        diagnosis = coverage.evaluate(snap, f.fail)
        rules = coverage.rules()
    else:
        rules = counts.registered_rules()
        diagnosis = counts.evaluate(context['request'], snap, rules)
    return dict(diagnosis=dict(**diagnosis, completed=True, rules=rules,
                question_ref=QUESTIONS[context['question']], evidence_refs=snap['metric_refs']))


def plan(context, diagnosis):
    require(diagnosis['eligible_method_ids'] == context['registry']['method_ids'], 'method_mismatch')
    make = registration.selected_candidate if context['question'] == 'coverage' else methods.candidate
    return dict(plans=[make(diagnosis)])


def decision(stage, context, previous, fields):
    choice, actor, confirmed, recorded = fields
    require(choice in CHOICES[stage], 'choice_invalid')
    require(isinstance(actor, str) and re.fullmatch(r'sim-[A-Za-z0-9_-]{1,48}', actor), 'actor_invalid')
    f.timestamp(confirmed)
    f.timestamp(recorded)
    return {stage: dict(format='selection-decision-v1', stage=stage, analysis=context['analysis'],
             purpose=context['purpose'], decision=choice, actor=actor, simulated=True,
             confirmed_at=confirmed, recorded_at=recorded, basis='explicit_cli_after_display',
             reviewed=previous, dataset_version=context['source']['sha256'])}


def terminal(ref, stage, previous, files):
    folder = HOME/ref/stage
    manifest = [dict(path=(folder/(k+'.json')).relative_to(ROOT).as_posix(),
                     **identity(f.encoded(value))) for k,value in files.items()]
    return dict(analysis=ref, stage=stage, status='success', format='selection-terminal-v1',
                previous=previous, files=manifest)


def publish(ref, stage, previous, files):
    folder = HOME/ref/stage
    check_components(folder)
    folder.mkdir(parents=True, exist_ok=False)
    for key,value in files.items():
        with (folder/(key+'.json')).open('xb') as stream:
            stream.write(f.encoded(value))
    with (folder/'terminal.json').open('xb') as stream:
        stream.write(f.encoded(terminal(ref, stage, previous, files)))
    with (HOME/(ref+'.'+stage)).open('xb') as stream:
        stream.write(f.encoded(identity(read(folder/'terminal.json'))))


def expected(stage, state, folder):
    if stage == 'start':
        obj = json.loads(read(folder/'start.json'))
        if obj.get('question')=='count' and obj.get('format')=='synthetic-selection-v1':
            f.fail('selection_only_legacy',object='start')
        return dict(start=start(state['ref'], obj['source']['id'], obj['question']))
    context = state['start']
    if stage == 'profile':
        return rebuild_profile(folder, context) if folder else profile_files(context, compute(context['source']))
    if stage == 'diagnose':
        return diagnose(context, state['profile'], state['profile_terminal'])
    if stage == 'plans':
        return plan(context, state['diagnosis'])
    obj = json.loads(read(folder/(stage+'.json')))
    if stage == 'strategy' and obj.get('purpose') != context['purpose']:
        f.fail('coverage_purpose_mismatch' if context['question']=='coverage' else 'count_purpose_mismatch')
    return decision(stage, context, state['previous'],
                    [obj[k] for k in ('decision','actor','confirmed_at','recorded_at')])


def recover(ref):
    require(re.fullmatch('[0-9a-f]{32}', ref), 'reference_invalid')
    root = HOME/ref
    check_components(root)
    require(root.is_dir(), 'analysis_missing')
    dirs = {item.name for item in root.iterdir()}
    marks = {item.name for item in HOME.iterdir() if item.name.startswith(ref+'.')}
    state = dict(ref=ref, previous=None, last=None)
    try:
        for stage in STAGES:
            folder = root/stage
            if stage not in dirs:
                require(not dirs and not marks and state['last'], 'chain_gap', object=stage)
                state['next'] = stage
                return state
            dirs.remove(stage)
            mark = ref+'.'+stage
            require(mark in marks, 'navigation_missing', object=stage)
            marks.remove(mark)
            check_components(folder)
            obj = expected(stage, state, folder)
            require({x.name for x in folder.iterdir()} == {k+'.json' for k in obj}|{'terminal.json'},
                    'directory_conflict', object=stage)
            for k,v in obj.items():
                require(read(folder/(k+'.json')) == f.encoded(v), 'artifact_changed', object=k)
            end = terminal(ref, stage, state['previous'], obj)
            require(read(folder/'terminal.json') == f.encoded(end), 'terminal_conflict', object=stage)
            link = identity(f.encoded(end))
            require(read(HOME/mark) == f.encoded(link), 'navigation_conflict', object=stage)
            state.update(obj, previous=link, last=stage)
            if stage == 'profile':
                state['profile_terminal'] = end
            if stage in CHOICES and obj[stage]['decision'] != CHOICES[stage][0]:
                require(not dirs and not marks, 'negative_decision_conflict')
                state['next'] = 'stopped'
                return state
        require(not dirs and not marks, 'directory_conflict')
        state['next'] = 'blocked'
        return state
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        details = getattr(exc, 'details', {})
        f.fail(str(exc) if isinstance(exc,(BoundaryError,f.BoundaryError)) else 'invalid_stage',
               last_trusted=state['last'], failed_stage=stage, **details)


def display(state, concise=False):
    c = state['start']
    todo = state['next']
    view = dict(ref=state['ref'], question=c['request'], purpose=c['purpose'], source=c['source'],
                last=state['last'], next=todo, source_current='unchecked_by_status',
                instruction={'stopped':'negative decision recorded; start new analysis',
                             'blocked':'selection only; no execution'}.get(todo, 'run '+todo+' '+state['ref']),
                limitations=coverage.LIMITS if c['question']=='coverage' else counts.LIMITATIONS)
    for key in ('profile','diagnosis','plans',*CHOICES):
        if key in state:
            view[key] = state[key]
    if todo == 'plans':
        view['preview'] = plan(c, state['diagnosis'])
    if todo=='blocked' and c['question']=='count':
        from . import session_run
        view.update(session_run.progress(state))
    elif todo=='blocked':
        view.update(next='wait',instruction='覆盖仅限选择，等待本次运行授权。')
    if concise:
        view = {k:v for k,v in view.items() if k not in ('profile','diagnosis','plans','limitations')}
        view['decisions'] = {k:view.pop(k)['decision'] for k in CHOICES if k in view}
    print(json.dumps(view, ensure_ascii=False), flush=True)


def execute(ref):
    state = recover(ref)
    require('selection' in state['start']['source']['operations'], 'selection_not_allowed')
    require(state['next']=='blocked', 'strategy_required')
    if state['start']['question']=='count':
        from . import session_run
        return session_run.execute(ref)
    registration.authorize(f, dict(plan=state['plans'][0]), state['strategy'])
    f.fail('coverage_run_not_authorized')


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, json.dumps(dict(reason='not_checked',reviewable=False,error=message))+'\n')


def main():
    parser = Parser(description='Synthetic only: new SOURCE count|coverage; ACTION REF; review REF BUCKET; verify-report ABS_DIR BUCKET')
    parser.add_argument('action', choices=['new','status','check','execute','review','verify-report',*STAGES[1:]])
    parser.add_argument('key')
    parser.add_argument('question', nargs='?')
    args = parser.parse_args()
    action, ref = args.action, args.key
    try:
        if action in ('review','verify-report'):
            from . import session_run
            from pathlib import Path
            check = session_run.verify if action=='verify-report' else session_run.review
            reply = check(Path(ref) if action=='verify-report' else ref, args.question)
            print(json.dumps(reply,ensure_ascii=False))
            return 0
        require((action=='new') == (args.question is not None), 'arguments_invalid')
        if action == 'new':
            ref = uuid.uuid4().hex
            publish(ref, 'start', None, dict(start=start(ref,args.key,args.question)))
        elif action == 'execute':
            print(json.dumps(execute(ref),ensure_ascii=False))
            return 0
        elif action != 'status':
            state = recover(ref)
            if action == 'check':
                print(json.dumps(fingerprint(state['start']['source'])))
                return 0
            require(action == state['next'], 'wrong_stage', next=state['next'])
            if action in CHOICES:
                display(state)
                choice = input('模拟决定 '+ '/'.join(CHOICES[action]) + '/cancel > ').strip()
                if not choice or choice == 'cancel':
                    f.fail('cancelled')
                actor = input('模拟操作者 sim-NAME > ').strip()
                when = input('模拟确认时刻 ISO 8601 含时区 > ').strip()
                obj = decision(action, state['start'], state['previous'], (choice,actor,when,f.now()))
                if action == 's2' and choice == 'accept':
                    require(state['diagnosis']['capability']=='supported'
                            and state['diagnosis']['eligible_method_ids'], 'not_eligible')
            else:
                obj = expected(action, state, None)
            require(recover(ref)==state, 'review_changed')
            publish(ref, action, state['previous'], obj)
        display(recover(ref),concise=action=='status')
        return 0
    except (EOFError, KeyboardInterrupt):
        print('cancelled', file=sys.stderr)
        return 2
    except (ValueError, OSError, KeyError, TypeError, IndexError) as exc:
        reason = str(exc) if isinstance(exc,(BoundaryError,f.BoundaryError)) else 'operation_failed'
        details = getattr(exc,'details',{})
        hint = '保留原件。上游不可核实时新建分析，重新认可、接受、批准和确认保留。旧包可按原目录独立核查。'
        if reason in ('count_not_authorized','count_permission_changed','coverage_run_not_authorized'):
            hint = '决定未授予执行权，等待对应许可。'
        elif reason in ('navigation_interrupted','already_completed'):
            hint = '已有成功终态，勿重复执行。用 status 查找原包。'
        elif reason in ('run_failed','unverified','run_navigation_conflict','run_order_conflict'):
            hint = '不能据此送审。保留原包，按引用查状态；导航冲突时按原目录独立核查，禁止盲目重试。'
        elif reason in ('wrong_stage','cancelled','choice_invalid','actor_invalid','invalid_text','invalid_timestamp'):
            hint = '本次未提交。用 status 核对待办和已有决定。'
        elif reason in ('wrong_target','not_checked'):
            hint = '请指定原计数执行目录或有效计数引用及一个已登记分组。'
        elif reason=='source_version_changed':
            hint = '仅适用原版本。换版须新建分析并重新决定。'
        if reason=='wrong_target':
            hint = '目标不符，请核对执行目录或分析引用，不能使用策略目录。'
        if reason=='selection_only_legacy':
            hint = '旧版仅供选择，未授权执行。请新建分析并重新作出四次决定。'
        if reason=='unverified' and details.get('last_trusted')=='strategy':
            hint = '策略仍可信，执行包无法核实。保留现场，不自动重算；核查原包或另建分析。'
        print(json.dumps(dict(reason=reason,reviewable=False,impact=hint,**details),
                         ensure_ascii=False), file=sys.stderr)
        return 1 if reason in ('run_failed','unverified','navigation_interrupted') else 2


if __name__ == '__main__':
    sys.exit(main())

