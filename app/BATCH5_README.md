# Batch5 全局审计与最小导出候选

版本 `stage4-batch5-export-0.1.0`，仅供独立复核和最终统一验收准备。不是正式冻结或发布，不表示真实浏览器或用户项目已验收。Batch4 依赖保持候选状态。

本版只新增应用层导出能力。Stage1–3、Batch1–4 的 198 个依赖文件均保留原字节。D01=A：不附 QC/诊断全文；D02：应用层 `state.exports`；D03：完整审计原样输出，不重写哈希链，不宣称脱敏。

## 启动与操作

使用 Python 3.14.x 和 `hydrochem_datalab/requirements-stage4-batch3.lock.txt` 中的精确依赖。在安装依赖的环境中运行根目录 `run_stage4_batch5.bat`。沿用原输入准备、配对与 CBE、QC 与诊断页面，新增“全局审计与最小导出”。日间、夜间、跟随系统入口沿用现有主题。

开发和复核请新建独立项目，路径尽量简短，避免 Windows 文件路径上限。不要迁移、修复或写入真实用户项目，不同时使用两个版本写同一项目。

1. 在侧栏明确打开项目并采用批次。
2. 在前序页面完成所需正式准备和 CBE。本页只读已保存对象，不补算或自动确认。
3. 选择“当前 CBE 最小结果”“完整审计”或“审计摘录”。完整审计始终是整个项目；摘录只接受 Stage3C 原生 filters。
4. 预检，核对项目/批次范围和未完成项。项目缺少当前 CBE 时，只有明确选择部分覆盖才允许已有结果导出；必选对象失效仍阻断。
5. 知悉未脱敏和分享风险后生成。生成失败会明确锁写并保留证据，不自动恢复、不补成功。
6. 下载已登记 ZIP 及单独发布回执。下载复用既有字节，不重算、不重复终结审计。浏览器最终保存是否成功留统一验收。

## 契约

`ExportService` 组合精确 `QualityService` 与独立 `ExportRepository`；不替换父服务仓储。`preflight(request, expected_revision=...)` 返回范围/对象/缺项，不写状态。`submit(request, command_id=..., expected_revision=...)` 经既有四阶段发布协议追加不可变的 22 字段 ExportRecord。

`reused=False` 时，`result.revision_id` 是本次新对象的生产版本。`reused=True` 时，它是原命令历史生产版本，**不代表当前项目版本**。当前版本必须单独通过 `get_project_view()` 读取。界面显示“该命令此前已完成，结果见版本 X。”历史记录不为显示需要重写。

`get_export`、`list_exports` 分开返回发布完整性、内容当前性、审计截面新鲜度，以及生产版本/当前版本。上游变化使旧包历史化；历史下载须明确选择，重新导出用新命令与新 ID。项目审计追加只改变截面新鲜度，导出自己的终结事件不会触发无限重导出。

当前失效策略保守覆盖全部批次的 source/parse/preparation/analysis/quality：跨批依赖变化可使单批导出过期。原始值、BDL、检测状态、替代值、正式/临时确认、外部采用及未独立核实限制随生产者快照保留。QC/诊断只有状态、run、ObjectRef 索引；不可评估不等于通过。

`AuditQueryService.query` 支持原生 filters 和应用层 object_id/status/object_type，先筛选后分页；游标绑定版本和链尾。`audit_excerpt` **仅**调用 `export_audit_excerpt(path, filters=...)` 原生字段，不支持 object_id/status/limit 等导出筛选。审计原链/文件损坏明确失败；checkpoint 缺失或无法核验明确标识，不自动修复。

## 包与精确值

`package_schema=1.0.0` 独立于 `state.exports.schema=1` 与软件版本。普通文件都登记 path/purpose/format/format_schema/media_type/bytes/SHA256。ZIP 成员严格等于普通文件加 `export_manifest.json`；README 为 package_readme/plain-text/text/plain，format_schema 显式 null。包外 ExportRecord 与终结事件保存 ZIP SHA 和 manifest SHA，回执不写回已完成包。

CSV 为 UTF-8 BOM 恰一次、CRLF 包括末条记录、标准引用、15 位有效数字展示。样品 ID/自由文本按文本导入 Excel，避免前导零丢失或公式样式文本被解释。CSV 不作为无损交换或正式重算输入。对应 precise JSON 从原保存对象生成，以十进制字符串保留可往返 float64、负零、数值类型、单位及独立的数值类别/可用性/确认状态；非有限值不伪装为 0。没有 CBE 的审计模式不造 CBE 文件。

每包包含实际文件分类的 `sensitive_data_manifest.json`；不确定的自由文本类别标 undetermined，不声称匿名。原样审计可能包含操作者、地点、路径和业务信息，分享前核对来源授权。

## 独立校验

将发行目录的 `interface` 和 `hydrochem_datalab` 加入 PYTHONPATH 后运行：

```text
python -B -m batch5.verify_bundle <package.zip> --sha256 <外部记录的ZIP_SHA256>
```

Python API `verify_bundle(..., expected_manifest_sha=..., receipt=..., full_audit_path=...)` 另可验证回执和摘录成员。无外部锚点只能证明包内一致性；无完整原链不能声称独立证明摘录成员。即使提供完整链，也不是对外部实验数据真实性的背书。完整审计覆盖固定截面，不含本包未来终结事件；本包不是项目恢复备份。

## 测试

新增测试是 `interface/tests/test_batch5_*.py` 五份。分别执行新增测试、既有 Batch4 测试、`hydrochem_datalab/tests` 全集，不能把历史测试数计为新增成绩。禁用字节码和 pytest 缓存。`HYDROCHEM_BATCH5_TEST_ROOT` 可覆盖系统临时独立目录；拒绝 Documents/Desktop。可选 `HYDROCHEM_BATCH5_REAL_XLSX` 仅用于只读复制的当前格式实表技术验证；原件前后核 SHA，不使用用户项目和确认记录。

真实浏览器、F5、双标签、离线重装及真实用户项目验收均待六部分完成后统一进行。AppTest 和子进程测试不能代替这些验收。精确执行记录、保护对照与候选身份见外部交付证据。
