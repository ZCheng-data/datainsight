"""Reconstruct the synthetic report solely from the bounded W3 snapshot."""
from pathlib import PurePosixPath, Path
from . import feasibility as f, coverage_method as m, coverage_execution as ce
from . import profile, profile_templates as templates, report_review as rr, diagnostics as ui
from . import coverage_registration as reg

FORMAT = 'coverage-zh-v1'
RULE_HASH = '1b10260098e9ce653b4177e84fdc81d83b6fd39b1bd91bb8aa5f2b5b4ec92c05'
QUESTION_HASH = '43d27d1ac7da19126ae9e2261582b7037bbfa03c07d843cc53e2993b139fc915'
PROFILE = dict(records='summary', identified='columns', unidentified='columns',
               universe='columns', pv_records='behaviours', buy_records='behaviours')


def format_for(b):
    return reg.FORMAT if b['plan'].get('method_version')=='v2' else FORMAT


class Conflict(ValueError):
    pass


def require(ok, reason='coverage_identity_mismatch'):
    if not ok:
        raise Conflict(reason)


def same(x, y, reason):
    require(f.encoded(x) == f.encoded(y), reason)


def claims(result):
    values = {}
    for k, spec in ce.METRICS.items():
        columns = [spec['numerator'], spec['denominator']] if k.endswith('_rate') else [k]
        refs = ['calculation-evidence.json#/reconciliation/profile/'+PROFILE[c]
                if c in PROFILE else 'calculation-evidence.json#/independent/'+c for c in columns]
        values[k] = dict(metric=k, value=result[k], definition=spec, columns=columns,
                         query='calculation-evidence.json#/queries/main', checks=refs,
                         value_ref='result.json#/'+k, validation='validation.json#/metric')
    return values


def profile_check(a, b, e, files):
    rec = e['reconciliation']
    root = PurePosixPath(b['profile_ref'])
    source = Path(b['source_path'])
    v2 = format_for(b)==reg.FORMAT
    if v2:
        require(source.is_absolute() and str(source)==b['source_path'] and '..' not in source.parts
                and source.suffix=='.csv' and root.name=='profile.json' and str(root)==b['profile_ref']
                and root.parts[:2]==('outputs','W1-B') and not root.is_absolute()
                and b['read_contract_hash']==reg.SPEC['contract_v1'], 'coverage_profile_mismatch')
    else:
        require(source.parent == a.ROOT/'tests/fixtures/b1' and source.suffix == '.csv'
                and str(source) == b['source_path'] and root == PurePosixPath('b1/sources')/source.stem/('b1-'+source.stem)/'profile.json')
    require(set(b['profile_queries']) == set(rec['profile']) == {'summary','columns','behaviours'})
    fp = rec['fingerprints']
    require(fp['consistent'] is True and files[str(root.with_name('fingerprints.json'))] == f.digest(f.encoded(fp)))
    for phase in ('before','after'):
        observed = e[phase]
        require(fp[phase]['sha256'] == observed['sha256'] == b['dataset_version']
                and type(observed['bytes_read']) is int and observed['bytes_read'] > 0
                and observed['bytes_read'] == fp[phase]['bytes_read'] == fp['before']['bytes_read'])
        for field in ('started_at','ended_at'):
            f.timestamp(observed[field])
    refs = {}
    for key, query in b['profile_queries'].items():
        rows = rec['profile'][key]
        if v2:
            require(query['run_id']==root.parent.name and query['evidence_id']==root.parent.name+':'+key
                    and query['read_config_ref']==f.relative(f.CONTRACT)
                    and query['template_version']==query['read_config_version']==query['metric_definition_version']=='1.0',
                    'coverage_profile_mismatch')
        f.result_check(key, rows)
        template = templates.ProfileTemplateId(key)
        ev, res = (str(root.with_name(key+'-'+suffix+'.json')) for suffix in ('evidence','result'))
        require(query['source_id'] == 'textbook_userbehavior' and query['source_path'] == str(source)
                and query['parameters'] == [str(source)] and query['dataset_version'] == b['dataset_version']
                and query['read_config_sha256'] == b['read_contract_hash']
                and query['template_id'] == key and query['template_sha256'] == templates.template_hash(template)
                and query['sql'] == templates.build_template(template) and query['status'] == 'success'
                and query['result_ref'] == key+'-result.json'
                and files[ev] == f.digest(f.encoded(query))
                and files[res] == query['result_sha256'] == f.digest(f.encoded(rows)), 'coverage_profile_mismatch')
        refs[key] = dict(evidence_ref=ev, result_ref=res, result_sha256=files[res], values=rows)
    snapshot = dict(profile_identity=dict(profile_ref=str(root)), dataset_version=b['dataset_version'],
                    input_manifest=dict(files=b['files']), metric_refs=refs, read_contract_sha256=b['read_contract_hash'],
                    reading_schema=[dict(name=c,type='VARCHAR') for c in profile.COLUMNS])
    checks = m.evaluate(snapshot, f.fail)['prerequisite_checks']
    method = reg if v2 else m
    same(b['plan'], method.candidate(dict(prerequisite_checks=checks, evidence_refs=[v['evidence'] for v in checks])),
         'coverage_definition_mismatch')
    cols = refs['columns']['values'][0]
    groups = refs['behaviours']['values'][0]
    total = refs['summary']['values'][0]['row_count']
    return dict(records=total, identified=total-cols['null_count'], unidentified=cols['null_count'],
                universe=cols['cardinality'], pv_records=groups['pv'], buy_records=groups['buy'])


