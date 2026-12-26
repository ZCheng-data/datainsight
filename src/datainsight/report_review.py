"""Read one bounded execution snapshot. References inside it are data, never I/O targets."""
from pathlib import Path, PurePosixPath
from . import diagnostics as ui, feasibility as f, planning_methods as methods, profile

FORMAT = 'counts-zh-v1'
CALC = 'calculation-evidence.json'
FINAL = 'final-status.json'
FILES = ('bindings.json', CALC, 'result.json', 'validation.json', 'report.md', 'operation.json')
GROUPS = dict(pv='精确匹配 pv', fav='精确匹配 fav', cart='精确匹配 cart',
              buy='精确匹配 buy', missing='行为字段为空（NULL）', other='其余非空代码')

# Published v1 files in LF and CRLF checkouts. Verification never opens these files.
REGISTRY = ('c158f87f997a07404d9faddfa578a72f19f56c607b8d2316f86db80f2b9cbc30',
            '8ab762a684d87fede7ab3dad0e07e20bc81172c82893580cf14eb2da52e610a7')
QUESTION = ('200ae28ffb5492c3bc891eec16896f85ca103324ec8117a4885ea867d7fa9889',
            '3b77d9ed299c72ef621693175f2aad516aa8becd34b403438bedb39b01f25262')
CONTRACT = ('42d635817eb6aa558f514ef5cfe2dcda980387cb0fb21076b9f04c2f41ad4c08',
            'f14d7383264d550d26a8d8493a347e38c6f41f9962f7d9d6685cd2e185a052f8')


def tag(directory):
    return f.digest(f.relative(directory).encode())[:24]


def render(directory, evidence):
    result = evidence['result']
    rows = '\n'.join(f"| {key} | {result['buckets'][key]} | {rule} |"
                     for key, rule in GROUPS.items())
    return f"""# 全文件行为记录计数｜人工复核草稿

> **仅凭正文无法确认执行成功。** 请核对同目录的 `final-status.json`。
> 在本项目环境中运行下方命令，用执行目录的绝对路径替换占位符。
> 仅当返回 `reviewable=true` 且运行标识与 `{tag(directory)}` 一致时，才可送人工复核。

`python -B -m datainsight.analysis verify-report --run-dir "<执行目录>" --bucket buy`

## 各行为组分别有多少条原始记录？

| 行为组 | 记录数（条） | 计入条件 |
|---|---:|---|
{rows}

六组合计覆盖绑定文件的全部 **{result['row_count']} 条**原始记录。总数仅用于核对覆盖范围，分母不适用。
行为代码区分大小写，不去除首尾空格。例如 `BUY` 和带尾空格的 `buy` 都归入 `other`。
空串按 NULL 读取，其他字段为空不排除该行。所有记录均保留，若有重复，每行仍单独计数。

## 人工复核要点

`buy` 只表示代码匹配。汇总无法确认支付、订单量或是否存在重复上报。
请核实事件定义、订单标识与状态、记录关联和去重规则，再判断能否用于订单分析。
请另核实空值和其他代码的含义、采集范围与覆盖日期。计数无法说明行为顺序或原因。

三层技术校验已通过。人工解释待审，外发须另行批准。

human_review_state=pending

## 核查依据

- 将命令中的 `buy` 替换为任一表中组名。分组值见 `result.json#/buckets`，覆盖量见 `/row_count`。
- `calculation-evidence.json` 中，`/claims` 按表序列出六项声明，`/sql/behaviours` 和 `/sql/summary` 分别对应分组和覆盖量。
- `bindings.json` 的 `/dataset_version` 标识数据，`/plan/method_id` 为 M-BEHAVIOUR-RECORDS，口径见 `/plan/metric_definition`。
- 计算证据中的 `/strategy_ref` 指向独立保留决定，`/reconciliation` 记录画像对账。技术校验见 `validation.json`。
""".encode()


def require(condition):
    if not condition:
        raise ValueError('inconsistent evidence')


def check_bindings(b, e):
    files = {}
    for item in b['files']:
        f.hash_value(item['sha256'])
        require(files.setdefault(item['path'], item['sha256']) == item['sha256'])
    q, reg, plan = b['question_identity'], b['registry_identity'], b['plan']
    f.hash_value(b['dataset_version'])
    require(b['schema_version'] == '1.0' and files[b['s3_ref']] == b['s3_hash']
            and q['ref'] == plan['question_ref'] == 'configs/w2a-question-v1.json'
            and q['version'] == 'v1' and q['hash'] == files[q['ref']] in QUESTION
            and reg['id'] == methods.REGISTRY_ID and reg['version'] == methods.VERSION
            and reg['hash'] == files['src/datainsight/planning_methods.py'] in REGISTRY
            and plan['plan_id'] == 'P-BEHAVIOUR-RECORDS' and plan['method_id'] == methods.METHOD
            and plan['plan_version'] == plan['metric_definition_version'] == methods.VERSION
            and plan['metric_definition'] == methods.definition()
            and plan['metric_definition_hash'] == f.digest(f.encoded(methods.definition()))
            and e['plan_hash'] == f.digest(f.encoded(plan))
            and b['read_contract_hash'] == files['configs/w1b-read-contract-v1.json'] in CONTRACT
            and b['read_contract_canonical'] == profile.validate_read_contract(
                profile.ReadContract(profile.EXPECTED)).canonical_json)
    return files


