# 使用指南与证据核查

从[合成案例](counts.md)可以直接复算记录数和标识交集。已有执行包可在原位置只读核查。遇到拒绝或残留文件时参见[异常排查](failure.md)。

## 从 A1 到第一份计数草稿

使用 Windows PowerShell、已有 Python 3.12.9 和 DuckDB 1.4.1，保持断言开启。每条命令单独执行，退出非零时先读[停止提示](failure.md)。计数按单线程、256 MiB 引擎限制、180 秒监督预算运行。

在完整、干净的公开副本根启动。若虚拟环境与临时目录位于另一环境根，将第二行换成 `$envRoot = (Resolve-Path '已有环境根').Path`，使用实际路径。临时目录须已存在。下文只用本副本的代码。保持同一目录，勿移动执行包。

```powershell
$codeRoot = (Get-Location).Path
$envRoot = $codeRoot
$python = Join-Path $envRoot '.venv/Scripts/python.exe'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:TEMP = $env:TMP = $env:TMPDIR = Join-Path $envRoot '.cache/tmp'
$env:PYTHONPATH = "$codeRoot\src"
$start = & $python -B -m datainsight.session new A1 count | ConvertFrom-Json
$id = $start.ref
$id
```

保存显示的 32 位引用。换一个 PowerShell 窗口时，在原副本根重做前六行环境设置，用 `$id = Read-Host '分析引用'` 输入保存值，然后用下面的 `status` 找到 `next`。只继续待办步骤。状态查询不读当前 CSV，不能证明来源仍相同。A2 和 X 须分别新建并保存各自引用。

四次交互都会先展示本次依据。检查来源和上一阶段，按下表在 `模拟决定` 提示输入选择，再在 `模拟操作者` 与 `模拟确认时刻` 提示分别输入两项，每项回车。示例为模拟数据。想暂停时在选择处输入 `cancel`。

|命令|核对什么|选择|操作者|带时区的时间|
|---|---|---|---|---|
|recognize|画像中有 10 行，buy 为 2|recognize|sim-reader|2026-01-01T10:00:00+08:00|
|s2|诊断支持本问题，存在可选方法|accept|sim-reader|2026-01-01T10:01:00+08:00|
|s3|方案号、版本、定义摘要及原始记录口径|approve_definition|sim-reader|2026-01-01T10:02:00+08:00|
|strategy|全量保留，重复行也计数|preserve_all|sim-reader|2026-01-01T10:03:00+08:00|

```powershell
& $python -B -m datainsight.session profile $id
& $python -B -m datainsight.session recognize $id
& $python -B -m datainsight.session diagnose $id
& $python -B -m datainsight.session s2 $id
& $python -B -m datainsight.session status $id
& $python -B -m datainsight.session plans $id
& $python -B -m datainsight.session s3 $id
& $python -B -m datainsight.session strategy $id
```

中途查询应显示 `next=plans`。保留后只有显示 `next=execute` 才继续。四次决定不代替执行许可。显式发起一次后，先查状态；若已有成功记录，直接核查。

```powershell
& $python -B -m datainsight.session execute $id
& $python -B -m datainsight.session status $id
$buy = & $python -B -m datainsight.session review $id buy | ConvertFrom-Json
$buy
& $python -B -m datainsight.session review $id pv
$dir = $buy.directory
& $python -B -m datainsight.session verify-report $dir buy
Get-Content -LiteralPath (Join-Path $dir 'report.md') -Encoding UTF8
```

`review` 沿分析引用查包。`verify-report` 使用同一原始执行目录的绝对路径和组名，可在上游不可用时独立核查原位完整包。保存 `directory` 与 `run_id`。核对 `analysis`、`claim_ref`、`value` 和 `reconciliation`，见[逐行复算](counts.md)。`reviewable=true` 表示技术上可交人工复核，`human_review_state` 和 S6 仍为 `pending`。

如需运行会话回归，另开干净副本，先执行环境设置六行，再执行下列命令。它在 `outputs/session-check` 下建立独立副本，含刻意损坏的反例，已有目录时拒绝覆盖。

