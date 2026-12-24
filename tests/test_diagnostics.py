"""One offline diagnostics batch against the current, explicitly enumerated project files."""
import argparse
from contextlib import redirect_stdout, redirect_stderr
import io
import json
import multiprocessing as mp
import os
from pathlib import Path
import posixpath
import re
import sys
from unittest.mock import patch
import test_public_evidence as public

ROOT = public.ROOT
put = public.put
sha = public.sha


def read(path):
    return json.loads(path.read_bytes())


def passed(name):
    print(json.dumps(dict(case=name)), flush=True)


def cli(name, module, args, status, reason=None, state='failed'):
    stdout, stderr = io.StringIO(), io.StringIO()
    argv = [module.__name__, *map(str, args)]
    with patch.object(sys, 'argv', argv), redirect_stdout(stdout), redirect_stderr(stderr):
        try:
            code = module.main()
        except SystemExit as error:
            code = error.code
    raw = stdout.getvalue() + stderr.getvalue()
    put(ROOT / 'cli' / (name + '.json'), dict(argv=argv, exit_status=code,
        stdout=stdout.getvalue(), stderr=stderr.getvalue()))
    assert code == status and len(raw.splitlines()) == 1, (name, code)
    assert bool(stderr.getvalue()) == (module.__name__ == 'datainsight.analysis' and status != 0)
    value = json.loads(raw)
    if status:
        assert value['reason_code'] == reason and value['status'] == state, name
        assert all(value[k] for k in ('step', 'object', 'expected', 'actual', 'impact', 'next_step', 'directory')), name
        assert all(s not in raw for s in ('DO_NOT_ECHO', '1,11,3,', ROOT.name, 'UserBehavior.csv'))
    else:
        assert value['status'] == 'success'
    return value


def execution(name, strategy, reason=None, *, variant='synthetic', broken=False, terminal=True):
    from datainsight import analysis as a
    spawn = mp.get_context('spawn')
    original = spawn.Process

    def create(**kwargs):
        assert kwargs['target'] is a._worker
        return original(target=public.spawned, args=(broken, *kwargs['args']), kwargs=dict(variant=variant))

    folder = a.OUTPUT / name
    with patch.object(spawn, 'Process', side_effect=create):
        info = cli(name, a, ['execute', '--strategy', strategy, '--output-dir', folder],
                   int(reason is not None), reason)
    final = folder / 'final-status.json'
    if not reason:
        if variant == 'contrast':
            public.check_execution(folder, public.CONTRAST, public.DISTINCT)
        else:
            public.check_execution(folder)
    elif terminal:
        record = read(final)
        assert record['status'] == 'failed' and record['exit_status'] == 1
        assert info['record'] == final.name and info['failure_terminal_persisted']
        assert all(record[k] == info[k] for k in ('reason_code', 'step', 'object', 'expected', 'actual'))
        assert 'DO_NOT_ECHO' not in str(record)
        if name != 'deadline':
            assert not (folder / 'report.md').exists()
    else:
        assert not final.exists() and not info['failure_terminal_persisted']
        assert ('未创建' in info['directory']) == (not folder.exists())
    return info


def inconsistent_profile(variant):
    """Build a new internally bound negative control before generating its decisions."""
    from datainsight import feasibility as f
    public.synthetic_context(variant)
    source = ROOT / 'outputs/synthetic/profile-package'
    items = {p.name: p.read_bytes() for p in source.glob('*.json')}
    key = 'summary' if variant == 'total' else 'behaviours'
    evidence = json.loads(items[key + '-evidence.json'])
    if variant == 'scope':
        evidence['template_sha256'] = sha(b'different template')
    else:
        doc = json.loads(items['profile.json'])
        rows = doc['metrics'][key]['values']
        if variant == 'total':
            rows[0]['row_count'] += 1
        else:
            rows[0]['pv'] += 1
            rows[0]['buy'] -= 1
            assert sum(rows[0].values()) == 10
        items['profile.json'] = f.encoded(doc)
        items[key + '-result.json'] = f.encoded(rows)
        evidence['result_sha256'] = sha(items[key + '-result.json'])
    items[key + '-evidence.json'] = f.encoded(evidence)
    for name, data in items.items():
        put(f.LEGACY.parent / name, data)
    put(f.LEGACY.parent.parent / 'production-commands.json', {'synthetic': True})
    return public.bind_history()


