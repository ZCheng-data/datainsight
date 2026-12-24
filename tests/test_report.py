"""One new, synthetic-only isolated batch including the public diagnostics suite."""
import argparse
import csv
import io
import json
import os
import sys
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import test_diagnostics as diag
import test_public_evidence as public
from test_public_evidence import ROOT, put, sha

CALC = 'calculation-evidence.json'
FINAL = 'final-status.json'
FILES = (CALC, 'result.json', 'bindings.json', 'validation.json', 'operation.json', 'report.md')


def contrast():
    from datainsight import analysis as a, feasibility as f
    docs = public.synthetic_context('contrast')
    for path, data in docs.items():
        put(f.ARCHIVE / path.name, data)
    put(a.SOURCE, public.CONTRAST)
    counts = Counter(dict.fromkeys(public.DISTINCT, 0))
    for row in csv.reader(public.CONTRAST.decode().splitlines(), strict=True):
        assert len(row) == 5
        code = row[3]
        counts[code if code in ('pv', 'fav', 'cart', 'buy') else 'other' if code else 'missing'] += 1
    assert counts == public.DISTINCT and len(set(public.DISTINCT.values())) == 6
    strategy = public.build_history(public.CONTRAST, public.DISTINCT)
    diag.execution('contrast', strategy, variant='contrast')
    public.synthetic_context()
    diag.passed('independent_contrast')


def identity():
    return {path.relative_to(ROOT).as_posix(): [path.stat().st_ino, path.stat().st_mtime_ns,
            sha(path.read_bytes()) if path.is_file() else None] for path in ROOT.rglob('*')}


PLAN_CASES = {
    'grain': ('grain_mismatch', 'grain'),
    'missing_column': ('premise_mismatch', '行为列'),
    'missing_aggregate': ('premise_mismatch', '行为汇总'),
    'duplicate_column': ('premise_mismatch', '行为列'),
    'duplicate_aggregate': ('premise_mismatch', '行为汇总'),
    'column_state': ('premise_mismatch', '行为列'),
    'aggregate_state': ('premise_mismatch', '行为汇总'),
    'rule': ('premise_mismatch', 'rule_version'),
    'required': ('premise_mismatch', 'required_fields'),
    'unmet': ('premise_mismatch', 'unmet_conditions'),
    'split_schema': ('reference_mismatch', 'reading_schema'),
    'split_evidence_ref': ('reference_mismatch', 'evidence_ref'),
    'split_result_ref': ('reference_mismatch', 'result_ref'),
    'split_result_sha256': ('reference_mismatch', 'result_sha256'),
    'wrong_schema': ('profile_reference_mismatch', 'reading_schema'),
    'wrong_evidence': ('profile_reference_mismatch', 'evidence_ref'),
    'wrong_result': ('profile_reference_mismatch', 'result_ref'),
    'wrong_digest': ('profile_digest_mismatch', 'result_sha256'),
    'wrong_inventory': ('profile_digest_mismatch', 'result_sha256'),
    'all_digests': ('profile_digest_mismatch', 'result_sha256'),
}


def change_plan(name, bindings):
    plan = bindings['plan']
    checks, refs = plan['prerequisites'], plan['satisfied_evidence']
    entries = {item['path']: item for item in bindings['files']}
    aggregate = checks[1]['evidence']
    registered = entries[aggregate['result_ref']]
    summary = entries[aggregate['result_ref'].replace('behaviours-', 'summary-')]
    assert registered['sha256'] != summary['sha256']
    if name == 'grain':
        plan['grain'] = 'DO_NOT_ECHO'
    elif name.startswith('missing_'):
        checks.pop(int(name == 'missing_aggregate'))
    elif name.startswith('duplicate_'):
        index = int(name == 'duplicate_aggregate')
        checks[1 - index] = checks[index]
    elif name in ('column_state', 'aggregate_state'):
        checks[int(name == 'aggregate_state')]['state'] = 'unmet'
    elif name == 'rule':
        checks[1]['rule_version'] = 'v2'
    elif name == 'required':
        plan['required_fields'] = []
    elif name == 'unmet':
        plan['unmet_conditions'] = ['DO_NOT_ECHO']
    elif name == 'split_schema':
        refs[0] = 'DO_NOT_ECHO'
    elif name.startswith('split_'):
        key = name.removeprefix('split_')
        refs[1][key] = summary['sha256'] if key == 'result_sha256' else 'DO_NOT_ECHO'
    elif name == 'wrong_schema':
        checks[0]['evidence'] = refs[0] = summary['path'] + '#reading_schema'
    elif name == 'wrong_evidence':
        target = aggregate['evidence_ref'].replace('behaviours-', 'summary-')
        assert target in entries
        aggregate['evidence_ref'] = refs[1]['evidence_ref'] = target
    elif name == 'wrong_result':
        for ref in (aggregate, refs[1]):
            ref.update(result_ref=summary['path'], result_sha256=summary['sha256'])
    elif name in ('wrong_digest', 'wrong_inventory', 'all_digests'):
        if name != 'wrong_inventory':
            aggregate['result_sha256'] = refs[1]['result_sha256'] = summary['sha256']
        if name != 'wrong_digest':
            registered['sha256'] = summary['sha256']
    else:
        raise AssertionError(name)


