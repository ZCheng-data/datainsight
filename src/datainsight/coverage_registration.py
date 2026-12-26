"""Fixed v2 candidate. The descriptor is not an execution permission."""
from pathlib import PurePosixPath
from . import coverage_method as v1

PIN = 'e8afb0be134380e8bb69c4dd735041bd08431c73b89b9be2da7ac166fe8a5c2b'
SPEC = {
    "registry": "coverage-fixed-v2",
    "method": "M-PV-BUY-ID-COVERAGE",
    "plan": "P-PV-BUY-ID-COVERAGE",
    "version": "v2",
    "metric": "3390022d7dda4b01e2ca4a31e6c7febb9f2fc85c5777db80bca1f78f0a4f20b5",
    "question_v1": "43d27d1ac7da19126ae9e2261582b7037bbfa03c07d843cc53e2993b139fc915",
    "rule_v1": "1b10260098e9ce653b4177e84fdc81d83b6fd39b1bd91bb8aa5f2b5b4ec92c05",
    "contract_v1": "42d635817eb6aa558f514ef5cfe2dcda980387cb0fb21076b9f04c2f41ad4c08",
    "format": "coverage-zh-v2",
    "sql": {
        "main": "2711ea5786eb5ae6a04c5340c1b4b1f8271b2020a42974c75113d750b202efd8",
        "independent": "80b00e813c75644950682cb2b06ea53cd56fb234776ed5b7bea2c3cde29abab1",
        "settings": "2c030d8ab480964e00cf6f70082eb6505cfde1cecf9066457b14fc94ea833ef3"
    },
    "parameters": "settings none; main and independent one accepted source each",
    "limits": [
        3,
        1,
        256,
        180
    ],
    "validation": [
        "preserve_all",
        "profile margins",
        "independent sets and missing",
        "partition and half-up",
        "review pending"
    ]
}
FORMAT = SPEC['format']
NOTICE = '合成登记演练 v2，仅确认本阶段，人工解释待确认。'
# Local selection never grants data access. Historical rehearsal state is separate.
LOCAL_NOTICE = '本地已登记 v2。每次须分别接受问题、确认方案与口径、确认保留全部记录。尚无本次运行授权。'
PURPOSE = 'local_selection_only'
COUNT_QUESTION = 'configs/w2a-question-v1.json'
LOCAL_METHODS = {
    COUNT_QUESTION: ('M-BEHAVIOUR-RECORDS', 'v1'),
    v1.QUESTION: ('M-PV-BUY-ID-COVERAGE', 'v2'),
}
REHEARSAL = None
RUN = None


def definition():
    metric = v1.definition()
    metric['limitations'] = v1.LIMITS[:3]
    metric['percentage'] = '覆盖数除以 U 再乘 100，保留精确分子和分母。U 为零时不适用，percent 为空。U 非零时，零覆盖显示 0.00%，正比例也可能舍入显示为 0.00%，应查分子。'
    return metric


def trusted():
    from . import coverage_execution as ce
    return (v1.digest(SPEC) == PIN and v1.digest(definition()) == SPEC['metric']
            and (v1.METHOD, v1.PLAN) == (SPEC['method'], SPEC['plan'])
            and {k:v['sha256'] for k,v in ce.queries('').items()} == SPEC['sql'])


def active():
    from . import feasibility as f
    if REHEARSAL is None:
        return False
    if (not trusted() or not isinstance(REHEARSAL,tuple) or len(REHEARSAL)!=5
            or REHEARSAL != (PIN, f.ROOT, REHEARSAL[2], f.LEGACY, f.BASELINE)
            or f.ROOT.parent.name != '_scratch' or not REHEARSAL[2].is_relative_to(f.ROOT)):
        f.fail('registration_mismatch')
    return True


def local():
    """Historical regression interpreters alone simulate the pre-admission catalog."""
    from . import feasibility as f
    if LOCAL_METHODS.get(v1.QUESTION) != (SPEC['method'], 'v2') or not trusted():
        f.fail('registration_mismatch')
    return True


def select(question):
    from . import feasibility as f, planning_methods as counts
    if question == COUNT_QUESTION:
        if LOCAL_METHODS[question] != (counts.METHOD, counts.VERSION):
            f.fail('registration_mismatch')
        return counts.registered_methods()
    if question != v1.QUESTION:
        f.fail('question_not_allowed')
    if not local():
        return registry() if active() else v1.registry()
    for key, path in (('question_v1', f.ROOT/v1.QUESTION), ('rule_v1', f.ROOT/v1.SOURCE),
                      ('contract_v1', f.CONTRACT)):
        actual = f.digest(f.read_bytes(path))
        if actual != SPEC[key]:
            f.fail('registration_basis_mismatch', object=key, expected=SPEC[key], actual=actual)
    return registry()