def identity(a, b, e, directory):
    r = b['review']
    v2 = format_for(b)==reg.FORMAT
    version = 'v2' if v2 else 'v1'
    if v2:
        require(reg.trusted(), 'registration_mismatch')
    files = {}
    for item in b['files']:
        name = item['path']
        ref = PurePosixPath(name)
        require(not ref.is_absolute() and '..' not in ref.parts and str(ref)==name
                and ':' not in name and '\\' not in name and name not in files)
        f.hash_value(item['sha256'])
        files[name] = item['sha256']
    f.hash_value(b['dataset_version'])
    f.identifier(r['actor'])
    f.timestamp(r['confirmed_at'])
    require(r['decision']=='approve' and r['confirm_metric_definition'] is True
            and r['acceptance_scope']=='S3_plan_and_metric_only' and r['selected_plan_id']==m.PLAN
            and r['metric_definition_hash']==(reg.SPEC['metric'] if v2 else m.digest(m.definition()))
            and r['selected_plan_version']==r['metric_definition_version']==version
            and r['dataset_version']==b['dataset_version'] and b['schema_version']==r['schema_version']=='1.0'
            and b['s3_hash']==f.digest(f.encoded(r))==files[b['s3_ref']]
            and b['s3_ref']=='outputs/W2-B1/'+r['run_id']+'/s3-review.json'
            and r['registry_identity']==(reg.identity() if v2 else dict(id='coverage-planning-only',version='v1',hash=RULE_HASH))
            and r['diagnostic_rules_identity']==dict(id=m.RULES,version='v1',hash=RULE_HASH)
            and r['question_identity']==dict(ref=m.QUESTION,hash=QUESTION_HASH,version='v1')
            and files[m.SOURCE]==RULE_HASH and files[m.QUESTION]==QUESTION_HASH
            and b['read_contract_hash']==files['configs/w1b-read-contract-v1.json'] in rr.CONTRACT
            and b['read_contract_canonical']==profile.validate_read_contract(profile.ReadContract(profile.EXPECTED)).canonical_json)
    for key, stage, file in [('diagnosis','W2-A','diagnosis.json'),('s2_receipt','W2-A','decision.json'),
                             ('plan_set','W2-B1','candidate-plans.json'),('s3','W2-B1','s3-review.json')]:
        obj = b if key=='s3' else r
        ref = PurePosixPath(obj[key+'_ref'])
        f.identifier(ref.parent.name)
        require(ref.parts==('outputs',stage,ref.parent.name,file) and files[str(ref)]==obj[key+'_hash']
                and str(ref.with_name('final-status.json')) in files)
    if v2:
        require(reg.manifest(a,b,files), 'coverage_manifest_mismatch')
    else:
        upstream = dict(schema_version='1.0',files=b['files'][:32])
        require(len(files)==47 and files[str(ref.with_name('input-manifest.json'))]==r['input_manifest_hash']
                and f.digest(f.encoded(upstream))==r['input_manifest_hash'])
    s = e['strategy_receipt']
    sid = s['run_id']
    f.identifier(sid)
    a.check_receipt(s, sid, rehearsal=v2)
    require(sid != directory.name and e['strategy_ref']=='outputs/W3/'+sid+'/strategy.json'
            and s['bindings_hash']==e['bindings_hash']==f.digest(f.encoded(b))
            and e['strategy_hash']==f.digest(f.encoded(s)), 'coverage_strategy_mismatch')
    return files