def controls(normal):
    """Write independent copies once. Bind each copy to its own name before injecting faults."""
    from datainsight import analysis as a, feasibility as f
    errors = {
        'text': 'hash_mismatch', 'evidence': 'hash_mismatch', 'invalid': 'invalid_terminal',
        'no_result': 'unreadable', 'exit': 'invalid_terminal', 'human': 'invalid_terminal',
        'run': 'invalid_terminal', 'list': 'invalid_terminal', 'command': 'invalid_terminal',
        'op': 'operation_mismatch', 'old': 'unsupported_format', 'table': 'report_mismatch',
        'swap': 'claim_mismatch', 'value': 'result_mismatch', 'method': 'identity_mismatch',
        'metric': 'identity_mismatch', 'registry': 'identity_mismatch', 'query': 'metric_mismatch',
        'layers': 'validation_mismatch', 'no_profile': 'profile_mismatch', 'profile': 'profile_mismatch',
        'decision': 'strategy_mismatch', 'outside': 'execution_mismatch', 'version': 'profile_mismatch',
        'plan': 'identity_mismatch', 'ref': 'profile_mismatch', 'same': 'report_mismatch'}
    ledger = {}
    errors.update({name: expected[0] for name, expected in PLAN_CASES.items()})
    for name in (*errors, 'only_tmp'):
        (normal.parent / ('control-' + name)).mkdir()
    for name in errors:
        folder = normal.parent / ('control-' + name)
        t = diag.read(normal / FINAL)
        t['run_id'] = folder.name
        docs = {key: diag.read(normal / key) for key in FILES if key != 'report.md'}
        e, b = docs[CALC], docs['bindings.json']
        e['output_dir'] = str(folder)
        report = (normal / 'report.md').read_bytes()
        if name != 'same':
            report = report.replace(sha(f.relative(normal).encode())[:24].encode(),
                                    sha(f.relative(folder).encode())[:24].encode())
        if name == 'table':
            assert b'| buy | 2 |' in report
            report = report.replace(b'| buy | 2 |', b'| buy | 9 |')
        elif name == 'swap':
            pv, buy = e['claims'][0], e['claims'][3]
            pv['value_ref'], buy['value_ref'] = buy['value_ref'], pv['value_ref']
        elif name == 'value':
            docs['result.json']['buckets'].update(pv=1, buy=3)
        elif name == 'method':
            b['plan']['method_id'] = 'wrong'
        elif name == 'metric':
            b['plan']['metric_definition_version'] = 'v2'
        elif name == 'registry':
            b['registry_identity']['hash'] = '0' * 64
        elif name == 'plan':
            b['plan']['plan_version'] = 'v2'
        elif name == 'decision':
            e['strategy_receipt']['decision'] = 'reject'
        elif name == 'query':
            e['sql']['behaviours'] = 'DO_NOT_ECHO'
            e['sql_hashes']['behaviours'] = sha(b'DO_NOT_ECHO')
        elif name == 'layers':
            docs['validation.json']['metric']['state'] = 'fail'
        elif name == 'no_profile':
            del e['reconciliation']
        elif name == 'profile':
            e['reconciliation']['profile_buckets'].update(pv=1, buy=3)
        elif name == 'ref':
            e['reconciliation']['profile_ref'] = '../DO_NOT_ECHO/profile.json'
        elif name == 'version':
            e['after']['bytes_read'] += 1
        elif name == 'outside':
            e['output_dir'] = '../DO_NOT_ECHO'
        elif name == 'old':
            for key in ('report_format', 'strategy_receipt', 'plan_hash'):
                del e[key]
            report = b'# W3 local draft\n'
        elif name == 'op':
            docs['operation.json']['command'] = 'strategy'
        elif name == 'exit':
            t['exit_status'] = False
        elif name == 'human':
            t['human_review_state'] = 'approved'
        elif name == 'run':
            t['run_id'] = 'normal'
        elif name == 'command':
            t['command'] = 'other'
        if name in PLAN_CASES:
            change_plan(name, b)
        if name in ('method', 'metric', 'registry', 'plan') or name in PLAN_CASES:
            e['plan_hash'] = sha(f.encoded(b['plan']))
            e['strategy_receipt']['bindings_hash'] = e['bindings_hash'] = sha(f.encoded(b))
            e['strategy_hash'] = sha(f.encoded(e['strategy_receipt']))
        raw = {key: f.encoded(doc) for key, doc in docs.items()}
        raw['report.md'] = report
        t['required_hashes'] = {key: sha(data) for key, data in raw.items()}
        if name == 'list':
            t['required_hashes']['DO_NOT_ECHO'] = '0' * 64
        if name == 'text':
            raw['report.md'] += b'changed'
        if name == 'evidence':
            raw[CALC] += b' '
        if name == 'no_result':
            del raw['result.json']
        for key, data in raw.items():
            put(folder / key, data)
        put(folder / FINAL, b'{' if name == 'invalid' else f.encoded(t))
        if name in ('old', 'swap', 'table', 'value', 'same') or name in PLAN_CASES:
            assert a.terminal(folder, 'execute') == t
        if name in PLAN_CASES:
            saved = diag.read(folder / CALC)
            binding = diag.read(folder / 'bindings.json')
            receipt = saved['strategy_receipt']
            hashes = t['required_hashes']
            assert hashes == {key: sha((folder / key).read_bytes()) for key in FILES}
            assert saved['plan_hash'] == sha(f.encoded(binding['plan']))
            assert receipt['bindings_hash'] == saved['bindings_hash'] == hashes['bindings.json']
            assert saved['strategy_hash'] == sha(f.encoded(receipt))
            assert saved['result'] == diag.read(normal / 'result.json')
            assert diag.read(folder / 'validation.json') == diag.read(normal / 'validation.json')
            ledger[name] = dict(run=t['run_id'], outer_verified=True, required_hashes=hashes,
                                plan_hash=saved['plan_hash'], strategy_hash=saved['strategy_hash'],
                                receipt_bindings_hash=receipt['bindings_hash'])
    put(ROOT / 'outer-checks.json', ledger)
    put(normal.parent / 'control-only_tmp/final-status-success.tmp', (normal / FINAL).read_bytes())
    errors['only_tmp'] = 'unreadable'
    return errors


