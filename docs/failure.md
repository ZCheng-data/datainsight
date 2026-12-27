# 异常排查：从终端诊断确认停止位置

## 合成会话先查哪一步

按[指南](guide.md)保存分析引用。`session status` 返回待办、决定和已有尝试。执行错误先看 `reason` 与 `impact`，若为 `run_failed` 再看 `failure.reason`。不要把能打开的草稿当作成功终态。

|可见提示|下一步|
|---|---|
|`cancelled`、`wrong_stage`|本次未提交。按引用查 `next`，从待办继续。若已明确拒绝且显示 `stopped`，保留记录，另建分析。|
|`count_not_authorized`、`count_permission_changed`、`coverage_run_not_authorized`|停止执行，等待对应许可。不得自行改配置或借用演练许可。|
|`source_version_changed`、`worker_source_version_changed`、`source_changed_during_execution`|原决定仅适用于旧字节。保留现场，用获准的新版本另建分析并重新完成四次决定。|
|`already_completed`、`navigation_interrupted`|先用 `status` 找成功记录，再按引用 `review`。不要重复执行。|
|`wrong_target`、`not_checked`|核对参数。只用原执行目录和合法组名，策略目录不能代替执行包。|
|`basis_changed`、`run_navigation_conflict` 或上游不可核实|停止推进，保存原件。若持有原始完整执行包及其绝对路径，可在可信程序中按原目录 `verify-report` 独立核查。|
|`unverified`、`missing_terminal`、正文损坏或清单不符|保留现场，不能送审。不要自行补终态、改清单或自动重算。只有核实故障、版本与决定仍有效，且状态明确允许时，才可显式发起新尝试。|

## 旧 analysis 入口

分析命令 `execute` 的退出码区分参数解析、运行失败与执行成功。以下三种情况均在合成环境中通过命令行入口核对。

|退出码|输出流与含义|本次正式终态|
|---|---|---|
|2|标准错误，`invalid_arguments`，参数解析失败|尚未创建执行目录，无终态|
|1|标准错误，运行中止，返回一条主要诊断|仅当 `failure_terminal_persisted=true` 时，按 `record` 查本次失败终态|
|0|标准输出，`status=success`、`reason_code=ok`|核对执行目录的 `final-status.json` 和六份证据，报告仍待人工审阅|

失败时先看 `step` 和 `object`，再比较 `expected` 与 `actual`。`impact` 和 `next_step` 分别说明结果的可用性与下一步核查事项。自动化程序应按 `reason_code` 判断原因。

## 覆盖问题停在哪一步？

以下为合成对照中的实际返回。前两类发生在诊断，主要信息在标准输出。后两类发生在执行前的策略核验，主要信息在标准错误。所列场景均未创建本次目录，没有可送审的新结果。

| 原因码与退出码 | 诊断对象和含义 | 处置 |
|---|---|---|
| `registration_basis_mismatch`，2 | `question_v1` 等固定依据与登记摘要不符 | 保留原件，比对问题、规则和读取契约的来源、版本与检出换行。确认三个文件均按仓库规则使用 LF |
| `coverage_profile_encoding`，2 | `summary-evidence.json` 可解析，但按当前规则重建的字节与原件不同 | 核对画像生成版本及序列化格式。保留原始字节和原清单，交由材料提供方确认兼容性 |
| `coverage_purpose_mismatch`，1 | “覆盖决定用途”显示版本或用途不匹配 | 区分演练与正式决定，核实本次诊断、接受、方案审核及保留策略是否来自同一条链 |
| `coverage_run_not_authorized`，1 | “覆盖 v2 单次运行授权”显示本地已登记，尚未获本次运行授权 | 本次尚未读源。停止执行，核实是否有针对该来源、版本及本次运行的独立授权 |

若对象为“覆盖 v2 登记依据”且返回 `registration_mismatch`，核查方法、固定查询与登记版本是否匹配。若返回 `result_hash_or_values_mismatch`，先检查结果和画像证据中的引用。若 `fingerprints.json` 返回 `invalid_object_keys`，检查生成版本需要哪些字段。即使 JSON 值相同也应保留原件，不要改写证据、更新摘要或借用其他运行的决定。

## 输入版本变化：计算尚未开始

在合成验证中，策略绑定的是 10 行行为日志 A1。测试将第 9 行的行为代码从 `share` 改为 `buy`，形成 A2，并在同一路径执行。程序在创建执行目录后读取整个文件，发现 SHA-256 与绑定值不同，随即停止。本次没有产生计数、三层校验记录或报告。旧报告仅适用于原版本。

以下摘录展示字段含义，两个摘要以版本名代替。实际输出中的摘要均为完整的十六进制值。

```json
{
  "status": "failed",
  "reason_code": "source_version_changed",
  "step": "核对来源版本",
  "object": "输入文件 SHA-256",
  "expected": "A1 的绑定摘要",
  "actual": "A2 的实测摘要",
  "failure_terminal_persisted": true,
  "record": "final-status.json"
}
```