```powershell
$env:PYTHONPATH = "$codeRoot\src;$codeRoot\tests"
& $python -B -m test_session
```

## 单独运行覆盖合成演练

以下 `coverage-demo` 使用自建的合成材料和演练策略。它与 `session` 的固定问题 `coverage` 分开，后者即使完成选择也须等待正式单次授权。旧 `analysis verify-report` 使用 `--run-dir` 和 `--metric` 或 `--bucket`，仅用于相应旧格式原包。

在 Windows 上准备 Python 3.12.9 和 DuckDB 1.4.1。验证只使用新建的合成材料，包含实际子进程、一次定向超时和预期失败的测试。正常合成计算采用单线程、256 MiB 引擎限制和 180 秒监督预算。不要关闭 Python 断言。

在一份干净的公开文件副本根目录打开 PowerShell。下例假定已有的虚拟环境位于环境根下的 `.venv`，同一环境根下已有可写的 `.cache/tmp`。以当前目录作为环境根是示例布局。独立副本验证使用分开的环境根，此时把第一行改为用 `Resolve-Path` 取得已有环境根的绝对路径。第二行的代码根始终是当前公开副本。

```powershell
$envRoot = (Get-Location).Path
$codeRoot = (Get-Location).Path
$python = Join-Path $envRoot '.venv/Scripts/python.exe'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:TEMP = $env:TMP = $env:TMPDIR = Join-Path $envRoot '.cache/tmp'
$env:PYTHONPATH = "$codeRoot\src;$codeRoot\tests"
& $python -B -m test_coverage_preflight --batch coverage-demo
```

只在 `outputs/coverage-demo` 和 `outputs/_scratch/coverage-demo` 都不存在时运行。再次验证请另用新副本。命令退出 0 后可在前者查看 `launch.json`、`inventory.json`、`exit.json` 和 `run.log`。后者是隔离副本，含本次生成的输入与执行包。这里的合成验收材料、决定和演练策略不赋予普通环境执行资格。

在同一 PowerShell 会话切换到隔离副本，直接核查 A1 及对照。每次命令只读一个执行包。下例与测试中保存的命令参数一致。

```powershell
$demo = Join-Path $codeRoot 'outputs/_scratch/coverage-demo'
Push-Location $demo
try {
    $env:PYTHONPATH = "$demo\src;$demo\tests"
    foreach ($run in 'run_ca','run_cb') {
        $dir = (Resolve-Path "outputs/W3/$run").Path
        & $python -B -m datainsight.analysis verify-report --run-dir $dir --metric both
        & $python -B -m datainsight.analysis verify-report --run-dir $dir --metric buy_rate
    }
} finally {
    Pop-Location
    $env:PYTHONPATH = "$codeRoot\src;$codeRoot\tests"
}
```

也可直接阅读隔离副本 `registration/cli` 中的 `ca_both.json`、`ca_buy_rate.json`、`cb_both.json` 和 `cb_buy_rate.json`。其中 `stdout` 是核查返回的 JSON 字符串。先比对运行标识和 `metric_hash`，再沿 `claim_ref`、`query` 和 `checks` 复核结论。

## 旧入口的本地运行条件

下文为旧画像、诊断、决策、执行和旧包核查说明。需要外部来源和历史认可材料的步骤无法只凭公开文件重建。请勿将会话引用传给旧入口。

- **环境**　Windows，本地可导入 `datainsight`。计算进程检查 Python 3.12.9 和 DuckDB 1.4.1。
- **计数执行**　普通环境生成计数报告需要读取指定位置的 `UserBehavior.csv` 及上游证据，并能在运行根目录下创建新的直接子目录。只读核查仅需读取执行包。
- **问题范围**　`configs/w2a-question-v1.json` 指定分析意图 `behaviour_record_counts`，统计单位为原始记录（`raw_record`）。覆盖问题文件 `configs/pv-buy-coverage-question-v1.json` 以不同标识为统计单位，选择已登记的覆盖方法 v2。问题文件版本与方法版本分别管理。

