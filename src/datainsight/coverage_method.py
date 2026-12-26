"""Closed B1 planning definitions. No execution adapter or access to raw data."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

VERSION = 'v1'
QUESTION = 'configs/pv-buy-coverage-question-v1.json'
SPEC = dict(schema_version='1.0', question_id='pv-buy-coverage', question_version=VERSION,
            intent='pv_buy_identifier_coverage', requested_unit='identifier')
METHOD = 'M-PV-BUY-ID-COVERAGE'
PLAN = 'P-PV-BUY-ID-COVERAGE'
RULES = 'R-PV-BUY-ID-COVERAGE'
SOURCE = 'src/datainsight/coverage_method.py'
LIMITS = ['共现只说明同一标识在全文件出现过两种代码，不证明先后、同商品、同会话或转化。',
          '标识不等于自然人，行为代码不能确认支付或成交。时间单位、时区未知。',
          '画像只核对边际统计，不能证明交集或各代码缺标识数。缺标识行无法关联到已知标识。',
          '仅供 S3 方案与口径审核，未授权执行、清洗、业务采纳或发布。']


def digest(value):
    raw = (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False) + '\n').encode()
    return hashlib.sha256(raw).hexdigest()


def rules():
    return dict(ruleset_id=RULES, ruleset_version=VERSION,
                ruleset_hash=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())


def registry():
    return dict(registry_id='coverage-planning-only', registry_version=VERSION,
                registry_hash=rules()['ruleset_hash'], method_ids=[METHOD])


def evaluate(snapshot, fail):
    """Called only after the original profile reader verifies all versioned evidence."""
    from . import profile_templates as templates
    identity = snapshot['profile_identity']
    path = identity['profile_ref']
    files = {item['path']: item['sha256'] for item in snapshot['input_manifest']['files']}
    checks = []

    def add(premise, evidence):
        checks.append(dict(rule_id=METHOD, rule_version=VERSION, premise=premise,
                           state='met', evidence=evidence))

    add('五列读取契约 1.0', dict(ref='configs/w1b-read-contract-v1.json',
                          sha256=snapshot['read_contract_sha256']))
    for index, name in ((0, 'user_id'), (3, 'behaviour')):
        if snapshot['reading_schema'][index] != dict(name=name, type='VARCHAR'):
            fail('reading_schema')
        add(name + ' 文本列', dict(ref=path + '#/reading_schema/' + str(index), sha256=files[path]))

    refs = snapshot['metric_refs']
    for key in ('summary', 'columns', 'behaviours'):
        ref = refs[key]
        template = templates.ProfileTemplateId(key)
        if ref['result_sha256'] != files[ref['result_ref']]:
            fail('result_hash_or_values_mismatch')
        add(key + ' 同版画像结果', dict(evidence_ref=ref['evidence_ref'],
            evidence_sha256=files[ref['evidence_ref']], result_ref=ref['result_ref'],
            result_sha256=ref['result_sha256'], template_sha256=templates.template_hash(template),
            dataset_version=snapshot['dataset_version']))
    total = refs['summary']['values'][0]['row_count']
    columns = {v['column_name']: v for v in refs['columns']['values']}
    for name in ('user_id', 'behaviour'):
        column = columns[name]
        present = total - column['null_count']
        if present < 0 or not (int(present > 0) <= column['cardinality'] <= present):
            fail('coverage_column_conflict', object=name + ' 空值、基数与全文件记录数')
    groups = refs['behaviours']['values'][0]
    if sum(groups.values()) != total or groups['missing'] != columns['behaviour']['null_count']:
        fail('coverage_behaviour_conflict')
    return dict(request_state='valid', capability='supported', prerequisite_checks=checks,
                eligible_method_ids=[METHOD], quality_observations=[], gaps=[],
                human_decision_state='pending', limitations=LIMITS.copy())


def definition():
    outputs = {}

    def field(key, unit, meaning, **details):
        outputs[key] = dict(unit=unit, meaning=meaning, type='nonnegative_integer', **details)

    field('records', 'record', '全文件原始记录条数')
    field('identified', 'record', '有标识记录条数')
    field('unidentified', 'record', '缺标识记录条数')
    field('universe', 'identifier', '全文件不同非空 user_id 个数 U，含只有其他行为或行为为空的标识')
    for code in ('pv', 'buy'):
        field(code + '_records', 'record', code + ' 全部记录条数，含缺标识记录')
        field(code + '_missing', 'record', code + ' 中缺标识的记录条数')
        field(code + '_ids', 'identifier', code + ' 覆盖的不同非空标识个数')
        outputs[code + '_rate'] = dict(unit='percent', meaning=code + ' 标识覆盖率',
            numerator=code + '_ids', denominator='universe',
            type=dict(numerator='integer', denominator='integer', percent='decimal_string_or_null'))
    for key, meaning in [('both', '两者都有'), ('pv_only', '仅 pv'), ('buy_only', '仅 buy'),
                         ('neither', '两者都没有')]:
        field(key, 'identifier', meaning + ' 的标识个数')
    return dict(scope='全文件，不筛行。保留全部重复记录，不补标识。', contract='1.0',
        fields=['user_id', 'behaviour'], codes=['pv', 'buy'],
        matching='两列按原文精确匹配，保留大小写、前导零和空格，空字段和引号内空串读为 NULL。',
        missing='缺标识行计入相应记录数，不参与标识去重或分组。NULL、NA 字面文本仍是标识。',
        partition='按 U 中每个标识是否出现 pv 和 buy 互斥分组，四组合计等于 U，零组保留。“仅”允许其他行为。',
        margins={'pv_ids': ['both', 'pv_only'], 'buy_ids': ['both', 'buy_only']},
        percentage='覆盖数除以 U 再乘 100，保留精确分子和分母。U 为零时不适用，percent 为空。U 非零且覆盖数为零才记 0.00%。',
        rounding='ROUND_HALF_UP', decimal_places=2, outputs=outputs, limitations=LIMITS.copy())


def candidate(context):
    metric = definition()
    method = dict(method_id=METHOD, method_version=VERSION, rule_version=VERSION,
                  metric_definition_hash=digest(metric), execution_allowed=False)
    return dict(**method, method_hash=digest(method), plan_id=PLAN, plan_version=VERSION,
                question_ref=QUESTION, required_fields=metric['fields'], grain='distinct_non_null_identifier',
                prerequisites=deepcopy(context['prerequisite_checks']),
                satisfied_evidence=deepcopy(context['evidence_refs']), unmet_conditions=[],
                metric_definition=metric, metric_definition_version=VERSION,
                expected_output_schema={k:v['type'] for k,v in metric['outputs'].items()},
                limitations=LIMITS.copy())


def guidance(plan):
    return dict(plan_id=plan['plan_id'], plan_version=plan['plan_version'], method_id=METHOD,
                metric_definition_hash=plan['metric_definition_hash'],
                definition_ref='candidate-plans.json#/candidates/0/metric_definition',
                hash_ref='candidate-plans.json#/candidates/0/metric_definition_hash',
                message='请核对全文件记录条数、不同非空标识数、两种代码的覆盖率和四组共现定义。'
                        '缺标识记录保留，分母为 U。审核只到 S3，不授权执行。',
                execution_allowed=False)