def swap_source(source, tag):
    assert source.read_bytes() == public.A1
    source.rename(ROOT / (tag + '-original.bin'))
    put(source, public.A1.replace(b'share', b'buy'))


def restore_source(source, tag):
    source.rename(ROOT / (tag + '-changed.bin'))
    (ROOT / (tag + '-original.bin')).rename(source)


def check_change(info):
    assert info['expected'] == sha(public.A1)
    assert info['actual'] == sha(public.A1.replace(b'share', b'buy'))


def worker_change(strategy):
    from datainsight import analysis as a
    original = a.supervised

    def switch(context, receipt, end):
        # The real parent has already accepted the first fingerprint.
        swap_source(a.SOURCE, 'worker')
        return original(context, receipt, end)

    with patch.object(a, 'supervised', switch):
        info = execution('worker_version', strategy, 'worker_source_version_changed')
    restore_source(a.SOURCE, 'worker')
    check_change(info)
    assert '子进程' in info['step'] and '尚未开始' in info['impact']
    assert a.WORKER_OBSERVATION['started'] and a.WORKER_OBSERVATION['reaped']
    assert a.WORKER_OBSERVATION['exitcode'] == 0 and a.QUERY_COUNT == 0
    assert not (a.OUTPUT / 'worker_version/result.json').exists()
    put(ROOT / 'worker-observation.json', dict(a.WORKER_OBSERVATION, query_count=a.QUERY_COUNT))
    passed('worker_version')