def check(a, directory, b, e, result):
    files = identity(a,b,e,directory)
    margins = profile_check(a,b,e,files)
    require(e['plan_hash']==f.digest(f.encoded(b['plan'])) and e['read_contract_hash']==b['read_contract_hash']
            and e['status']=='success' and e['report_format']==format_for(b) and e['output_dir']==str(directory)
            and e['dataset_version']==b['dataset_version'] and e['deadline_seconds']==180
            and e['python_version']=='3.12.9' and e['duckdb_version']=='1.4.1'
            and type(e['query_count']) is int and e['query_count']==3
            and e['configuration']==a.expected_configuration(), 'coverage_execution_mismatch')
    same(e['worker'], dict(exitcode=0,reaped=True,terminated=False), 'coverage_worker_mismatch')
    same(e['queries'], ce.queries(b['source_path']), 'coverage_query_mismatch')
    f.exact(result, ce.METRICS)
    f.exact(e['independent'], ce.CHECKS)
    require(all(type(result[k]) is int and result[k]>=0 for k in ce.COLUMNS)
            and all(type(v) is int and v>=0 for v in e['independent'].values()), 'coverage_type_mismatch')
    require(all(result[k]==v for k,v in margins.items()), 'coverage_profile_mismatch')
    u = result['universe']
    require(sum(result[k] for k in ('both','pv_only','buy_only','neither'))==u
            and result['pv_missing']+result['buy_missing']<=result['unidentified']
            and result['pv_records']+result['buy_records']-result['pv_missing']-result['buy_missing']<=result['identified'],
            'coverage_partition_mismatch')
    for code in ('pv','buy'):
        n = result[code+'_ids']
        known = result[code+'_records']-result[code+'_missing']
        require(n==result['both']+result[code+'_only'] and int(known>0)<=n<=known, 'coverage_partition_mismatch')
        same(result[code+'_rate'], ce.rate(n,u), 'coverage_rate_mismatch')
    same(e['independent'], {k:result[k] for k in ce.CHECKS}, 'coverage_independent_mismatch')
    same(e['reconciliation']['independent_delta'], dict.fromkeys(ce.CHECKS,0), 'coverage_independent_mismatch')
    same(e['result'], result, 'coverage_result_mismatch')
    require(e['result_hash']==f.digest(f.encoded(result)), 'coverage_result_mismatch')
    same(e['claims'], claims(result), 'coverage_claim_mismatch')
    return dict(execution=dict(state='pass',queries=3), metric=dict(state='pass',profile=margins,
                independent=ce.CHECKS,partition=u), boundary=dict(state='pass',scope='synthetic_pending'))


def display(rate):
    n,d,p = (rate[k] for k in ('numerator','denominator','percent'))
    note = '（分子非零，百分比舍入为零）' if n and p=='0.00' else ''
    return f"{n}/{d}，" + (p+'%' if d else '不适用') + note