### 五列读取契约

`configs/w1b-read-contract-v1.json`（版本 1.0）规定输入为无表头的 UTF-8 CSV，以逗号分隔，双引号用于引用和转义。五列依次为 `user_id`、`goods_id`、`category_id`、`behaviour`、`timestamp`，均按 `VARCHAR` 读取。

空串（包括带引号的空串）读作 `NULL`。程序不推断类型、不跳过错误、不补齐短行。时间戳的单位、时区和数据覆盖日期尚未确认。

## 命令行入口与输入依赖

表中模块名用于 `python -m`，子命令省略了参数。普通环境受理依赖指定历史画像、完整五类指标及验收依据，公开文件不含这些材料。新画像不会自动取代固定输入。计数路径引用固定历史决定，覆盖路径须显式传递本次决定。

|模块|子命令|输入依据|程序行为|
|---|---|---|---|
|`datainsight`|`inspect`、`profile`、`replay`|指定来源或已有模板证据|检查来源、生成画像或复核模板结果|
|`datainsight.feasibility`|`diagnose`|指定历史画像、验收依据及问题文件|检查分析前提，生成诊断|
|`datainsight.feasibility`|`decide`|指定的诊断文件|记录人工决定|
|`datainsight.planning`|`candidates`|计数的固定接受记录或覆盖的本次接受记录|生成候选方案和预期输出结构|
|`datainsight.planning`|`review`|指定的方案集|核对方案及口径，记录审核决定|
|`datainsight.analysis`|`strategy`|计数的固定审核记录或覆盖的本次审核记录|核验已批准的方案，记录保留策略|
|`datainsight.analysis`|`execute`|策略文件、上游证据及指定来源|核验资格。符合执行条件的计数查询与画像对账后生成草稿|
|`datainsight.analysis`|`verify-report`|原执行目录、计数组或覆盖指标|核对正式终态与留存证据，返回送审资格及所选数值的依据|

### 诊断成功与执行资格

`diagnose` 退出码为 0 只表示诊断完成。还需查看 `capability` 和 `eligible_method_ids`。例如，合成验证中的严格漏斗问题缺少已确认的主体、事件、时间顺序和关联定义，诊断返回 `unsupported`，可选方法为空。尝试接受该诊断会返回 `accept_prerequisites_unmet`，退出码为 2。普通环境中，具备指定输入、审核和策略的计数路径可进入计算。覆盖 v2 缺少单次授权时，执行在读源前停止。

### 人工决定

1. **诊断处置。** 根据数据条件接受诊断、要求补充数据、拒绝或取消。
2. **方法与口径。** 核对方案编号、版本和指标定义摘要，明确确认完整统计口径。计数要求唯一方案 `P-BEHAVIOUR-RECORDS` 对应已注册方法 `M-BEHAVIOUR-RECORDS`。方案中的输出结构不含计算结果。
3. **记录保留。** 单独决定保留全部记录、拒绝或取消。`preserve_all` 表示确认保留全部记录。执行资格另行检查。

### 串联一次覆盖决定

以下说明普通环境的引用关系。每步用 `--output-dir` 指向新的阶段目录，输入引用使用绝对路径。人工决定要提供 `--actor` 和 `--confirmed-at`。参考合成核查记录时不要套用演练决定。

1. `diagnose --question` 指向覆盖问题文件。核对可选方法后，以 `decide --diagnosis` 引用本次 `diagnosis.json`，明确接受时用 `--decision accept`。
2. `candidates --s2-decision` 指向刚生成的 `decision.json`。核对唯一方案 `P-PV-BUY-ID-COVERAGE` 及方法 `M-PV-BUY-ID-COVERAGE`。用 `review --plan-set` 引用 `candidate-plans.json`。批准需 `--decision approve`，按该方案填写 `--selected-plan-id`、`--selected-plan-version` 和 `--metric-definition-hash`，确认定义后使用 `--confirm-metric-definition`。
3. `strategy --s3-review` 引用本次 `s3-review.json`。确认全部保留时使用 `--decision preserve_all`。即使来源相同，也不能混用不同决定的材料。