def selected_candidate(context):
    if not local():
        return candidate(context) if active() else v1.candidate(context)
    plan = candidate(context)
    plan.update(purpose=PURPOSE, limitations=definition()['limitations']+[LOCAL_NOTICE])
    return plan


def registry():
    return dict(registry_id=SPEC['registry'], registry_version='v2', registry_hash=PIN, method_ids=[v1.METHOD])


def identity():
    return dict(id=SPEC['registry'], version='v2', hash=PIN)


def candidate(context):
    plan = v1.candidate(context)
    plan.update(method_version='v2', plan_version='v2', metric_definition_version='v2',
                metric_definition=definition(), metric_definition_hash=SPEC['metric'],
                limitations=definition()['limitations']+[NOTICE], registration=identity())
    plan['method_hash'] = v1.digest({k:plan[k] for k in ('method_id','method_version','rule_version',
                                    'metric_definition_hash','execution_allowed','registration')})
    return plan


def authorize(a, b, receipt):
    if local():
        select(v1.QUESTION)
        if b['plan'].get('purpose') != PURPOSE or receipt.get('purpose') != PURPOSE:
            a.fail('coverage_purpose_mismatch')
        a.fail('coverage_run_not_authorized')
    if (not active() or b['review']['registry_identity'] != identity()
            or b['plan']['metric_definition_hash'] != SPEC['metric']
            or b['dataset_version'] != REHEARSAL[4] or a.profile.PRODUCTION != REHEARSAL[2]
            or a.SOURCE != REHEARSAL[2] or b['source_path'] != str(REHEARSAL[2])
            or b['profile_ref'] != a.f.relative(REHEARSAL[3])
            or RUN != (b['s3_hash'], v1.digest(receipt))):
        a.fail('registration_mismatch')
    # Both processes have rebuilt the chain. A self-consistent chain can still
    # describe different bytes from the registered release. Check the bound
    # identities, their unique manifest entries and a fresh fixed-path read.
    review = b['review']
    for key, path, bound in (
            ('question_v1', a.ROOT/v1.QUESTION, review['question_identity']['hash']),
            ('rule_v1', a.ROOT/v1.SOURCE, review['diagnostic_rules_identity']['hash']),
            ('contract_v1', a.f.CONTRACT, b['read_contract_hash'])):
        expected = SPEC[key]
        ref = a.f.relative(path)
        entries = [item['sha256'] for item in b['files'] if item['path']==ref]
        current = a.f.digest(a.read(path))
        if bound != expected or entries != [expected] or current != expected:
            a.fail('registration_basis_mismatch', object=key, expected=expected,
                   actual=dict(bound=bound, manifest=entries, current=current))


def manifest(a, b, files):
    """Rebuild role-ordered inventories without dereferencing any package path."""
    from . import feasibility as f
    r = b['review']
    root = PurePosixPath(b['profile_ref'])
    def stage(ref, *primary):
        folder = PurePosixPath(ref).parent
        return [str(folder/name) for name in (*primary,'final-status.json',*a.p.REQUIRED)]
    inputs = [f.relative(f.ACCEPTANCE), str(root), str(root.parent.parent/'production-commands.json'),
              f.relative(f.CONTRACT)]
    inputs += [str(root.with_name(k+'-'+kind+'.json')) for k in f.FIELDS for kind in ('evidence','result')]
    inputs += [str(root.with_name('fingerprints.json')), v1.QUESTION]
    upstream = inputs + stage(r['s2_receipt_ref'],'decision.json') + stage(r['diagnosis_ref'],'diagnosis.json')
    upstream += [v1.SOURCE, 'src/datainsight/profile_templates.py']
    expected = upstream + stage(b['s3_ref'],'s3-review.json') + stage(
        r['plan_set_ref'],'candidate-plans.json','accepted-context.json')
    def digest(names):
        return v1.digest(dict(schema_version='1.0',files=[dict(path=k,sha256=files[k]) for k in names]))
    def bound(ref, names):
        return files[str(PurePosixPath(ref).with_name('input-manifest.json'))] == digest(names)
    return (list(files)==expected and b['files']==[dict(path=k,sha256=files[k]) for k in expected]
            and bound(r['diagnosis_ref'],inputs) and bound(r['s2_receipt_ref'],inputs)
            and bound(r['plan_set_ref'],upstream) and bound(b['s3_ref'],upstream)
            and digest(upstream)==r['input_manifest_hash'])
