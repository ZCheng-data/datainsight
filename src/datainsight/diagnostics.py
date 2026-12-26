"""Public CLI diagnostics. Never interpolate exception text or input paths."""
import argparse
import json
import sys


class Parser(argparse.ArgumentParser):
    review_request = False

    def error(self, message):
        if self.review_request:
            info = dict(status='not_checked', reason_code='invalid_arguments', step='解析参数',
                        object='verify-report 核查参数', package_checked=False,
                        actual='参数缺失或无效，尚未检查执行包',
                        impact='本次核查未完成，无法据此判定原报告有效性',
                        next_step='核对 --run-dir，--bucket 与 --metric 任选其一。可查看 verify-report --help')
            self.exit(2, json.dumps(info, ensure_ascii=False) + '\n')
        self.exit(2, json.dumps(failure('arguments', 'invalid_arguments', False),
                                ensure_ascii=False) + '\n')


# Object, expected, observed, recovery. Only fixed public vocabulary here.
DETAIL = {
    'coverage_run_not_authorized': ('覆盖 v2 单次运行授权', '本次独立运行授权', '本地已登记，尚未获本次运行授权', '保留本次决定，另行确认真实来源访问和本次执行。未启动计算'),
    'coverage_purpose_mismatch': ('覆盖决定用途', '当前用途的独立决定', '版本或用途不匹配', '重新诊断、受理、审核并确认保留策略'),
    'registration_mismatch': ('覆盖 v2 登记依据', '匹配的登记、来源与本次决定', '缺失或不匹配', '停止执行，复核登记摘要和本次决定'),
    'registration_basis_mismatch': ('覆盖 v2 固定依据', '问题、规则和契约均与登记一致', '固定依据摘要不符', '停止执行，核对登记版本及三项文件字节'),
    'diagnosis_or_rules_changed': ('诊断重建', '与本次规则及限制一致', '重建诊断与原记录不同', '按当前版本重新诊断、受理和审核'),
    'coverage_choice_changed': ('人工决定', '命令与留存决定相符', '决定内容或确认信息不一致', '核对本次决定、确认时间与命令记录'),
    'coverage_question_invalid': ('覆盖问题', '指定位置的固定 v1 问题', '问题身份、单位或版本不符', '核对问题路径及五个固定字段'),
    'question_path_not_allowed': ('问题文件', '已知配置位置', '路径不受理', '使用项目 configs 中对应问题的绝对路径'),
    'coverage_profile_source': ('覆盖画像', '原有受理来源', '画像或验收来源不符', '核对本次诊断与登记画像的绑定'),
    'coverage_source_id': ('画像来源', '与读取契约的来源标识相同', '来源标识缺失或不符', '核对该画像项与读取契约的 source_id'),
    'coverage_source_path': ('画像来源', '本次受理的登记来源', '来源路径缺失或不符', '逐项核对三份画像证据的 source_path 与本次登记来源'),
    'coverage_parameters': ('画像查询', '仅一个与声明来源一致的非空路径参数', '查询参数缺失、格式错误或来源不符', '核对该画像项的 parameters 数量、类型及其与 source_path 的一致性'),
    'coverage_profile_missing': ('画像依据', '完整摘要、列统计及行为统计', '必要画像文件或指标缺失', '核对同版画像所列的结果和证据文件'),
    'coverage_template_mismatch': ('画像查询', '已发布的固定模板', '模板内容或摘要不同', '核对对应模板和画像生成版本'),
    'evidence_reference_mismatch': ('画像证据', '同一数据版本与模板身份', '版本、契约或引用不一致', '核对画像与模板证据中的版本和结果引用'),
    'result_hash_or_values_mismatch': ('画像结果', '同版结果与摘要一致', '结果或摘要不同', '核对画像指标、结果文件与证据摘要'),
    'coverage_column_conflict': ('列统计', '非空记录数与基数一致可行', '空值或基数与总量矛盾', '对照 summary 和 columns 中的空值、基数与总量'),
    'coverage_behaviour_conflict': ('行为统计', '六组合计等于总量且缺失数一致', '行为分组与总量或空值矛盾', '对照 behaviours、summary 和 behaviour 列统计'),
    'coverage_stage_changed': ('阶段证据', '与本次终态的文件摘要一致', '必要记录缺失绑定或内容改变', '保留原件，核对本次目录与终态清单'),
    'coverage_profile_encoding': ('覆盖画像文件', '按现行编码可重建原字节', '解析后重建的字节与原件不同', '保留原件，核对画像生成版本及格式'),
    'verification_input_changed': ('上游依据', '本次复核期间字节一致', '同一文件两次读取的内容不同', '保留原件，核对版本及文件变动'),
    'invalid_json': ('材料文件', '有效 JSON', '文件无法解析', '保留原件，核对画像生成版本及格式'),
    'invalid_object_keys': ('材料结构', '当前版本的完整字段', '字段结构不匹配', '保留原件，核对生成版本及格式'),
    'result_structure': ('画像结果', '与指标一致的行结构', '结果行结构不匹配', '保留原件，核对画像生成版本及格式'),
    'coverage_decision_required': ('受理问题', '显式选择覆盖问题的接受记录', '问题和方案入口不匹配', '核对本次覆盖诊断及 --s2-decision'),
    'invalid_stage_path': ('阶段引用', '对应阶段根下的直接子目录', '目录或文件名不符合约定', '核对原运行目录与正式文件名'),
    's2_not_accepted': ('问题决定', '明确接受', '本次没有接受', '核对本次决定，不得用其他决定替代'),
    'candidate_plan_changed': ('候选方案', '与重新生成的定义及前提一致', '方案内容不符', '对照已受理记录、固定定义和前提引用'),
    'metric_confirmation_required': ('口径确认', '批准时明确确认', '未确认统计口径', '先核对方案及指标定义，再决定是否确认'),
    'selected_plan_not_found': ('所选方案', '唯一的编号及版本', '所选方案不存在', '核对本次方案编号和版本'),
    'metric_hash_mismatch': ('指标定义', '本次方案的指标定义摘要', '所选摘要不符', '对照候选方案中的 metric_definition_hash'),
    'profile_io_failed': ('画像文件', '可正常读写', '文件操作未完成', '核对输入及输出的可访问性'),
    'file_missing': ('指定来源文件', '文件存在', '未找到文件', '核对固定来源位置和文件是否齐备'),
    'empty_file': ('指定来源文件', '文件非空', '文件大小为 0 字节', '核实导出是否完整'),
    'metadata_failed': ('来源元数据', '可以读取', '无法获取文件属性', '核查存储可用性和访问权限'),
    'permission_denied': ('指定来源文件', '具有读取权限', '读取被拒绝', '核对来源读取权限'),
    'read_failed': ('指定来源文件', '可以完整读取', '读取中断或无法打开', '核对文件可用性和读取权限'),
    'not_regular_file': ('指定来源文件', '普通文件', '文件类型不符', '核对来源类型'),
    'unsupported_extension': ('来源扩展名', '受支持的文件格式', '扩展名不受支持', '核对固定来源配置'),
    'worker_source_version_changed': ('策略绑定与子进程实测 SHA-256', '策略绑定版本', '子进程读取时已变化', '核实策略版本及两次读取间的文件变动，保留现场'),
    'source_changed_during_profile': ('画像开始与结束的 SHA-256', '开始时观测', '结束时观测', '核查画像期间的来源变动，不得使用残留统计'),
    'replay_source_changed': ('证据登记与复核前实测 SHA-256', '登记版本', '来源已变化', '核对原始证据与指定来源的版本'),
    'source_changed_during_replay': ('复核前后 SHA-256', '复核前观测', '复核后观测', '核查复核期间的文件变动'),
    'result_digest_mismatch': ('结果文件登记与实测 SHA-256', '登记摘要', '文件摘要不符', '核对结果文件与同次模板证据，保留原件'),
    'replay_mismatch': ('模板复核结果', '与登记结果相同', '来源指纹一致但结果不同', '对照登记结果与复核模板，检查计算环境'),
    'evidence_read_failed': ('画像证据文件', '可以读取', '无法读取指定证据', '检查证据文件是否齐全及读取权限'),
    'evidence_size_boundary': ('画像证据文件', '不超过 128 KiB', '超过读取上限', '核查证据大小与来源'),
    'read_contract_load_failed': ('读取契约', '可读取的 JSON', '读取或解析失败', '核查固定契约的完整性与权限'),
    'profile_template_failed': ('画像固定查询', '模板查询完成', '执行失败', '核查输入格式与本地计算环境'),
    'invalid_success_terminal': ('策略终态', '有效成功终态', '终态字段不符', '核对独立策略目录与状态'),
    'strategy_binding_changed': ('策略绑定', '与已审核方案一致', '绑定不符', '核对策略文件和上游依据'),
    'worker_timeout_reaped': ('计算进程', '限时内完成', '超时，已回收', '检查数据规模与资源配置'),
    's5_failed': ('三层校验', '全部通过', '存在未通过项', '核对 validation.json 中的失败层'),
    'coverage_not_authorized': ('合成执行资格', '独立限定的测试授权', '未获得执行资格', '停止执行，S3 仅确认口径'),
    'coverage_partition_mismatch': ('标识分组', '四组合计等于 U 且两侧数量一致', '数量关系不成立', '核对空行为、交集与仅单侧标识'),
    's3_not_approved': ('S3 决定', '明确批准方案与口径', '尚未批准', '核对本次审核记录'),
    'coverage_independent_mismatch': ('独立复算', '逐项一致', '与独立复算不符', '核对标识交集及分代码缺失'),
    'invalid_arguments': ('命令参数', '符合子命令要求', '参数缺失或无效', '查看子命令 --help'),
    'reading_schema': ('画像 reading_schema', '五列按约定顺序声明为 VARCHAR', '列名、顺序或类型不符', '核对画像与读取契约'),
    'strict_csv_parse_failed': ('无表头 CSV', '按五列契约完整读取', '严格读取失败，无法确定列名或行号', '核查字段数、引号、分隔符和编码'),
    'accept_prerequisites_unmet': ('分析前提', '诊断有效且支持执行', '未满足执行条件', '核对 diagnosis.json 中的前提与方法范围'),
    'acceptance_missing': ('验收依据', '存在已登记原件', '两处均缺失', '核实原位置及本地档案是否齐备'),
    'acceptance_conflict': ('验收依据', '两处字节相同', '两份摘要不同', '保留两份材料，核实原件来源'),
    'acceptance_identity_changed': ('验收依据', '符合登记摘要', '摘要不符', '核对受保护原件，禁止改写摘要'),
    'evidence_missing_or_size': ('策略及其终态文件', '存在且大小合规', '缺失或超限', '核查 --strategy 指向的策略目录及其终态'),
    'strategy_source_not_allowed': ('策略引用', '指定策略目录下的 strategy.json', '位置或文件名不符', '核查 --strategy 参数'),
    'preservation_not_approved': ('记录保留策略', 'preserve_all', '未确认保留全部记录', '核实独立保留决定'),
    'source_version_changed': ('输入文件 SHA-256', '绑定版本', '文件摘要变化', '核对来源和策略绑定，确认版本后再决定是否重新执行'),
    'output_exists': ('输出目录', '新目录', '目标已存在', '保留旧目录，核对本次输出位置'),
    'worker_computation_failed': ('计算进程', '固定查询成功', '进程未返回有效结果', '核查输入版本、绑定依据和资源设置'),
    'execution_deadline': ('执行时限', '在限时内完成', '超过时限', '核查耗时与磁盘状态，保留临时文件'),
    'write_failed': ('证据文件', '完整写入', '写入未完成', '检查目录权限、空间及同名文件'),
    'profile_scope_mismatch': ('画像与执行口径', '同一读取契约和固定模板', '依据不同，无法比较', '核对契约、查询与模板摘要'),
    'profile_version_mismatch': ('画像与执行版本', '相同版本及字节数', '版本或长度不同，无法比较', '核对画像指纹与执行前后指纹'),
    'profile_total_mismatch': ('全文件记录数', '画像汇总', '执行计数不同', '核对全文件覆盖范围及汇总依据'),
    'profile_bucket_mismatch': ('行为分组', '画像分组', '执行分组不同', '核对精确匹配、空值和保留策略'),
}