def render(directory, e):
    r = e['result']
    definition = reg.definition() if e['report_format']==reg.FORMAT else m.definition()
    lines = ['# pv 与 buy 标识覆盖及共现｜合成技术复核稿',
             '仅限合成验证，人工解释待确认。须先核查正式终态和完整执行包。运行标识 '+rr.tag(directory),
             definition['scope']+definition['matching']+definition['missing'],
             f"原始记录 {r['records']} 条，有标识 {r['identified']} 条，缺标识 {r['unidentified']} 条。"
             f"全文件不同非空标识 U 为 {r['universe']} 个，含只有其他或空行为的标识。",
             '## 两种代码各覆盖多少标识？',
             '|代码|全部记录（条）|缺标识（条）|覆盖标识（个）|覆盖数 / U 与百分比|',
             '|---|---:|---:|---:|---:|']
    if e['report_format']==reg.FORMAT:
        lines.insert(1, reg.NOTICE+' '+reg.FORMAT+'。'+definition['percentage'])
    for c in ('pv','buy'):
        lines.append(f"|{c}|{r[c+'_records']}|{r[c+'_missing']}|{r[c+'_ids']}|{display(r[c+'_rate'])}|")
    lines.extend(['', '百分比按 ROUND_HALF_UP 保留两位小数。', '## 已知标识中有多少共现？',
                  f"共有 {r['both']} 个，仅 pv {r['pv_only']} 个，仅 buy {r['buy_only']} 个，"
                  f"均无 {r['neither']} 个。"+definition['partition'],
                  '交集只反映已识别记录，即使为零也无法判断缺标识记录之间的关联。',
                  *m.LIMITS[:3], '## 如何复核',
                  '计算时用独立集合查询复算覆盖与四组，并另数各代码缺标识行。画像只核对总量、标识缺失、U 和代码记录数。',
                  '运行 `python -B -m datainsight.analysis verify-report --run-dir "<执行目录绝对路径>" --metric both`。'
                  '仅当 reviewable=true 且运行标识相符时可送人工复核。核查不重读来源。',
                  '下列键对应 result.json 和 calculation-evidence.json 的 /claims 同名项。'
                  '定义见 bindings.json 的 /plan/metric_definition，校验见 validation.json。',
                  *[f"- {k} — {v['meaning']}" for k,v in ce.METRICS.items()], 'human_review_state=pending'])
    return ('\n'.join(lines)+'\n').encode()


def verify(a, directory, metric, docs, raw):
    e, b, r = docs[rr.CALC], docs['bindings.json'], docs['result.json']
    try:
        require(raw['result.json']==f.encoded(r) and raw['bindings.json']==f.encoded(b))
        layers = check(a,directory,b,e,r)
        for obj in (docs['validation.json'], e['validation']):
            same(obj,layers,'coverage_validation_mismatch')
        require(raw['report.md']==render(directory,e),'coverage_report_mismatch')
    except Conflict as conflict:
        return rr.reject(conflict.args[0], '覆盖报告 '+conflict.args[0])
    except (KeyError, ValueError, TypeError, AttributeError, f.BoundaryError):
        return rr.reject('coverage_structure_mismatch','覆盖方案、策略及计算证据')
    claim = e['claims'][metric]
    ui.emit(dict(status='success', reason_code='ok', reviewable=True, human_review_state='pending',
                 run_tag=rr.tag(directory), method=m.METHOD, dataset_version=b['dataset_version'],
                 report_format=e['report_format'], method_version=b['plan']['method_version'],
                 registration=b['review']['registry_identity'], metric_hash=b['plan']['metric_definition_hash'],
                 scope='仅供合成技术复核，人工解释待确认。计算时独立复算覆盖、四组和分代码缺失。'
                       '本次只核对终态与六文件，未重读来源，不能认证来源或排除整包协同改写。',
                 condition=m.definition()['matching']+m.definition()['missing']+m.definition()['partition'],
                 unit=claim['definition']['unit'], claim_ref=rr.CALC+'#/claims/'+metric,
                 display=display(r[metric]) if metric.endswith('_rate') else str(r[metric]), **claim))
    return 0
