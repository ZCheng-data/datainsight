"""Synthetic coverage adapter. No production grant or user-selectable SQL."""
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import sys
from . import coverage_method as m, feasibility as f, planning as p, profile, coverage_registration as reg

METRICS = m.definition()['outputs']
COLUMNS = [k for k in METRICS if not k.endswith('_rate')]
CHECKS = ['pv_ids', 'buy_ids', 'both', 'pv_only', 'buy_only', 'neither', 'pv_missing', 'buy_missing']
SETTINGS = ("SELECT name, value FROM duckdb_settings() WHERE name IN "
            "('memory_limit','threads','temp_directory','extension_directory','autoinstall_known_extensions',"
            "'autoload_known_extensions','allow_unsigned_extensions','enable_external_access')")
MAIN = f"""WITH grouped AS (
 SELECT user_id, count(*) AS n, count(*) FILTER(WHERE behaviour='pv') AS x,
 count(*) FILTER(WHERE behaviour='buy') AS y
 FROM {profile.READ_RELATION} GROUP BY user_id)
SELECT sum(n) AS records, sum(if(user_id IS NULL,0,n)) AS identified,
 sum(if(user_id IS NULL,n,0)) AS unidentified, count(user_id) AS universe,
 sum(x) AS pv_records, sum(if(user_id IS NULL,x,0)) AS pv_missing,
 count(user_id) FILTER(x>0) AS pv_ids,
 sum(y) AS buy_records, sum(if(user_id IS NULL,y,0)) AS buy_missing,
 count(user_id) FILTER(y>0) AS buy_ids,
 count(user_id) FILTER(x>0 AND y>0) AS both,
 count(user_id) FILTER(x>0 AND y=0) AS pv_only,
 count(user_id) FILTER(x=0 AND y>0) AS buy_only,
 count(user_id) FILTER(x=0 AND y=0) AS neither FROM grouped"""
INDEPENDENT = f"""WITH d AS (SELECT user_id, behaviour FROM {profile.READ_RELATION}),
 u AS (SELECT DISTINCT user_id FROM d WHERE user_id IS NOT NULL),
 x AS (SELECT DISTINCT user_id FROM d WHERE user_id IS NOT NULL AND behaviour='pv'),
 y AS (SELECT DISTINCT user_id FROM d WHERE user_id IS NOT NULL AND behaviour='buy')
SELECT (SELECT count(*) FROM x) AS pv_ids, (SELECT count(*) FROM y) AS buy_ids,
 (SELECT count(*) FROM (FROM x INTERSECT FROM y)) AS both,
 (SELECT count(*) FROM (FROM x EXCEPT FROM y)) AS pv_only,
 (SELECT count(*) FROM (FROM y EXCEPT FROM x)) AS buy_only,
 (SELECT count(*) FROM (FROM u EXCEPT FROM x EXCEPT FROM y)) AS neither,
 (SELECT count(*) FROM d WHERE user_id IS NULL AND behaviour='pv') AS pv_missing,
 (SELECT count(*) FROM d WHERE user_id IS NULL AND behaviour='buy') AS buy_missing"""


@f.consistent_reads
def context(a, path):
    review, plans, accepted, manifest = p.verify_review_chain(path)
    if review['decision'] != 'approve':
        a.fail('s3_not_approved')
    if (accepted['question_ref'] != m.QUESTION or plans['candidates'] != [reg.selected_candidate(accepted)]
            or review['acceptance_scope'] != 'S3_plan_and_metric_only'):
        a.fail('unique_method_required')
    files = manifest['files'].copy()
    for folder, names in ((path.parent, ('s3-review.json',)),
                          ((a.ROOT / review['plan_set_ref']).parent, ('candidate-plans.json','accepted-context.json'))):
        for name in (*names, 'final-status.json', *p.REQUIRED):
            target = folder / name
            files.append(dict(path=f.relative(target), sha256=f.digest(a.read(target))))
    snapshots = {key:f.parse(a.read(f.LEGACY.with_name(key+'-evidence.json')))
                 for key in ('summary','columns','behaviours')}
    return a.ExecutionContext(dict(schema_version='1.0', s3_ref=f.relative(path), review=review,
        s3_hash=f.digest(a.read(path)), dataset_version=review['dataset_version'], files=files,
        source_path=str(profile.PRODUCTION), plan=plans['candidates'][0], profile_ref=f.relative(f.LEGACY),
        profile_queries=snapshots, read_contract_hash=f.digest(a.read(profile.CONTRACT_PATH)),
        read_contract_canonical=profile.load_read_contract().canonical_json))


