# 异常排查：计算前发现输入版本不一致

本例中，程序在创建执行目录后、启动计算进程前停止。本次执行未产生分组结果、三层校验记录或报告。已有报告仅适用于其对应的原始数据版本。

## 示例条件与检测依据

A1 是一份含 10 条记录的合成行为日志，也是保留策略绑定的预期版本。假设执行前仅将第 9 行的行为代码从 `share` 改为 `buy`，得到版本 A2。文件路径、行数和列数均未改变。

策略和来源路径检查通过后，程序计算输入文件的 SHA-256 摘要。此时读取的是 A2，所得摘要与策略绑定的 A1 摘要不同。程序据此停止。第 9 行的改动来自示例设定，程序只检测到文件版本不一致。

## 终端信息

以下两行根据 `datainsight.analysis` 的 `execute` 分支推演，假设两份失败记录均写入成功。示例未实际运行。

```jsonl
{"phase": "execute", "reason_code": "source_version_changed", "failure_evidence_persisted": true, "failure_terminal_persisted": true, "failure_operation_persisted": true}
{"phase": "execute", "reason_code": "w3_failed"}
```

两行依次写入标准错误，命令退出码为 1。第一行由执行函数输出，`source_version_changed` 指明版本不一致。第二行由命令行入口输出，单凭 `w3_failed` 无法判断具体原因。

## 失败后可查的文件

程序先尝试记录操作失败，再独立尝试写入失败终态。两份文件均位于本次 `--output-dir` 指定的执行目录。

|文件|对应的留存标志|本例可核对的字段|
|---|---|---|
|`operation.json`|`failure_operation_persisted`|`phase=failed`、`reason_code=source_version_changed`|
|`final-status.json`|`failure_terminal_persisted`|`command=execute`、`status=failed`、`exit_status=1`|

只有两个标志均为 `true` 时，`failure_evidence_persisted` 才为 `true`。失败终态不列具体原因。本例停止时，执行目录尚未写入 `bindings.json`，失败记录也未保存实测摘要或差异行。

## 人工排查顺序

1. **确认本次执行。** 保留两行标准错误和退出码，按留存标志检查执行目录。若某项为 `false`，以实际可读的文件为准。
2. **查明预期版本。** 根据 `--strategy` 找到 `strategy.json` 所在的策略目录。核对策略终态和文件摘要，确认 `bindings_hash` 与同目录的 `bindings.json` 一致。从后者的 `dataset_version` 读取预期摘要。
3. **核对当前文件。** 在有读取权限时，重新计算指定来源的完整文件摘要。事后计算只能确认检查时的版本。若需定位差异行，应取得两个时点的可信副本进行比较。仅凭错误码无法确定修改人或变更原因。

## 恢复条件

保留失败现场，先确认应采用的数据版本。若继续使用 A1，需核实恢复来源、文件摘要和全部上游依据，再使用新的执行目录。若改用 A2，需为新版本重新建立画像、诊断、方法审核和保留策略等依据。当前入口依赖指定的历史证据，直接替换文件或修改摘要无法完成版本切换。

## 其他停止阶段

策略加载或来源路径检查失败时，程序可能尚未创建执行目录，终端也可能只显示 `w3_failed`。此时优先核查参数、策略证据及读取权限。

若执行在更晚阶段中断，目录中可能已有报告、单项通过的校验记录或终态临时文件。它们均不足以证明执行完成。采纳结果前，须确认正式的 `final-status.json` 对应本次 `execute`，状态为 `success`、退出码为 0，且所列必需文件齐全、摘要一致。

[完整的执行证据核查方法](guide.md) · [返回首页](../README.md)