1. 确认终端中的 `directory` 显示已创建本次目录。若 `record` 为 `final-status.json`，只需打开本次 `--output-dir` 下的该文件，核对失败步骤、两侧摘要和 `exit_status=1`。
2. 核对策略要求的版本及来源。诊断中的实测值来自失败时的读取。事后重算只反映当前文件。第 9 行的改动来自测试设定，程序无法仅凭摘要确定差异行、修改人或原因。
3. 保留现场。继续使用 A1 前须核实恢复来源和全部绑定，并使用新的执行目录。采用 A2 则需重新建立画像、诊断、方法审核和保留策略。当前入口依赖指定历史证据，不会自动换源、改写摘要或重试。

### 父进程通过后，子进程发现换版

在另一组合成验证中，父进程核对 A1 后，测试在子进程启动前将文件换为 A2。子进程重新读取时返回 `worker_source_version_changed`。诊断给出策略绑定摘要和子进程当时的实测摘要，固定查询尚未开始。核查两个进程读取之间是否发生了文件替换。

## 来源检查、画像与证据复核

`inspect` 使用调用方预建的空目录。来源缺失时为 `missing / file_missing`，空文件为 `unreadable / empty_file`。两者均在标准输出给出诊断并以 2 退出。按 `record` 核对本次检查记录。检查不会生成分析终态。

|入口与原因码|两侧依据|影响|
|---|---|---|
|`inspect` 的 `source_version_changed`|首次与末次检查观测，见 `fingerprints.json`|两次读取间内容变化，不能确认稳定版本|
|`profile` 的 `source_version_changed`|预定版本与首次实测|尚未创建画像目录|
|`profile` 的 `source_changed_during_profile`|画像开始与结束的实测摘要|即使已有统计文件，也不能采用本次画像|
|`replay` 的 `replay_source_changed`|原证据登记版本与复核前实测|尚未创建复核目录|
|`replay` 的 `source_changed_during_replay`|复核前后实测摘要|来源发生变化，复核未通过|
|`replay` 的 `result_digest_mismatch`|登记的结果文件摘要与读取所得摘要|先检查留存结果文件，不能据此判断来源换版|
|`replay` 的 `replay_mismatch`|来源指纹一致，重新计算的结果与留存结果不同|核查模板、登记结果和环境|

画像与复核运行失败时，标准输出给出诊断，退出码为 2。若 `record` 指向 `final-status.json`，可从本次输出目录核实失败原因。若为 `null`，请依据终端信息判断是否已创建目录及能否留存记录。

## 按停止阶段排查

|原因码|可确认的事实|核查重点|
|---|---|---|
|`reading_schema`|画像的五列声明不符合契约。若声明明确缺少 `behaviour`，诊断会列出列名|核对画像声明、列序及类型|
|`strict_csv_parse_failed`|无表头 CSV 严格读取失败|核查列数、分隔符、引号和编码。不能据此断言缺少哪一列或定位到某一行|
|`evidence_missing_or_size`|策略或相关证据缺失或超限|检查策略目录及其独立终态|
|`acceptance_missing`、`acceptance_conflict`、`acceptance_identity_changed`|登记原件缺失、两处内容冲突或摘要不符|核对指定原件的来源和登记摘要，保留冲突副本|
|`profile_version_mismatch`、`profile_scope_mismatch`|输入版本、字节数或统计依据不一致，无法比较|核查前后指纹、读取契约及统计模板|
|`profile_total_mismatch`、`profile_bucket_mismatch`|同口径下总数或某一组计数不符|按诊断对象对照画像值与执行值，即使总数一致也须核实各组|

策略或验收依据检查可能在创建执行目录前停止。若终端显示未创建本次目录，请直接使用终端诊断。不要将同名旧目录中的文件认作本次证据。

## 写入中断与失败终态

合成故障注入分别模拟了写入失败、计算进程失败，以及报告和成功终态临时文件写入后超时。最后一种情况下，`execution_deadline` 对应的步骤为“发布正式终态”。目录中可能同时存在报告、待完成的操作记录、`final-status-success.tmp` 和正式的失败终态。

`failure_operation_persisted` 表示操作记录可读取，`failure_terminal_persisted` 表示失败终态已写入。两者均为真时，`failure_evidence_persisted` 才为真。操作记录可能早于故障生成。若正式终态无法写入，`record` 为 `null`，请保留终端诊断。

按[只读核查步骤](guide.md)对超时目录运行 `verify-report`，会得到 `run_failed`、`failure_reason=execution_deadline` 和 `reviewable=false`。若正式终态缺失、不可读或无效，返回 `unverified`。两种情况均须保留现场，不要将临时文件改名或补写终态。

若返回 `hash_mismatch`，请按 `object` 核对对应文件。若返回 `claim_mismatch` 或 `report_mismatch`，即使清单摘要一致，也需排查分组引用或草稿内容。核查拒绝送审不会修改原执行状态。

[返回首页](../README.md)