# Only registered boundary codes can cross the CLI boundary.
for codes, detail in (
    ('invalid_read_contract read_contract_mismatch invalid_validated_contract contract_changed contract_reference_mismatch',
     ('五列读取契约', '与固定定义一致', '契约或引用不符', '核对读取契约版本、列序及摘要')),
    ('duckdb_configuration_mismatch duckdb_connection_failed duckdb_version_mismatch',
     ('本地计算环境', '符合固定版本及资源设置', '连接或配置检查失败', '检查 DuckDB 版本和临时目录')),
    ('invalid_profile_source profile_source_mismatch source_outside_policy config_policy_mismatch invalid_mode',
     ('来源配置', '指定来源及读取模式', '与来源限制不符', '核对固定来源与配置')),
    ('output_outside_policy output_parent_missing run_directory_not_empty',
     ('输出目录', '符合目录边界与创建条件', '目录位置或状态不符', '核对输出根目录及命令的目录要求')),
    ('invalid_path_form link_or_reparse_denied noncanonical_target_denied evidence_outside_policy',
     ('文件位置', '受控目录内的规范路径', '不符合路径限制', '检查目录边界和重解析点')),
    ('profile_result_structure profile_result_schema profile_result_type profile_result_invalid '
     'profile_result_row_boundary profile_result_byte_boundary unexpected_computation_status',
     ('画像统计', '符合固定输出结构及限额', '统计结果校验失败', '核查模板和统计结果的结构、类型及大小')),
    ('evidence_parse_failed invalid_evidence_type invalid_evidence_structure invalid_engine_evidence '
     'invalid_evidence_digest duplicate_evidence_key invalid_evidence_parameters',
     ('画像证据结构', '字段与类型符合约定', '证据解析或校验失败', '核查证据格式和完整性')),
    ('unknown_profile_template evidence_identity_mismatch evidence_run_mismatch invalid_result_reference '
     'metric_evidence_reference_mismatch metric_result_reference_mismatch replay_reference_mismatch '
     'fingerprint_reference_mismatch',
     ('模板与证据引用', '与登记信息一致', '引用或身份校验失败', '核对同次运行的模板、版本及文件引用')),
):
    DETAIL.update(dict.fromkeys(codes.split(), detail))