class PlanConflict(Exception):
    """Only fixed public field labels may be passed to this diagnostic."""


def check_plan(plan, profile_ref, files, buckets):
    def match(condition, code, field):
        if not condition:
            raise PlanConflict(code, field)

    match(plan.get('grain') == plan['metric_definition']['grain'],
          'grain_mismatch', '方案 grain 与指标 metric_definition/grain')
    match(plan.get('required_fields') == ['behaviour'] and plan.get('optional_fields') == [],
          'premise_mismatch', '行为列 required_fields、optional_fields')
    match(plan.get('unmet_conditions') == [], 'premise_mismatch', '未满足条件 unmet_conditions')
    checks, refs = plan.get('prerequisites'), plan.get('satisfied_evidence')
    premises = (('behaviour column', '行为列'), ('referenced aggregate tool result', '行为汇总'))
    match(type(checks) is list, 'premise_mismatch', 'prerequisites')
    names = [c.get('premise') for c in checks if isinstance(c, dict)]
    for name, label in premises:
        match(names.count(name) <= 1, 'premise_mismatch', label + ' prerequisites/premise 重复')
    for name, label in premises:
        match(name in names, 'premise_mismatch', label + ' prerequisites/premise 缺失')
    match(len(checks) == 2, 'premise_mismatch', 'prerequisites 数量')
    match(type(refs) is list and len(refs) == 2, 'reference_mismatch', 'satisfied_evidence 数量')
    for (name, label), check in zip(premises, checks):
        match(check.get('premise') == name and check.get('state') == 'met',
              'premise_mismatch', label + ' prerequisites/premise、state')
        match(check.get('rule_id') == methods.METHOD and
              check.get('rule_version') == plan.get('rule_version') == 'v1',
              'premise_mismatch', label + ' rule_id、rule_version')

    # Compare the two representations first, then anchor them independently to
    # the reconciled profile and its inventory. No referenced path is opened.
    schema, aggregate = (check.get('evidence') for check in checks)
    match(isinstance(schema, str) and schema == refs[0], 'reference_mismatch', '行为列 reading_schema')
    match(schema == str(profile_ref) + '#reading_schema', 'profile_reference_mismatch', '画像 reading_schema')
    fields = ('evidence_ref', 'result_ref', 'result_sha256')
    match(all(type(item) is dict and set(item) == set(fields) for item in (aggregate, refs[1])),
          'reference_mismatch', '行为汇总 evidence_ref、result_ref、result_sha256')
    for field in fields:
        match(aggregate[field] == refs[1][field], 'reference_mismatch', '行为汇总 ' + field)
    for field, filename in (('evidence_ref', 'behaviours-evidence.json'),
                            ('result_ref', 'behaviours-result.json')):
        expected = str(profile_ref.with_name(filename))
        match(aggregate[field] == expected and expected in files,
              'profile_reference_mismatch', '画像行为汇总 ' + field)
    match(aggregate['result_sha256'] == files[aggregate['result_ref']] ==
          f.digest(profile.json_bytes([buckets])), 'profile_digest_mismatch',
          '行为汇总 result_sha256、绑定清单与画像分组')


def check_profile(b, e, result, files):
    rec = e['reconciliation']
    ref = PurePosixPath(rec['profile_ref'])
    require(ref.name == 'profile.json' and ref.parts[0] == 'outputs' and '..' not in ref.parts
            and rec['profile_ref'] == str(ref) and str(ref) in files)
    for name in ('summary-result.json', 'behaviours-result.json', 'fingerprints.json',
                 'summary-evidence.json', 'behaviours-evidence.json'):
        require(str(ref.with_name(name)) in files)
    require(files[str(ref.with_name('summary-result.json'))] ==
            f.digest(profile.json_bytes([rec['profile_summary']])))
    require(rec['state'] == 'pass' and rec['dataset_version'] == b['dataset_version']
            and type(rec['bytes_read']) is int and rec['bytes_read'] > 0
            and f.encoded(rec['profile_summary']) == f.encoded({'row_count': result['row_count']})
            and f.encoded(rec['profile_buckets']) == f.encoded(result['buckets']))
    for fp in (e['before'], e['after']):
        require(fp['sha256'] == b['dataset_version'] and type(fp['bytes_read']) is int
                and fp['bytes_read'] == rec['bytes_read'])
    check_plan(b['plan'], ref, files, rec['profile_buckets'])


