# 使用指南与证据核查

当前分析入口依赖指定的数据文件、历史画像和审核记录。公开仓库未包含该数据文件及历史运行包，仅安装依赖无法复现分析。无需运行程序即可阅读[报告复核案例](counts.md)和[异常排查案例](failure.md)。

## 本地运行条件

- **环境**　Windows，本地可导入 `datainsight`。计算进程检查 Python 3.12.9 和 DuckDB 1.4.1。
- **文件权限**　需要读取指定位置的 `UserBehavior.csv` 及上游证据，并能在运行根目录下创建新的直接子目录。
- **问题范围**　`configs/w2a-question-v1.json` 指定分析意图 `behaviour_record_counts`，统计单位为原始记录（`raw_record`）。当前入口仅支持全文件行为记录计数。

### 五列读取契约

`configs/w1b-read-contract-v1.json`（版本 1.0）规定输入为无表头的 UTF-8 CSV，以逗号分隔，双引号用于引用和转义。五列依次为 `user_id`、`goods_id`、`category_id`、`behaviour`、`timestamp`，均按 `VARCHAR` 读取。

空串（包括带引号的空串）读作 `NULL`。程序不推断类型、不跳过错误、不补齐短行。时间戳的单位、时区和数据覆盖日期尚未确认。

## 命令行入口与输入依赖

表中模块名用于 `python -m`，子命令省略了参数。各入口对历史文件有固定引用。新生成的画像、诊断或审核记录不会自动成为后续命令的输入。

|模块|子命令|输入依据|程序行为|
|---|---|---|---|
|`datainsight`|`inspect`、`profile`、`replay`|指定来源或已有模板证据|检查来源、生成画像或复核模板结果|
|`datainsight.feasibility`|`diagnose`|指定历史画像、验收依据及问题文件|检查分析前提，生成诊断|
|`datainsight.feasibility`|`decide`|指定的诊断文件|记录人工决定|
|`datainsight.planning`|`candidates`|固定的历史诊断及接受记录|生成候选方案和预期输出结构|
|`datainsight.planning`|`review`|指定的方案集|核对方案及口径，记录审核决定|
|`datainsight.analysis`|`strategy`|固定的历史方案审核记录|核验已批准的方案，记录保留策略|
|`datainsight.analysis`|`execute`|策略文件、上游证据及指定来源|执行固定 SQL，与画像对账，校验并生成报告草稿|

### 诊断成功与执行资格

`diagnose` 退出码为 0 只表示诊断完成。还需查看 `capability` 和 `eligible_method_ids`。例如，合成验证中的严格漏斗问题缺少已确认的主体、事件、时间顺序和关联定义，诊断返回 `unsupported`，可选方法为空。尝试接受该诊断会返回 `accept_prerequisites_unmet`，退出码为 2。当前执行入口仍限于行为记录计数。

### 人工决定

1. **诊断处置。** 根据数据条件接受诊断、要求补充数据、拒绝或取消。
2. **方法与口径。** 核对方案编号、版本和指标定义摘要，明确确认完整统计口径。当前执行入口要求唯一方案 `P-BEHAVIOUR-RECORDS` 对应已注册方法 `M-BEHAVIOUR-RECORDS`。方案中的输出结构不含计算结果。
3. **记录保留。** 单独决定保留全部记录、拒绝或取消。只有 `preserve_all` 允许进入计算。

## 策略目录与执行目录

`strategy` 将决定写入策略目录的 `strategy.json`，并在 `bindings.json` 中记录输入版本和上游依据。策略目录的成功终态只说明决定已记录，还需核对决定的内容。

`execute` 通过 `--strategy` 引用上述策略文件，通过 `--output-dir` 指定尚不存在的执行目录。两个目录各有独立的 `final-status.json`。核实报告时使用执行目录中的终态及证据。

## 从成功提示核实一次计数

以下为合成 A1 在隔离环境中的核查路径。测试使用合成的上游审核材料，分别运行画像统计和执行查询。公开仓库不具备真实运行所需的历史输入。

1. 确认终端显示 `phase=execute`、`status=success`、`reason_code=ok`，进程退出码为 0。按 `record` 打开本次执行目录的 `final-status.json`，核实下列六份证据。
2. 在 `calculation-evidence.json` 中核对 `reconciliation`。程序先比较画像与执行前后的文件指纹和字节数，再核对读取契约、固定模板及指标定义。只有依据一致时才比较总数和各组计数。
3. 合成 A1 使用 LF 换行，共 150 字节。按 `profile_ref` 查找画像同目录的 `summary-result.json` 和 `behaviours-result.json`，对照执行目录的 `result.json`。两侧均为 10 条，按 `pv`、`fav`、`cart`、`buy`、`missing`、`other` 的顺序分别为 2、1、1、2、1、3 条。核实报告中的 `buy` 为 2 条，再独立审阅解释范围。

新执行在对账不一致时停止，不生成成功报告。旧证据若没有 `reconciliation`，仅能按当时留存的证据复核，不能推断曾通过这项检查。

## 执行证据核查

先核对执行目录的 `final-status.json`。确认 `run_id` 与目录名一致、`schema_version=1.0`、完成时间有效，并核实 `command=execute`、`status=success`、`exit_status=0` 和 `human_review_state=pending`。检查 `required_hashes` 恰好列出以下六份文件，逐份重算 SHA-256 并与清单比对。

|文件|核查内容|
|---|---|
|`operation.json`|命令类型、运行环境和操作阶段。pending_finalization 表示尚待正式终态确认|
|`bindings.json`|数据版本、问题、读取契约、方法和上游文件摘要|
|`report.md`|草稿中的分组名称和记录数|
|`result.json`|各组计数，例如 `buckets.buy` 应与草稿中的 `buy` 条数一致|
|`calculation-evidence.json`|分组查询 `sql.behaviours`、参数、计算前后文件摘要及策略引用|
|`validation.json`|三层校验状态及证据引用，应与计算证据内的校验记录一致|

### 三层校验与独立审阅

三层校验的 `state` 均应为 `pass`。

- `execution` 检查执行环境、输入版本、读取结构、结果覆盖范围及证据一致性。
- `metric` 检查指标定义及摘要、保留策略、固定 SQL 及摘要、参数和读取契约。
- `boundary` 检查报告声明是否限于六组记录计数，以及数值和计算依据的引用是否符合规定。

生成草稿时，`pending` 表示尚待人工审阅。审阅者需对照原问题，判断数据范围、重复记录和行为代码的含义能否支持报告结论。审阅意见与限制另行记录，保留草稿生成时的状态。技术校验通过不代表人工采纳或允许发布。

[返回首页](../README.md)