STEPS = {
    'inspect': '检查来源文件', 'replay': '复核画像证据', 'worker_source': '计算子进程核对来源',
    'input_verification': '核验方案依据', 'candidate_evidence': '保存候选依据',
    'arguments': '解析参数', 'preflight': '检查运行条件', 'input_validation': '核查输入依据',
    'strategy': '核验策略与上游决定', 'source': '核对来源版本', 'compute': '执行固定查询',
    'computation': '读取数据并生成画像', 'reconcile': '核对画像与执行结果',
    'write': '写入执行证据', 'validate': '校验结果', 'report': '生成报告',
    'final_status_publication': '发布正式终态', 'reference_verification': '验证引用',
    'computation_evidence': '保存计算依据', 'environment_evidence': '保存环境记录',
    'network_evidence': '保存网络记录', 'command_evidence': '保存命令记录',
}


def failure(step, code, created, **fields):
    obj, expected, actual, next_step = DETAIL.get(code, (
        '本阶段输入或证据', '满足固定约束', '未通过检查', '核对本阶段文件、权限和上游终态'))
    return dict(status='failed', reason_code=code, step=STEPS[step], object=obj,
                expected=expected, actual=actual, impact='本次未成功，任何残留结果或报告均不可用',
                next_step=next_step, directory='已创建本次目录' if created else '未创建本次目录',
                **fields)


def emit(value, *, stderr=False):
    print(json.dumps(value, ensure_ascii=False), file=sys.stderr if stderr else sys.stdout)


def funnel():
    return dict(object='严格漏斗', expected='主体、事件、时间顺序及事件关联定义明确',
                actual='顺序和关联等前提未确认，当前方法不支持',
                impact='仅完成诊断，不能执行漏斗分析', next_step='核实事件定义和关联依据，人工接受不能扩展方法范围')