def file_cases(source):
    from datainsight import __main__ as entry, profile as profile

    def inspect(name, path, reason, state):
        folder = entry.POLICY.output_root / name
        folder.mkdir(parents=True)
        config = dict(path=str(path), source_id='textbook_userbehavior',
                      read_contract_ref='configs/w1b-read-contract-v1.json')
        with patch.object(entry, 'PRODUCTION', path), patch.object(entry, 'read_config', return_value=config):
            info = cli(name, entry, ['inspect', '--source', config['source_id'], '--output-dir', folder],
                       2, reason, state)
        assert '预建' in info['directory'] and info['failure_evidence_persisted']
        assert not (folder / 'final-status.json').exists()
        if state != 'failed':
            assert info['record'] == 'inspection.json'
            record = read(folder / 'inspection.json')['inspection']
            assert (record['status'], record['reason_code']) == (state, reason)
        return info

    empty = source.parent / 'bad.csv'
    inspect('absent_file', empty, 'file_missing', 'missing')
    passed('absent_file')
    put(empty, b'')
    inspect('zero_bytes', empty, 'empty_file', 'unreadable')
    empty.rename(ROOT / 'empty.bin')
    passed('zero_bytes')

    def change_on_second(module, tag):
        original = module.fingerprint_file
        observations = []

        def observe(checked):
            if observations:
                swap_source(source, tag)
            result = original(checked)
            observations.append(result.sha256)
            return result
        return patch.object(module, 'fingerprint_file', observe)

    with change_on_second(entry, 'inspect_change'):
        info = inspect('inspect_change', source, 'source_version_changed', 'failed')
    check_change(info)
    assert '绑定' not in str(info) and info['record'] == 'fingerprints.json'
    fp = read(entry.POLICY.output_root / 'inspect_change/fingerprints.json')
    assert fp['before']['sha256'] == info['expected'] and fp['after']['sha256'] == info['actual']
    restore_source(source, 'inspect_change')
    passed('inspect_change')

    base = profile.OUTPUT_POLICY.output_root
    package = base / 'profile-package'
    evidence = package / 'summary-evidence.json'

    def run(name, reason, *, replay=False, created=False, ref=evidence):
        directory = base / name
        args = ['replay', '--evidence', ref] if replay else ['profile', '--source', 'textbook_userbehavior']
        with patch.object(entry, 'PRODUCTION', source):
            info = cli(name, entry, [*args, '--output-dir', directory], 2, reason)
        assert info['failure_evidence_persisted'] == created == directory.exists()
        if created:
            assert info['record'] == 'final-status.json'
            terminal = read(directory / info['record'])
            assert terminal['status'] == 'failed' and terminal['exit_status'] == 2
            assert all(info[k] == terminal[k] for k in ('step', 'reason_code', 'expected', 'actual'))
        else:
            assert info['record'] is None and '未创建' in info['directory']
        return info

    # Bind the test path to the existing fixed-version gate; never alter its registered digest.
    with patch.object(profile, 'PRODUCTION', source):
        info = run('profile_before', 'source_version_changed')
        assert info['expected'] == profile.BASELINE and info['actual'] == sha(public.A1)
    passed('profile_before')

    with change_on_second(profile, 'profile_change'):
        info = run('profile_change', 'source_changed_during_profile', created=True)
    check_change(info)
    fp = read(base / 'profile_change/fingerprints.json')
    assert fp['before']['sha256'] == info['expected'] and fp['after']['sha256'] == info['actual']
    assert (base / 'profile_change/summary-result.json').exists()
    passed('profile_change')
    # The file still contains A2. Replay must compare the registered A1 to A2 before mkdir.
    check_change(run('replay_before', 'replay_source_changed', replay=True))
    restore_source(source, 'profile_change')
    passed('replay_before')

    with change_on_second(profile, 'replay_during'):
        check_change(run('replay_during', 'source_changed_during_replay', replay=True, created=True))
    restore_source(source, 'replay_during')
    passed('replay_during')

    # Preserve original evidence; use an independent directory of the same leaf name.
    damaged = base / 'negative' / package.name
    put(damaged / evidence.name, evidence.read_bytes())
    put(damaged / 'summary-result.json', b'[]')
    info = run('result_digest', 'result_digest_mismatch', replay=True, ref=damaged / evidence.name)
    assert info['expected'] == sha((package / 'summary-result.json').read_bytes())
    assert info['actual'] == sha(b'[]')
    passed('result_digest')

    # Change only the newly computed rows, leaving source and registered evidence untouched.
    compute = profile.execute_profile_template
    def drift(*args):
        value = compute(*args)
        value.result.rows[0]['row_count'] += 1
        return value
    with patch.object(profile, 'execute_profile_template', drift):
        run('result_only', 'replay_mismatch', replay=True, created=True)
    assert read(base / 'result_only/fingerprints.json')['consistent']
    passed('result_only')

    run('unreadable_evidence', 'evidence_read_failed', replay=True, ref=base / 'absent.json')
    passed('unreadable_evidence')
    fingerprint = profile.fingerprint_file
    observations = []
    def interrupted(checked):
        if observations:
            raise OSError('DO_NOT_ECHO')
        observations.append(fingerprint(checked))
        return observations[0]
    with patch.object(profile, 'fingerprint_file', interrupted):
        run('read_after', 'read_failed', created=True)
    passed('read_after')
    with patch.object(profile, 'load_read_contract', side_effect=RuntimeError('DO_NOT_ECHO')):
        run('unknown_error', 'controlled_profile_operation_failed')
    passed('unknown_error')