## 策略目录与执行目录

`strategy` 将决定写入策略目录的 `strategy.json`，并在 `bindings.json` 中记录输入版本和上游依据。策略目录的成功终态只说明决定已记录，还需核对决定的内容。

`execute` 通过 `--strategy` 引用上述策略文件，通过 `--output-dir` 指定尚不存在的执行目录。两个目录各有独立的 `final-status.json`。核实报告时使用执行目录中的终态及证据。

## 从草稿判断能否送审

打开 `report.md`，记下运行标识。在项目环境中将占位符换成 `outputs/W3` 下本次执行目录的绝对路径。不要指定策略目录、文件或复制到别处的包。

```text
python -B -m datainsight.analysis verify-report --run-dir "<执行目录>" --bucket buy
```

计数报告每次用 `--bucket` 查一个组，可选 `pv`、`fav`、`cart`、`buy`、`missing`、`other`。覆盖报告改用 `--metric` 选择一个指标，例如 `both` 或 `buy_rate`。两个选择器互斥。返回一行 JSON。

- **可送审**　退出码 0，标准输出为 `status=success`、`reviewable=true`。对照 `run_tag` 与草稿标识，确认一致后计数看 `count`、`rule` 和 `row_count`，覆盖看 `metric`、`value` 和 `definition`。人工状态仍为 `pending`。
- **执行失败**　退出码 1，标准错误中 `status=failed`、`reason_code=run_failed`。查看 `failure_reason`。例如成功暂存后超时为 `execution_deadline`，即使能打开报告也不可送审。
- **无法核实**　退出码 1，`unverified` 表示终态或文件不可用、内容不符或格式不支持，`invalid_target` 表示目录有误。若提示方案冲突，请对照 `bindings.json` 中的统计粒度、行为列和汇总前提、已满足依据及文件清单，再核对计算证据指向的画像。
- **尚未检查**　退出码 2，`not_checked` 和 `invalid_arguments` 表示参数解析未通过，未读取执行包，无法据此判断原报告有效性。核对 `--run-dir` 和对应选择器，移除未知参数后重新核查。

字段路径中 `#` 之前是同目录文件名，之后按斜线逐层查找，数组下标从 0 起。计数格式为 `counts-zh-v1`，本例覆盖格式为 `coverage-zh-v2`，适用成功终态 1.0，失败终态按 1.1 识别。旧成功包可按下表核查原清单，缺少标记时返回 `unsupported_format`，不补写旧包。

核查不执行 SQL，不读取当前 CSV、策略和画像原件，不重查历史授权或人工决定。运行标识取项目相对目录名的 SHA-256 前 24 位十六进制字符，用于比对目录。包内一致性不能证明来源真实。核查覆盖报告时还需核对方法版本及登记摘要。

## 深入核实一次计数

以下为合成 A1 在隔离环境中的核查路径。测试使用合成的上游审核材料，分别运行画像统计和执行查询。公开仓库不具备真实运行所需的历史输入。

1. 确认终端显示 `phase=execute`、`status=success`、`reason_code=ok`，进程退出码为 0。按 `record` 打开本次执行目录的 `final-status.json`，核实下列六份证据。
2. 在 `calculation-evidence.json` 中核对 `reconciliation`。程序先比较画像与执行前后的文件指纹和字节数，再核对读取契约、固定模板及指标定义。只有依据一致时才比较总数和各组计数。
3. 合成 A1 使用 LF 换行，共 150 字节。按 `profile_ref` 查找画像同目录的 `summary-result.json` 和 `behaviours-result.json`，对照执行目录的 `result.json`。两侧均为 10 条，按 `pv`、`fav`、`cart`、`buy`、`missing`、`other` 的顺序分别为 2、1、1、2、1、3 条。核实报告中的 `buy` 为 2 条，再独立审阅解释范围。

新执行在对账不一致时停止，不生成成功报告。旧证据若没有 `reconciliation`，仅能按当时留存的证据复核，不能推断曾通过这项检查。

## 计数执行证据核查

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
