"""Offline public-tree regression. No product CLI or prior run is invoked."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PAGES = ('README.md', 'docs/counts.md', 'docs/failure.md', 'docs/guide.md')
MODULES = ('__init__', '__main__', 'analysis', 'call_budget', 'deepseek_call', 'diagnostics',
           'explanation', 'feasibility', 'feasibility_rules', 'inspection', 'planning',
           'planning_methods', 'profile', 'profile_templates', 'report_review', 'coverage_method',
           'coverage_execution', 'coverage_review', 'coverage_registration')
CASES = ('test_w2a', 'test_w2b1', 'test_w2b2', 'test_w3', 'run_b09_finalization_evidence',
         'test_public_evidence', 'test_diagnostics', 'test_report')
A1 = b"""1,11,3,pv,100
1,11,3,buy,101
1,11,3,buy,101
2,12,3,fav,102
2,12,3,cart,103
3,13,4,,104
3,13,4,BUY,105
4,14,4,"buy ",106
4,14,4,share,107
,15,4,pv,108
"""
EXPECTED = dict(pv=2, fav=1, cart=1, buy=2, missing=1, other=3)
CONTRAST = b''.join(f'{i},12,3,{code},100\n'.encode()
                    for i, code in enumerate(['pv'] + ['fav'] * 2 + ['buy'] * 3 + [''] * 4 + ['x'] * 5))
DISTINCT = dict(pv=1, fav=2, cart=0, buy=3, missing=4, other=5)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(data if isinstance(data, bytes) else json.dumps(data, indent=2).encode())


BATCH = 'coverage-demo'
HOST = Path(sys.prefix).parent
PUBLIC_BATCHES = tuple('public-evidence-v1-' + suffix for suffix in 'abc')
SUITES = {
    BATCH: 'test_coverage_preflight',
    **dict.fromkeys(PUBLIC_BATCHES, 'test_public_evidence'),
    **{'diagnostics-v1-' + s: 'test_diagnostics' for s in 'abc'},
    **{'report-fix-v1-' + s: 'test_report' for s in 'abc'},
}


def environment():
    import duckdb
    import tempfile
    if not __debug__ or os.name!='nt' or Path.cwd()!=ROOT or not sys.dont_write_bytecode:
        raise RuntimeError('Windows project root and assertions required')
    assert sys.version_info[:3]==(3,12,9) and duckdb.__version__=='1.4.1'
    assert Path(sys.executable)==HOST/'.venv/Scripts/python.exe'
    assert Path(duckdb.__file__).is_relative_to(HOST/'.venv')
    assert os.environ['PYTHONDONTWRITEBYTECODE']=='1'
    assert os.environ['PYTHONPATH']==os.pathsep.join(str(ROOT/n) for n in ('src','tests'))
    temp = HOST/'.cache/tmp'
    assert all(Path(os.environ[k])==temp for k in ('TEMP','TMP','TMPDIR'))
    assert Path(tempfile.gettempdir())==temp
    modules = {k:v.__file__ for k,v in sys.modules.items()
               if k.startswith(('datainsight','test_coverage_', 'test_public_evidence'))
               or k in ('__main__','test_diagnostics','test_report')}
    assert all(Path(path).is_relative_to(ROOT/'src') or Path(path).is_relative_to(ROOT/'tests')
               for path in modules.values())
    return dict(root=str(ROOT),executable=sys.executable,python=sys.version,duckdb=duckdb.__version__,
                dependency=duckdb.__file__,modules=modules,temp=str(temp),pythonpath=os.environ['PYTHONPATH'])


def assemble(batch, module=None):
    # A batch selects one fixed suite. The two existing callers also name it.
    expected = SUITES.get(batch)
    if expected is None or (module is not None and module != expected):
        raise ValueError('invalid_suite_or_batch')
    if module is None and batch != BATCH and batch not in PUBLIC_BATCHES:
        raise ValueError('suite_required')
    module = expected
    runtime = environment()
    from datainsight.feasibility import path_check
    out = ROOT / 'outputs' / batch
    tree = ROOT / 'outputs/_scratch' / batch
    for dest in (out, tree):
        if path_check(dest, ROOT).exists():
            raise FileExistsError(dest)
    out.mkdir(parents=True)
    tree.mkdir(parents=True)
    names = [*PAGES, 'configs/w1b-read-contract-v1.json', 'configs/w2a-question-v1.json']
    if batch == BATCH:
        names.append('configs/pv-buy-coverage-question-v1.json')
        names.extend('tests/test_coverage_' + name + '.py' for name in
                     ('planning','execution','registration','admission','readiness','preflight'))
    names.extend('src/datainsight/' + n + '.py' for n in MODULES)
    names.extend('tests/' + n + '.py' for n in CASES)
    hashes = {}
    for name in names:
        data = path_check(ROOT / name, ROOT).read_bytes()
        put(tree / name, data)
        assert (tree / name).read_bytes() == data
        hashes[name] = sha(data)
    put(out / 'inventory.json', hashes)
    put(tree / 'inventory.json', hashes)
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(str(tree / d) for d in ('src', 'tests')))
    command = [sys.executable, '-B', '-m', module, '--batch', batch, '--isolated']
    put(out / 'assembly.json', dict(environment=runtime, command=command))
    with (out / 'run.log').open('xb') as log:
        code = subprocess.call(command, cwd=tree, env=env, stdout=log, stderr=subprocess.STDOUT)
    put(out / 'exit.json', dict(exit_status=code, tree=str(tree)))
    return code


def guard(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'socket.sendto'):
        raise PermissionError('offline_only')
    if event == 'open' and isinstance(args[0], str):
        path = Path(args[0]).absolute()
        if path.suffix.lower() == '.csv' and path not in {
                ROOT / 'tests/fixtures/w3' / ROOT.name / n for n in ('a1.csv', 'bad.csv', 'contrast.csv')}:
            raise PermissionError('unexpected_csv')
        project = HOST
        if (path.is_relative_to(project) or path.is_relative_to(ROOT.parents[2])) and not any(path.is_relative_to(p) for p in
                (ROOT, project / '.venv', project / '.cache/tmp')):
            raise PermissionError('outside_simulation')


def synthetic_context(variant='synthetic'):
    assert variant in ('synthetic', 'total', 'bucket', 'scope', 'contrast')
    from datainsight import analysis as a, planning as p, feasibility as f, explanation as e
    assert ROOT == f.ROOT == p.ROOT == a.ROOT and ROOT.parent.name == '_scratch'
    root = ROOT / 'outputs' / variant
    alternate = variant == 'contrast'
    f.ARCHIVE = root / 'acceptance' if alternate else ROOT / 'outputs/_local/acceptance'
    f.LEGACY = root / ('contrast-package' if alternate else 'profile-package') / 'profile.json'
    f.BASELINE = sha(CONTRAST if alternate else A1)
    f.OUTPUT = p.OUTPUT = root / 'upstream'
    p.DIAGNOSIS = f.OUTPUT / 'diagnosis/diagnosis.json'
    p.S2 = f.OUTPUT / 's2/decision.json'
    e.REVIEW = a.S3 = p.OUTPUT / 'review/s3-review.json'
    a.SOURCE = ROOT / 'tests/fixtures/w3' / ROOT.name / ('contrast.csv' if alternate else 'a1.csv')
    a.OUTPUT = root / 'runs'
    docs = {f.ACCEPTANCE: ('synthetic ' + f.BASELINE).encode(),
            p.ACCEPTANCE: '总判定：通过 synthetic A'.encode(),
            e.ACCEPTANCE: '总判定：通过 synthetic B'.encode()}
    assert set(docs) == set(f.ACCEPTANCE_HASHES)
    f.ACCEPTANCE_HASHES = {path: sha(data) for path, data in docs.items()}
    return docs


def spawned(broken, *args, variant='synthetic'):
    sys.addaudithook(guard)
    synthetic_context(variant)
    from datainsight import analysis as a, feasibility as f
    if not broken:
        return a._worker(*args)
    # Isolate the second read in calculate, after the child's strategy check.
    calculate = a.calculate
    def changed_pin(*values):
        f.ACCEPTANCE_HASHES[f.ACCEPTANCE] = '0' * 64
        return calculate(*values)
    with patch.object(a, 'calculate', changed_pin):
        a._worker(*args)


def build_history(data_bytes=A1, expected=EXPECTED):
    from datainsight import analysis as a, feasibility as f
    root = f.LEGACY.parent.parent
    from datainsight import profile
    package = profile.OUTPUT_POLICY.output_root / f.LEGACY.parent.name
    profile.run_profile(a.source_check(a.SOURCE), profile.load_read_contract(), package)
    profile.verify_profile_references(package)
    fp = json.loads((package / 'fingerprints.json').read_bytes())
    assert all(fp[k]['bytes_read'] == len(data_bytes) and fp[k]['sha256'] == sha(data_bytes) for k in ('before', 'after'))
    for path in package.glob('*.json'):
        data = path.read_bytes()
        if path.name == 'profile.json':
            # Adapt only the legacy status; preserve the actual pending original.
            doc = f.parse(data)
            assert doc['metrics']['summary']['values'] == [{'row_count': sum(expected.values())}]
            assert doc['metrics']['behaviours']['values'] == [expected]
            data = f.encoded(dict(doc, status='success'))
        put(f.LEGACY.parent / path.name, data)
    put(root / 'production-commands.json', {'synthetic': True})
    return bind_history()


def bind_history():
    from datainsight import analysis as a, feasibility as f, planning as p, planning_methods as m
    from test_w2b1 import review_spec
    from test_w3 import terminal
    snapshot = f.load_accepted_profile(f.LEGACY, f.ACCEPTANCE)
    question = f.parse(a.read(a.QUESTION))
    snapshot['input_manifest']['files'].append({'path': f.relative(a.QUESTION), 'sha256': sha(a.read(a.QUESTION))})
    directory = f.new_run(p.DIAGNOSIS.parent)
    diagnosis = f.diagnose(question, snapshot, f.rules_module.registered_rules())
    diagnosis.update(run_id=directory.name, question_ref=f.relative(a.QUESTION), question_hash=sha(a.read(a.QUESTION)))
    f.save(p.DIAGNOSIS, diagnosis)
    f.save(directory / 'input-manifest.json', snapshot['input_manifest'])
    f.save(directory / 'reference-check.json', {'schema_version': '1.0', 'references_resolvable': True,
        **{k: snapshot[k] for k in ('profile_identity', 'acceptance_basis', 'source_kind')}})
    terminal(directory, 'diagnose')
    for decision, dest in [('accept', p.S2.parent), ('reject', f.OUTPUT / 'rejected')]:
        f.record_s2_decision(diagnosis, dict(decision=decision, actor='synthetic', confirmed_at=f.now()), dest)
        terminal(dest, 'decide')
    context = p.load_s2_accept(p.S2)
    directory = p.new_run(p.OUTPUT / 'candidates')
    plans = p.build_candidate_plans(context, m.registered_methods())
    plans['run_id'] = directory.name
    p.save(directory / 'candidate-plans.json', plans)
    p.save(directory / 'accepted-context.json', context)
    manifest = p.planning_manifest(context)
    p.save(directory / 'input-manifest.json', manifest)
    p.save(directory / 'reference-check.json', {'schema_version': '1.0', 'references_resolvable': True,
        'context_hash': sha(f.encoded(context)), 'manifest_hash': sha(f.encoded(manifest))})
    terminal(directory, 'candidates')
    p.record_s3_review(directory / 'candidate-plans.json', review_spec(), a.S3.parent)
    terminal(a.S3.parent, 'review')
    context = a.load_w3_context(a.S3)
    a.record_preservation_decision(context, a.StrategySpec('preserve_all', 'synthetic', 'not_provided'),
                                   a.OUTPUT / 'strategy')
    return a.OUTPUT / 'strategy/strategy.json'


def check_execution(directory, data_bytes=A1, expected=EXPECTED):
    from datainsight import analysis as a
    terminal = a.terminal(directory, 'execute')
    required = {'bindings.json', 'result.json', 'operation.json', 'calculation-evidence.json',
                'validation.json', 'report.md'}
    assert terminal['human_review_state'] == 'pending' and terminal['status'] == 'success'
    assert terminal['required_hashes'] == {name: sha((directory / name).read_bytes()) for name in required}
    result = json.loads((directory / 'result.json').read_bytes())
    evidence = json.loads((directory / 'calculation-evidence.json').read_bytes())
    states = json.loads((directory / 'validation.json').read_bytes())
    assert result == evidence['result'] == dict(buckets=expected, row_count=sum(expected.values()))
    assert evidence['worker'] == dict(exitcode=0, reaped=True, terminated=False)
    assert evidence['before']['sha256'] == evidence['after']['sha256'] == sha(data_bytes)
    assert evidence['query_count'] == 5 and evidence['sql']['behaviours']
    check = evidence['reconciliation']
    assert check['state'] == 'pass' and check['profile_summary']['row_count'] == sum(expected.values())
    assert check['profile_buckets'] == expected and check['bytes_read'] == len(data_bytes)
    assert states == evidence['validation'] and set(states) == {'execution', 'metric', 'boundary'}
    assert all(v['state'] == 'pass' and v['evidence_ref'] == 'calculation-evidence.json' for v in states.values())
    lines = (directory / 'report.md').read_text('utf8').splitlines()
    assert 'human_review_state=pending' in lines
    assert [line for line in lines if line.startswith('| ')] == [
        '| 行为组 | 记录数（条） | 计入条件 |',
        *(f'| {k} | {v} | {rule} |' for (k, v), rule in zip(expected.items(),
          ('精确匹配 pv', '精确匹配 fav', '精确匹配 cart', '精确匹配 buy', '行为字段为空（NULL）', '其余非空代码')))]
    assert f"**{sum(expected.values())} 条**" in '\n'.join(lines)
    assert evidence['claims'] == [dict(claim_type='behaviour_bucket_raw_record_count', bucket=k,
        value_ref='result.json#/buckets/' + k, evidence_ref='calculation-evidence.json#/sql/behaviours')
        for k in EXPECTED]
    return dict(result=result, states=states, worker=evidence['worker'], terminal=terminal)


def regression():
    if ROOT.name != BATCH:
        put(ROOT / 'runtime.json', environment())
    sys.addaudithook(guard)
    import test_w2a, test_w2b1, test_w2b2, test_w3, run_b09_finalization_evidence
    from datainsight import analysis as a, feasibility as f, planning as p, explanation as e
    modules = {n: x.__file__ for n, x in sys.modules.items()
               if n.startswith(('datainsight', 'test_w2', 'test_w3', 'run_b09'))}
    assert all(Path(path).is_relative_to(ROOT) for path in modules.values())
    assert not (ROOT / 'outputs').exists()
    assert not any(path.exists() for path in f.ACCEPTANCE_HASHES)
    def pages():
        return {f.relative(path): sha(path.read_bytes()) for path in
                [ROOT / 'README.md', *(ROOT / 'docs').rglob('*.md')]}
    before = pages()
    assert set(before) == set(PAGES)
    inventory = json.loads((ROOT / 'inventory.json').read_bytes())
    assert all(sha((ROOT / n).read_bytes()) == h for n, h in inventory.items())
    put(ROOT / 'loaded.json', dict(modules=modules, pages=before, hashes=inventory,
                                   pythonpath=os.environ['PYTHONPATH']))
    def passed(name, **details):
        print(json.dumps(dict(case=name, **details)), flush=True)

    def reject(name, reason, fn, *args):
        try:
            fn(*args)
        except f.BoundaryError as error:
            assert str(error) == reason, (name, str(error), reason)
            passed(name, reason=reason)
        else:
            raise AssertionError(name)

    passed('public_tree')
    for case in unittest.defaultTestLoader.loadTestsFromTestCase(test_w2b1.PlanningLogicTests):
        case.debug()
        passed(case.id())
    for module, stage in [(test_w2a, 'W2-A'), (test_w2b1, 'W2-B1'), (test_w2b2, 'W2-B2')]:
        reject(stage, 'historical_input_missing:docs/acceptance/' + stage + '-v1.md', module.historical_inputs)
    development = ROOT / 'outputs/_scratch/development'
    package = test_w2a.fixture(development)
    with patch.object(f, 'FIXTURE', development):
        snapshot = f.load_accepted_profile(package / 'profile.json', package / 'fixture-acceptance.json')
        assert snapshot['source_kind'] == 'controlled_fixture'
    passed('development_profile_without_archives')

    assert A1 == (ROOT / 'docs/counts.md').read_bytes().replace(b'\r\n', b'\n').split(b'\x60\x60\x60csv\n')[1].split(b'\x60\x60\x60')[0]
    counts = Counter()
    for row in csv.reader(A1.decode().splitlines(), strict=True):
        assert len(row) == 5
        code = row[3]
        counts[code if code in ('pv', 'fav', 'cart', 'buy') else 'other' if code else 'missing'] += 1
    assert counts == EXPECTED and sum(counts.values()) == 10
    passed('independent_A1', counts=counts, sha256=sha(A1))
    docs = synthetic_context()
    put(a.SOURCE, A1)
    for path, data in docs.items():
        put(path, data)
    strategy = build_history()
    def identities():
        return {f.relative(path): sha(path.read_bytes()) for directory in (f.OUTPUT, strategy.parent)
                for path in directory.rglob('*') if path.is_file()}
    original = identities()
    put(ROOT / 'before.json', original)
    ctx, receipt = a.load_strategy(strategy)
    logical = {item['path']: item['sha256'] for item in ctx.bindings['files']}
    assert all(logical[f.relative(path)] == sha(docs[path]) for path in (f.ACCEPTANCE, p.ACCEPTANCE))
    assert f.relative(e.ACCEPTANCE) not in logical
    assert e.load_approved_plan(e.REVIEW).identity['dataset_version'] == sha(A1)
    passed('legacy_reload')
    with patch.object(p, 'S2', f.OUTPUT / 'rejected/decision.json'):
        reject('rejected_decision', 's2_not_accepted', p.load_s2_accept, p.S2)
    reject('unlisted', 'acceptance_path_not_allowed', f.read_acceptance, ROOT / f.ACCEPTANCE.name)
    spawn = mp.get_context('spawn')
    process = spawn.Process
    def execute(name, broken=False):
        def create(**kwargs):
            assert kwargs['target'] == a._worker
            return process(target=spawned, args=(broken, *kwargs['args']))
        directory = a.OUTPUT / name
        with patch.object(spawn, 'Process', side_effect=create):
            a.execute_verified_plan(strategy, directory)
        passed(name, **check_execution(directory))
    execute('original')
    reject('duplicate_output', 'output_exists', a.execute_verified_plan, strategy, a.OUTPUT / 'original')
    check_execution(a.OUTPUT / 'original')
    f.ARCHIVE.mkdir(parents=True)
    for path in docs:
        path.rename(f.ARCHIVE / path.name)
    assert pages() == before
    for path, loader, arg in [(f.ACCEPTANCE, f.load_diagnosis, p.DIAGNOSIS),
                              (p.ACCEPTANCE, p.verify_review, a.S3),
                              (e.ACCEPTANCE, e.load_approved_plan, e.REVIEW)]:
        local = f.ARCHIVE / path.name
        saved = ROOT / 'held' / path.name
        saved.parent.mkdir(exist_ok=True)
        local.rename(saved)
        reject('missing_' + path.name, 'acceptance_missing', loader, arg)
        if path == e.ACCEPTANCE:
            execute('local')
        else:
            reject('stop_' + path.name, 'acceptance_missing', a.execute_verified_plan, strategy, a.OUTPUT / 'invalid')
            assert not (a.OUTPUT / 'invalid').exists()
        put(path, docs[path] + ' 总判定：通过 changed'.encode())
        reject('changed_' + path.name, 'acceptance_identity_changed', loader, arg)
        saved.rename(local)
        reject('conflict_' + path.name, 'acceptance_conflict', loader, arg)
        path.rename(saved)
    assert e.load_approved_plan(e.REVIEW).identity['dataset_version'] == sha(A1)
    assert a.load_strategy(strategy)[0].bindings == ctx.bindings
    passed('local_reload')
    reject('worker_failure', 'worker_computation_failed', execute, 'failed', True)
    failure = a.OUTPUT / 'failed'
    assert json.loads((failure / 'final-status.json').read_bytes())['status'] == 'failed'
    assert not (failure / 'result.json').exists() and not (failure / 'report.md').exists()
    assert a.WORKER_OBSERVATION['reaped']
    passed('failure_terminal')
    after = identities()
    put(ROOT / 'after.json', after)
    assert original == after and pages() == before
    passed('unchanged_manifests_decisions_pages')
    return strategy


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch', required=True, choices=PUBLIC_BATCHES)
    parser.add_argument('--isolated', action='store_true')
    args = parser.parse_args()
    if args.isolated:
        if ROOT.parts[-3:] != ('outputs', '_scratch', args.batch):
            raise RuntimeError('isolated_tree_required')
        regression()
        return 0
    return assemble(args.batch)


if __name__ == '__main__':
    raise SystemExit(main())