def synthetic_grant():
    # Only the isolated test harness supplies an in-memory capability, separately in each process.
    return None


def authorize(a, b, receipt):
    if b['plan']['method_version']=='v2':
        return reg.authorize(a,b,receipt)
    if reg.local():
        a.fail('coverage_purpose_mismatch')
    target = Path(b['source_path'])
    if (synthetic_grant() != (a.ROOT, target, b['dataset_version'], m.METHOD, b['s3_hash'])
            or target != a.SOURCE or target != profile.PRODUCTION
            or target.parent != a.ROOT/'tests/fixtures/b1' or b['plan']['method_id'] != m.METHOD
            or b['plan']['execution_allowed'] is not False):
        a.fail('coverage_not_authorized')


def rate(n, d):
    percent = str((Decimal(n)*100/d).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)) if d else None
    return dict(numerator=n, denominator=d, percent=percent)


def queries(source):
    return {key:dict(sql=sql, sha256=f.digest(sql.encode()), parameters=args, columns=columns)
            for key, sql, args, columns in [('settings', SETTINGS, [], ['name','value']),
                                          ('main', MAIN, [source], COLUMNS),
                                          ('independent', INDEPENDENT, [source], CHECKS)]}


def calculate(a, b, receipt):
    import duckdb
    authorize(a, b, receipt)
    a.check_receipt(receipt, receipt['run_id'], rehearsal=b['plan']['method_version']=='v2')
    if receipt['bindings_hash'] != f.digest(a.payload(b)):
        a.fail('worker_binding_changed')
    a.source_check(a.SOURCE)
    if sys.version_info[:3] != (3,12,9) or duckdb.__version__ != '1.4.1':
        a.fail('dependency_version_mismatch')
    config = a.expected_configuration()
    specs = queries(str(a.SOURCE))
    with duckdb.connect(':memory:', config=dict(config, memory_limit='256MiB')) as db:
        def run(key):
            q = specs[key]
            a.QUERY_COUNT += 1
            cursor = db.execute(q['sql'], q['parameters'])
            names = [c[0] for c in cursor.description]
            if names != q['columns']:
                a.fail('worker_metric_invalid')
            if key == 'settings':
                return dict(cursor.fetchall())
            row, = cursor.fetchall()
            return dict(zip(names, row))
        observed = run('settings')
        if observed != config:
            a.fail('resource_configuration_mismatch')
        result = run('main')
        independent = run('independent')
    for code in ('pv','buy'):
        result[code+'_rate'] = rate(result[code+'_ids'], result['universe'])
    return dict(status='success', result=result, independent=independent, configuration=observed,
                queries=specs, query_count=a.QUERY_COUNT, python_version=sys.version.split()[0],
                duckdb_version=duckdb.__version__, dataset_version=b['dataset_version'])


def reconcile(a, b, computation, before, after):
    if any(fp['sha256'] != b['dataset_version'] for fp in (before, after)):
        a.fail('profile_version_mismatch')
    rows = {key:f.parse(a.read(f.LEGACY.with_name(key+'-result.json'))) for key in b['profile_queries']}
    return dict(profile=rows, fingerprints=f.parse(a.read(f.LEGACY.with_name('fingerprints.json'))),
                independent_delta={k:computation['result'][k]-computation['independent'][k] for k in CHECKS})


def validate(a, directory, bindings, evidence, result):
    try:
        layers = a.cr.check(a, directory, bindings, evidence, result)
    except a.cr.Conflict as exc:
        a.fail(exc.args[0])
    return a.ValidationResult(layers)