def describe(directory, bucket, b, result):
    plan, reg = b['plan'], b['registry_identity']
    return dict(status='success', reason_code='ok', reviewable=True, run_tag=tag(directory),
                human_review_state='pending', message='正式终态成功，包内一致，可送人工复核。外发另批。',
                scope='仅核对正式终态和六文件。未重查当前来源、独立策略及画像原件、历史授权或人工结论，不认证来源真实性。',
                bucket=bucket, count=result['buckets'][bucket], unit='原始记录（条）', denominator='不适用',
                rule=GROUPS[bucket] + '，区分大小写，保留空格及重复行',
                coverage='全文件', row_count=result['row_count'], value_ref='result.json#/buckets/' + bucket,
                claim_ref=CALC + '#/claims/' + str(list(GROUPS).index(bucket)),
                query_ref=CALC + '#/sql/behaviours', total_ref='result.json#/row_count',
                summary_ref=CALC + '#/sql/summary', dataset_version=b['dataset_version'],
                method_id=methods.METHOD, registry=reg['id'], registry_version=reg['version'],
                plan_version=plan['plan_version'], metric_definition_version=plan['metric_definition_version'],
                bindings='bindings.json → /dataset_version、/registry_identity/hash、/plan/method_id、/plan/metric_definition_hash',
                evidence=CALC + ' → /plan_hash、/sql_hashes、/strategy_receipt/decision（preserve_all）、'
                         '/strategy_ref、/strategy_hash、/reconciliation、/validation',
                validation='validation.json → /execution、/metric、/boundary 均通过')


def reject(code, obj, status='unverified', **details):
    actual, action = {
        'grain_mismatch': ('方案与指标的统计粒度冲突', '核对方案和指标定义是否都按单条原始记录统计'),
        'premise_mismatch': ('必要前提缺失、重复或未满足', '核对行为列、汇总前提及规则身份，检查未满足条件'),
        'reference_mismatch': ('方案前提与满足依据引用不一致', '逐项对照 prerequisites 和 satisfied_evidence'),
        'profile_reference_mismatch': ('引用与对账画像或清单不符', '按 reconciliation/profile_ref 核对行为组文件及结构引用'),
        'profile_digest_mismatch': ('行为结果摘要不一致', '比对方案中的结果摘要、清单登记值与对账分组摘要'),
        'wrong_target': ('对象不是执行目录', '指定执行根下已有的直接子目录，排除策略目录'),
        'run_failed': ('正式终态为失败，残留草稿及临时文件无效', '保留现场，核对正式失败原因'),
        'unsupported_format': ('缺少受支持的报告格式标记', '按原版本人工核对，不改写旧包'),
        'hash_mismatch': ('与正式清单摘要不符', '保留原件，核对文件是否来自同次执行'),
        'unreadable': ('缺失、不可读或超限', '核对文件位置、大小和读取权限'),
    }.get(code, ('字段缺失、无效或相互矛盾', '比对同次执行的正式清单和对应字段，保留原件'))
    ui.emit(dict(status=status, reason_code=code, reviewable=False, step='只读核查', object=obj,
                 expected='同次执行的完整一致证据', actual=actual, impact='不可送审',
                 next_step=action, directory='只读，未创建目录', **details), stderr=True)
    return 1