def cases(strategy):
    from datainsight import analysis as a, feasibility as f, planning as p, __main__ as profile_cli
    cli('invalid', a, ['execute', '--DO_NOT_ECHO'], 2, 'invalid_arguments')
    passed('invalid_arguments')
    execution('normal', strategy)
    passed('cli_success')
    execution('no_strategy', a.OUTPUT / 'absent/strategy.json', 'evidence_missing_or_size', terminal=False)
    passed('no_strategy')
    local = f.ARCHIVE / p.ACCEPTANCE.name
    saved = ROOT / 'stored.md'
    local.rename(saved)
    execution('missing', strategy, 'acceptance_missing', terminal=False)
    saved.rename(local)
    passed('missing_before_creation')
    put(p.ACCEPTANCE, b'DO_NOT_ECHO')
    execution('conflict', strategy, 'acceptance_conflict', terminal=False)
    p.ACCEPTANCE.rename(ROOT / 'conflicting.md')
    passed('conflict_before_creation')

    source = a.SOURCE
    held = ROOT / 'held-source.bin'
    source.rename(held)
    changed = public.A1.replace(b'share', b'buy')
    put(source, changed)
    info = execution('version', strategy, 'source_version_changed')
    assert info['expected'] == sha(public.A1) and info['actual'] == sha(changed)
    source.rename(ROOT / 'changed-source.bin')
    held.rename(source)
    passed('actual_source_change')
    worker_change(strategy)

    execution('worker', strategy, 'worker_computation_failed', broken=True)
    assert a.WORKER_OBSERVATION['reaped']
    passed('cli_worker_failure')
    save = a.save
    def partial(path, value):
        if path.name == 'result.json':
            raise OSError('DO_NOT_ECHO')
        return save(path, value)
    with patch.object(a, 'save', partial):
        info = execution('partial', strategy, 'write_failed')
        assert info['failure_evidence_persisted']
    passed('write_failure_with_terminal')

    def blocked(path, value):
        if path.name in ('result.json', 'operation.json', 'final-status-failed.tmp'):
            raise OSError('DO_NOT_ECHO')
        return save(path, value)
    with patch.object(a, 'save', blocked):
        info = execution('write', strategy, 'write_failed', terminal=False)
        assert not info['failure_operation_persisted'] and not info['failure_evidence_persisted']
    passed('unwritable_failure_evidence')

    directory = a.OUTPUT / 'deadline'
    remaining = a.remaining
    def deadline(end):
        if (directory / 'final-status-success.tmp').exists():
            return remaining(0)
        return remaining(end)
    with patch.object(a, 'remaining', deadline):
        info = execution('deadline', strategy, 'execution_deadline')
    assert info['step'] == '发布正式终态' and (directory / 'report.md').exists()
    assert read(directory / 'operation.json')['phase'] == 'pending_finalization'
    assert (directory / 'final-status-success.tmp').exists()
    passed('timeout_after_staging')

    # Fault at the post-query fingerprint boundary, using a different synthetic version.
    fingerprint = a.fingerprint
    calls = []
    def different(path, end):
        fp = fingerprint(path, end)
        calls.append(fp)
        return fp if len(calls) == 1 else dict(fp, sha256=sha(changed), bytes_read=len(changed))
    with patch.object(a, 'fingerprint', different):
        info = execution('post_version', strategy, 'profile_version_mismatch')
        assert info['actual'][0] == sha(changed) and info['step'] == '核对画像与执行结果'
    passed('post_query_version')
    for variant in ('total', 'bucket', 'scope'):
        negative = inconsistent_profile(variant)
        info = execution(variant, negative, 'profile_' + variant + '_mismatch', variant=variant)
        assert info['step'] == '核对画像与执行结果'
        if variant == 'total':
            assert (info['expected'], info['actual']) == (11, 10)
        if variant == 'bucket':
            assert (info['expected'], info['actual']) == (3, 2)
        passed('reconciliation_' + variant)

    public.synthetic_context()
    question = a.QUESTION
    with patch.object(f, 'environment', return_value={'isolated': True}):
        doc = read(f.LEGACY)
        doc['reading_schema'].pop(3)
        missing = ROOT / 'outputs/incomplete/profile-package/profile.json'
        put(missing, doc)
        with patch.object(f, 'LEGACY', missing):
            info = cli('schema', f, ['diagnose', '--question', question, '--output-dir',
                       f.OUTPUT / 'schema'], 2, 'reading_schema')
            assert 'behaviour' in info['actual'] and not (f.OUTPUT / 'schema').exists()
        passed('declared_schema')
        spec = dict(read(question), intent='strict_funnel', requested_unit='ordered_user_conversion')
        question.rename(ROOT / 'original-question.json')
        put(question, spec)
        folder = f.OUTPUT / 'funnel'
        info = cli('funnel', f, ['diagnose', '--question', question, '--output-dir', folder], 0)
        assert info['capability'] == 'unsupported' and not info['eligible_method_ids']
        assert '顺序' in info['actual'] and '关联' in info['actual']
        assert read(folder / 'final-status.json')['status'] == 'success'
        passed('funnel_diagnosed')
        cli('accept', f, ['decide', '--decision', 'accept', '--actor', 'synthetic',
            '--confirmed-at', f.now(), '--diagnosis', folder / 'diagnosis.json',
            '--output-dir', f.OUTPUT / 'bypass'], 2, 'accept_prerequisites_unmet')
        assert not (f.OUTPUT / 'bypass').exists()
        question.rename(ROOT / 'funnel-question.json')
        (ROOT / 'original-question.json').rename(question)
        passed('funnel_cannot_accept')

    # This CLI installs a process-wide no-child guard. Run it after all workers.
    file_cases(source)
    bad = source.parent / 'bad.csv'
    put(bad, b'DO_NOT_ECHO,2,3,4\n')
    directory = ROOT / 'outputs/W1-B/bad'
    with patch.object(profile_cli, 'PRODUCTION', bad):
        info = cli('csv', profile_cli, ['profile', '--source', 'textbook_userbehavior',
                   '--output-dir', directory], 2, 'strict_csv_parse_failed')
        assert 'behaviour' not in str(info) and info['failure_evidence_persisted']
        assert read(directory / 'final-status.json')['status'] == 'failed'
    passed('strict_csv')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch', required=True, choices=['diagnostics-v1-' + suffix for suffix in 'abc'])
    parser.add_argument('--isolated', action='store_true')
    args = parser.parse_args()
    if not __debug__ or Path.cwd() != ROOT or os.name != 'nt':
        raise RuntimeError('windows_project_root_and_assertions_required')
    if not args.isolated:
        return public.assemble(args.batch, 'test_diagnostics')
    if ROOT.parts[-3:] != ('outputs', '_scratch', args.batch):
        raise RuntimeError('isolated_tree_required')
    strategy = public.regression()
    cases(strategy)
    audit()
    return 0


def audit():
    inventory = read(ROOT / 'inventory.json')
    for name, digest in inventory.items():
        assert sha((ROOT / name).read_bytes()) == digest
    links = []
    for page in public.PAGES:
        for dest in re.findall(r'\]\(([^)]+)\)', (ROOT / page).read_text('utf8')):
            target = posixpath.normpath(posixpath.join(posixpath.dirname(page), dest))
            assert target in public.PAGES
            links.append((page, target))
    assert {target for page, target in links if page == 'README.md'} == set(public.PAGES[1:])
    loaded = {name: module.__file__ for name, module in sys.modules.items()
              if name.startswith(('datainsight', 'test_public_evidence', 'test_w'))}
    loaded['test_diagnostics'] = __file__
    loaded['__main__'] = sys.modules['__main__'].__file__
    assert all(Path(path).is_relative_to(ROOT) for path in loaded.values())
    put(ROOT / 'audit.json', dict(links=links, loaded=loaded, hashes=inventory))
    passed('loaded_files_and_links')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