def reviews(errors):
    from datainsight import analysis as a, feasibility as f
    import duckdb
    captures = {}
    active = False
    opened = []
    forbidden = []

    def audit(event, args):
        if not active:
            return
        if event == 'open':
            opened.append((Path(args[0]), args[1]))
        elif event.startswith(('socket.', 'subprocess.', 'os.mkdir', 'os.remove', 'os.rename', 'os.rmdir')):
            forbidden.append(event)
            raise PermissionError(event)

    sys.addaudithook(audit)

    def check(name, folder, reason=None, status='unverified', bucket='buy', extra=()):
        nonlocal active
        argv = ['datainsight.analysis', 'verify-report', '--run-dir', str(folder), '--bucket', bucket, *extra]
        out, err = io.StringIO(), io.StringIO()
        opened.clear()
        initial = a.QUERY_COUNT
        with patch.object(sys, 'argv', argv), redirect_stdout(out), redirect_stderr(err), \
                patch.object(duckdb, 'connect', side_effect=AssertionError), \
                patch.object(a, 'calculate', side_effect=AssertionError):
            active = True
            try:
                code = a.main()
            except SystemExit as exc:
                code = exc.code
            finally:
                active = False
        assert not forbidden and initial == a.QUERY_COUNT
        assert all(p.parent == folder and p.name in (*FILES, FINAL) and mode in ('r', 'rb')
                   for p, mode in opened), opened
        raw = out.getvalue() + err.getvalue()
        record = dict(argv=argv, exit_status=code, stdout=out.getvalue(), stderr=err.getvalue(),
                      reads=[p.name for p, mode in opened], query_delta=a.QUERY_COUNT - initial)
        captures[name] = record
        assert len(raw.splitlines()) == 1 and not any(s in raw for s in (
            'DO_NOT_ECHO', str(ROOT), 'UserBehavior.csv', '1,11,3,', 'SELECT ', 'a1.csv'))
        value = json.loads(raw)
        assert code == (2 if reason == 'invalid_arguments' else int(bool(reason))), (name, record)
        assert bool(err.getvalue()) == bool(reason) and bool(out.getvalue()) != bool(reason)
        if reason:
            assert value['reason_code'] == reason and value['status'] == status, (name, value)
            assert not value.get('reviewable') and all(value[k] for k in ('object', 'impact', 'next_step'))
        else:
            assert value['status'] == 'success' and value['reviewable'] is True
            assert sorted(record['reads']) == sorted((*FILES, FINAL))
        diag.passed('review_' + name)
        return value

    before = identity()
    try:
        for variant, counts in [('synthetic', public.EXPECTED), ('contrast', public.DISTINCT)]:
            public.synthetic_context(variant)
            folder = a.OUTPUT / ('normal' if variant == 'synthetic' else 'contrast')
            report = (folder / 'report.md').read_text('utf8')
            assert all(s in report for s in ('仅凭正文', 'final-status.json', 'verify-report', '分母不适用',
                       '订单标识', '重复', '人工解释待审', '外发', '不去除首尾空格', '/sql/summary'))
            assert not any(s in report for s in ('1,11,3,', str(ROOT), 'UserBehavior.csv', 'a1.csv'))
            for index, (key, count) in enumerate(counts.items()):
                value = check(variant + '-' + key, folder, bucket=key)
                assert value['run_tag'] == sha(f.relative(folder).encode())[:24] and value['run_tag'] in report
                assert value['count'] == count and value['bucket'] == key and value['row_count'] == sum(counts.values())
                assert value['value_ref'] == 'result.json#/buckets/' + key
                assert value['claim_ref'] == CALC + '#/claims/' + str(index)
                assert value['query_ref'] == CALC + '#/sql/behaviours'
                assert value['dataset_version'] == sha(a.SOURCE.read_bytes())
                assert value['method_id'] == 'M-BEHAVIOUR-RECORDS' and value['human_review_state'] == 'pending'
                assert value['registry_version'] == value['plan_version'] == value['metric_definition_version'] == 'v1'
        public.synthetic_context()
        root = a.OUTPUT
        deadline = root / 'deadline'
        assert (deadline / 'report.md').read_bytes() != (root / 'normal/report.md').read_bytes()
        assert diag.read(deadline / 'final-status-success.tmp')['status'] == 'success'
        assert all(s['state'] == 'pass' for s in diag.read(deadline / 'validation.json').values())
        failure = check('timeout', deadline, 'run_failed', 'failed')
        assert failure['failure_reason'] == 'execution_deadline' and captures['timeout']['reads'] == [FINAL]
        assert failure['run_tag'] in (deadline / 'report.md').read_text('utf8')
        check('missing', root / 'write', 'unreadable')
        original = a.read

        def denied(path):
            if path.name == 'validation.json':
                raise PermissionError('DO_NOT_ECHO')
            return original(path)

        with patch.object(a, 'read', denied):
            assert check('denied', root / 'normal', 'unreadable')['object'] == 'validation.json'
        for name, folder in [('strategy', root / 'strategy'), ('nested', root / 'normal/sub'),
                             ('outside_root', ROOT), ('absent', root / 'absent')]:
            check(name, folder, 'wrong_target', 'invalid_target')
        normal = root / 'normal'
        first = check('before_args', normal)
        for label, options in [('bad_bucket', dict(bucket='DO_NOT_ECHO')),
                               ('unknown', dict(extra=['--DO_NOT_ECHO']))]:
            issue = check(label, normal, 'invalid_arguments', 'not_checked', **options)
            assert issue['step'] == '解析参数' and issue['package_checked'] is False
            assert '尚未检查执行包' in issue['actual'] and '无法据此判定原报告有效性' in issue['impact']
            assert 'reviewable' not in issue and not captures[label]['reads']
            assert '不可用' not in str(issue) and '--bucket' in issue['next_step']
        assert check('after_args', normal) == first
        for name, reason in errors.items():
            v = check(name, root / ('control-' + name), reason)
            if name in ('text', 'evidence'):
                assert v['object'] == ('report.md' if name == 'text' else CALC)
            if name in ('swap', 'table', 'value'):
                assert len(captures[name]['reads']) == 7
            if name in PLAN_CASES:
                assert sorted(captures[name]['reads']) == sorted((*FILES, FINAL))
                assert v['reviewable'] is False and PLAN_CASES[name][1] in v['object']
        assert not forbidden
    finally:
        after = identity()
        put(ROOT / 'review-before.json', before)
        put(ROOT / 'review-after.json', after)
        for key, record in captures.items():
            put(ROOT / 'review' / (key + '.json'), record)
        assert before == after
    diag.passed('unchanged_review_tree')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch', choices=['report-fix-v1-' + s for s in 'abc'], required=True)
    parser.add_argument('--isolated', action='store_true')
    args = parser.parse_args()
    if not __debug__ or Path.cwd() != ROOT or os.name != 'nt' or not sys.dont_write_bytecode:
        raise RuntimeError('windows_project_root_and_assertions_required')
    if not args.isolated:
        return public.assemble(args.batch, 'test_report')
    if ROOT.parts[-3:] != ('outputs', '_scratch', args.batch):
        raise RuntimeError('isolated_tree_required')
    strategy = public.regression()
    contrast()
    diag.cases(strategy)
    from datainsight import analysis as a
    reviews(controls(a.OUTPUT / 'normal'))
    diag.audit()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