def verify(a, raw, bucket, metric=None):
    # Keep the diagnostic at the check that failed. Never echo untrusted values.
    code, obj = 'wrong_target', '执行目录'
    try:
        directory = Path(raw)
        f.identifier(directory.name)
        require(directory.parent == a.OUTPUT and not directory.name.endswith('.')
                and not directory.is_reserved() and f.path_check(directory, a.OUTPUT).is_dir())
        code, obj = 'unreadable', FINAL
        data = a.read(directory / FINAL)
        code = 'invalid_terminal'
        t = f.parse(data)
        if t['command'] == 'strategy':
            return reject('wrong_target', '策略目录', 'invalid_target')
        require(t['command'] == 'execute' and t['run_id'] == directory.name
                and t['human_review_state'] == 'pending' and type(t['exit_status']) is int)
        f.timestamp(t['completed_at'])
        if t['status'] == 'failed':
            reason = t['reason_code']
            require(t['schema_version'] == '1.1' and t['exit_status'] == 1 and t['required_hashes'] == {}
                    and t['step'] in ui.STEPS.values() and t['directory'] == '已创建本次目录'
                    and isinstance(reason, str) and reason.isascii() and reason.isidentifier()
                    and len(reason) <= 80 and reason not in ('ok', 'pending')
                    and all(isinstance(t[k], str) and t[k] for k in ('object', 'impact', 'next_step'))
                    and all(k in t for k in ('expected', 'actual')))
            known = reason in ui.DETAIL
            return reject('run_failed', FINAL, 'failed', run_tag=tag(directory),
                          failure_reason=reason if known else 'execution_failed',
                          cause=ui.DETAIL[reason][2] if known else '请核对正式终态的 reason_code',
                          human_review_state='pending')
        f.exact(t, ('schema_version', 'run_id', 'command', 'status', 'exit_status',
                    'completed_at', 'required_hashes', 'human_review_state'))
        require(t['status'] == 'success' and t['schema_version'] == '1.0' and t['exit_status'] == 0)
        hashes = t['required_hashes']
        f.exact(hashes, FILES)
        for digest in hashes.values():
            f.hash_value(digest)
        snapshot = {}
        for obj in FILES:
            code = 'unreadable'
            snapshot[obj] = a.read(directory / obj)
            code = 'hash_mismatch'
            require(f.digest(snapshot[obj]) == hashes[obj])

        code = 'invalid_json'
        docs = {}
        for obj in FILES:
            if obj != 'report.md':
                docs[obj] = f.parse(snapshot[obj])
        b, e, result = docs['bindings.json'], docs[CALC], docs['result.json']
        code, obj = 'unsupported_format', CALC + '#/report_format'
        require(e.get('report_format') == (a.cr.format_for(b) if metric else FORMAT))
        code, obj = 'operation_mismatch', 'operation.json'
        op = docs[obj]
        f.timestamp(op['recorded_at'])
        require(op['schema_version'] == '1.0' and op['command'] == 'execute' and op['argv'] == ['execute']
                and op['phase'] == 'pending_finalization' and op['reason_code'] == 'pending'
                and op['human_review_state'] == 'pending' and op['network'] == 'not_requested'
                and op['model_usage'] == 'not_applicable' and op['python_version'] == e['python_version']
                and op['duckdb_version'] == e['duckdb_version'])
        if metric:
            return a.cr.verify(a, directory, metric, docs, snapshot)
        code, obj = 'execution_mismatch', CALC
        require(e['output_dir'] == str(directory) and e['query_count'] == 5
                and f.encoded(e['worker']) == f.encoded(dict(exitcode=0, reaped=True, terminated=False)))
        code, obj = 'identity_mismatch', 'bindings.json'
        files = check_bindings(b, e)
        require(e['bindings_hash'] == hashes[obj] == f.digest(f.encoded(b)))
        code, obj = 'strategy_mismatch', CALC + '#/strategy_receipt'
        receipt = e['strategy_receipt']
        sid = receipt['run_id']
        f.identifier(sid)
        a.check_receipt(receipt, sid)
        require(sid != directory.name and e['strategy_ref'] == f.relative(a.OUTPUT / sid / 'strategy.json')
                and receipt['bindings_hash'] == e['bindings_hash']
                and f.digest(f.encoded(receipt)) == e['strategy_hash'])
        code, obj = 'result_mismatch', 'result.json'
        f.exact(result, ('buckets', 'row_count'))
        f.exact(result['buckets'], GROUPS)
        require(all(type(v) is int and v >= 0 for v in result['buckets'].values())
                and type(result['row_count']) is type(e['strict_row_count']) is int
                and sum(result['buckets'].values()) == result['row_count'] == e['strict_row_count']
                and f.encoded(result) == f.encoded(e['result']) and hashes[obj] == e['result_hash'])
        code, obj = 'claim_mismatch', CALC + '#/claims'
        a.check_claims(a.ValidatedClaims(e['claims']))
        code, obj = 'profile_mismatch', CALC + '#/reconciliation'
        check_profile(b, e, result, files)
        code, obj = 'validation_mismatch', 'validation.json'
        layers = a.validate_s5(a.ExecutionContext(b), a.StrategyReceipt(receipt), a.CalculationEvidence(e),
                               retained_result=snapshot['result.json']).value
        for name, layer in layers.items():
            if layer['state'] != 'pass':
                return reject(name + '_mismatch', CALC + ' → ' + name)
        require(layers == docs[obj] == e['validation'])
        code, obj = 'report_mismatch', 'report.md'
        require(snapshot[obj] == render(directory, e))
        message = describe(directory, bucket, b, result)
    except PlanConflict as conflict:
        return reject(*conflict.args)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError,
            f.BoundaryError, profile.BoundaryError):
        return reject(code, obj, 'invalid_target' if code == 'wrong_target' else 'unverified')
    ui.emit(message)
    return 0
