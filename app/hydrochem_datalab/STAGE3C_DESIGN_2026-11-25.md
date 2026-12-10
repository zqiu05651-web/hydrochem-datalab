# Stage 3C 操作审计与全流程追溯设计

日期：2026-11-25  
设计审查：已通过  
设计批准日期：2026-11-25  
实现授权：已批准  
项目状态：Stage 1–3B 已验收冻结；Stage 3C 实现及增量修复待独立验收；Stage 4、Stage 5 未启动

> 历史说明：下文第11节是设计审批前的审查草案，保留其原始提问和措辞。正式批准记录追加于文末；批准前设计哈希继续保存在 `BASELINE_STAGE3C.json`，不得以当前文档哈希覆盖。

## 1. 本轮现状核查

本设计依据当前项目代码、测试、根目录文档和 `BASELINE_*.json` 编制。用户给出的阶段状态为权威阶段状态；项目总说明中“Stage 3C 未开始/等待 Stage 3B 审查”以及部分 Stage 3B 文档中“尚未启动 3C”属于较早维护内容，与当前指令冲突，本轮未改动这些文件。当前只开展 Stage 3C 设计。

阶段3A的独立 `STAGE3A_DESIGN` 和实现说明在当前项目根目录中不存在。可用的正式边界材料是 `STAGE3A_ACCEPTANCE_2026-11-25.md`、`BASELINE_STAGE3A.json` 和冻结实现。Stage 3B 的设计、实现和验收文档均存在。

当前状态与冻结边界如下：

| 阶段 | 当前有效状态 | 保护范围 |
|---|---|---|
| Stage 1 | `accepted_and_frozen` | `core/constants.py`、`core/units.py`、`core/cbe.py` |
| Stage 2A | `accepted_and_frozen` | Excel 读取、版面/列映射、追溯、`core/consistency.py`、`detection_report.py`；已批准的历史修订保留在原基线中 |
| Stage 2B-1 | `accepted_and_frozen` | 清洗、重复处理和计算门禁登记文件 |
| Stage 2B-2 | `accepted_and_frozen` | 公式配对、样例工作簿生成器、集成测试等登记文件；工作簿元数据修订另有追加式批准记录 |
| Stage 3A | `accepted_and_frozen` | 六个质量控制实现/测试冻结文件；只读 QC，不包含正式 CBE 门禁适配器 |
| Stage 3B | `accepted_and_frozen` | `core/diagnostics.py` 和两项登记测试；只读消费 `QualityReport` |
| Stage 3C | 设计中 | 本轮没有修改冻结文件或实现文件 |
| Stage 4/5 | 未启动 | 不属于本轮范围 |

Stage 1 至 Stage 3B 的基线登记文件逐一核对后，当前所登记文件的 SHA256 均匹配。Stage 3A 六个文件均匹配；Stage 3B 三个文件均匹配；Stage 3B 对 Stage 1 至 Stage 3A 的基线引用与当前文件相符。历史基线 JSON 未修改。

## 2. 现有接口与调用边界

实际代码中可复用的接口和数据如下：

| 处理环节 | 现有接口/对象 | 可供审计使用的信息 |
|---|---|---|
| Excel 读取 | `io_excel.read_workbook(path) -> WorkbookRecord` | 文件 SHA256、文件名/扩展名、读取引擎、读取时间、工作表清单；读取失败有明确异常类型 |
| 版面和映射 | `layout_detect.detect_layout(...)`、`column_mapper.map_headers(...)` | 版面、列映射、单位和不确定项；当前没有统一 workflow/run 对象 |
| 单元格追溯 | `trace.build_traces(...) -> TraceTable` | `trace_id` 包含文件 SHA256 前缀、工作表和单元格地址；`TraceTable` 保留来源记录 |
| 清洗 | `core.cleaning.clean_records(...) -> CleaningResult` | 清洗记录、原始文本、分析值、BDL替代和单位确认状态；无持久化操作日志 |
| 人工确认 | `DetectionReport.add(...)`、`mark_resolved(...)` | 有问题级 `event_id` 和当前确认状态；它是当前业务状态，不是追加审计历史 |
| 正式 CBE | `core.consistency.compute_cbe_verified(...)` | 必须显式传追溯和 `DetectionReport`；成功返回验证结果，失败以明确异常阻断；不得绕过或改变此入口 |
| 质量控制 | `core.quality_control.run_quality_checks(...) -> QualityReport` | 只读输入、独立 `run_id`、输入文件 SHA256、生成时间及 findings |
| 数据诊断 | `core.diagnostics.run_diagnostics(quality_report) -> DiagnosticReport` | 只读 QualityReport，独立 `run_id`、来源 QC run ID、输入 SHA256、生成时间及 findings |

现有 `event_id` 是重复/确认业务问题的稳定身份，不是操作审计事件。QC 和诊断的 `run_id` 只关联各自报告，不是跨全流程的运行实体。代码中未发现 Python `logging` 配置、审计 JSONL、SQLite 事件库、通用 append/query/export 审计接口或应用层完整 workflow orchestrator。当前真实调用链主要由测试和脚本显式组合各接口。

因此 Stage 3C 不能声称当前已覆盖全部实际用户操作。首版应提供独立审计存储和可组合适配器，再用现有样例工作簿跑通一条端到端可验证流程。以后若有 UI 或正式应用编排，再逐步接入。

## 3. 存储方案比较与建议

| 方案 | 优点 | 风险/成本 | 结论 |
|---|---|---|---|
| JSONL | 可读、易导出、逐行追加；便于离线传递 | 多进程追加的跨平台原子性不易保证；中途写断行需恢复策略；多条件查询与索引需自行建设；并发链尾计算需要文件锁 |
| SQLite | Python 内置支持；事务、唯一约束、索引和崩溃恢复成熟；`BEGIN IMMEDIATE` 可串行化链尾追加；便于后续查询界面 | 单写入者串行；需明确事务与锁等待；需管理数据库/WAL 备份；直接数据库文件篡改仍需校验链 |
| 纯内存/普通日志 | 集成简单 | 进程退出即丢失，不能满足持久追溯、查询和完整性验证 | 不采用 |

**建议首版采用 SQLite 作为权威存储，JSONL 作为只读导出格式。** SQLite 对本地单机使用、多进程写入串行化、事务提交和后续筛选查询更合适。模块不得设置隐式默认路径；创建 store 时必须显式给定数据库路径。审计数据库是运行数据，不应被打进源码交付 ZIP，也不得与原始 Excel 混存后自动修改源文件。

推荐连接设置：启用外键约束、WAL、`synchronous=FULL` 和明确的 busy timeout；每个追加使用独立连接/事务并执行 `BEGIN IMMEDIATE`。在事务内读取链尾、分配连续 sequence、计算哈希并插入事件；任何校验或写入失败均回滚并抛出明确审计异常。SQLite 自身负责崩溃恢复，不自动丢弃、截断或修复损坏记录。验证失败时保留数据库原状并报告首个错误位置。

WAL 模式下不得只复制主数据库文件作为一致备份。在线备份使用 SQLite Online Backup API（或 `VACUUM INTO` 的受控快照流程）；离线备份须先正常关闭所有连接并完成 checkpoint/关闭 WAL，再一起核对数据库与链外 checkpoint。恢复时先恢复到新路径，运行 SQLite 完整性检查、审计链验证和 checkpoint 对比，全部通过后再切换使用；不在原文件上静默覆盖或自动修复。WAL 与数据库处于同一受限目录，且不能当作独立 checkpoint 备份。

### 重要完整性限制

哈希链能发现修改、内部删除、插入、重排和链断裂；单靠数据库中的链不能发现有人删除**末尾连续一段**事件，因为余下前缀仍是一条有效链。第一版因此实现链外 checkpoint 的生成、读取及与数据库链尾比较。创建 checkpoint 前必须先对完整审计链执行验证；只有完整链验证通过且事件已完整提交时，才能为当前数据库链尾创建 checkpoint。验证失败时禁止创建。checkpoint 生成过程不得修改审计事件。checkpoint 必须保存于 SQLite 数据库文件之外的路径，并包含最后 sequence、最后 event hash、事件数、生成时间和对应完整导出文件 SHA256（有完整导出时）。checkpoint 创建后若数据库追加了事件，旧 checkpoint 必须报告为过期，不得自动更新。checkpoint 比数据库尾部更新，或数据库在 checkpoint 尾部之前终止，均报告不一致；不得自动修复数据库。

分离路径只减少同一文件操作导致的共同丢失，不构成绝对防篡改。若数据库和 checkpoint 对同一操作者均可写，操作者仍可能一起改写或删除二者。项目应将 checkpoint 复制到权限隔离的备份位置，并按运维策略定期备份；第一版不提供数字签名、可信时间戳、远程见证或法律不可抵赖保证。checkpoint 的独立备份位置由部署者显式配置，不设隐式默认位置。

## 4. 建议模块结构

仅新增 Stage 3C 文件，不改任何冻结模块：

```text
audit_trail/
  __init__.py       # 稳定公共接口
  model.py          # AuditEvent、校验、规范化序列化
  store.py          # SQLite schema、追加、查询、校验、导出和摘要
  adapter.py        # 对现有业务函数的显式操作包装/事件关联
tests/
  test_audit_model.py
  test_audit_store.py
  test_audit_integration.py
  test_baseline_stage3c.py
BASELINE_STAGE3C.json
STAGE3C_DESIGN_2026-11-25.md
```

`tests/test_unregistered_files.py` 已冻结且会自动把新基线中的 `files` 登记项作为生产文件清单，因此新增 Python 文件必须在独立 `BASELINE_STAGE3C.json` 中登记；不得修改该旧守卫。Stage 3C 基线守卫只验证 Stage 3C 文件哈希和上游基线引用，不写入或改写任何历史基线。

## 5. AuditEvent 数据模型与运行关联

一次完整业务处理流程创建一个独立的 `audit_run_id`（UUID），由 Stage 3C 的 `start_run()` 生成并在同一事务中追加 `run_started`；调用方将它显式传递给该流程中的每个 `AuditEvent`，结束时追加最终 `run_completed` 并调用 `end_run()`。`end_run()` 的最终 `status` 只能是 `success`、`failed` 或 `blocked`。同一 `audit_run_id` 最多只能有一个最终结束事件；重复调用必须明确拒绝。并发结束同一 run 时，必须在数据库事务内检查运行状态并提交结束事件，以唯一约束或等效事务保证仅一个调用成功。`run_completed` 仅表示审计运行结束，不意味着业务操作成功；业务运行结果由 `status` 表示。运行结束后不得继续向同一运行追加普通操作事件；查询可按 `audit_run_id` 返回该流程事件，运行异常中止则保持“未正常结束”并由检查报告，不伪造结束状态。每次流程执行生成新的 `audit_run_id`，它不由任何事件或报告编号推导。

编号必须保持分层：

- `audit_run_id`：Stage 3C 全流程关联编号。
- `QualityReport.run_id`：Stage 3A 既有 QC 报告编号。
- `DiagnosticReport.run_id`：Stage 3B 既有诊断报告编号。

适配器只把后两者作为来源关联值记录在事件 `details` 中，或使用明确命名的 `quality_report_run_id` / `diagnostic_report_run_id` 字段；绝不覆盖、修改或重新生成报告自身的 `run_id`。

事件对象分为调用方输入和存储结果：

- `AuditEvent` 是调用方提交的不可变事件数据。
- `StoredAuditEvent` 是存储层接受并持久化后返回的事件，带存储顺序及链字段。

`AuditEvent` 不提供、也不接受 `sequence`、`previous_event_hash`、`event_hash`；即使反序列化输入包含这些字段也必须拒绝，不能忽略。`append_event(event: AuditEvent) -> StoredAuditEvent` 由存储层在事务中生成这些字段。

建议 `AuditEvent` 的调用方字段为：

| 字段 | 要求/用途 |
|---|---|
| `event_id` | 必填 UUID；创建时生成，唯一约束防重 |
| `event_type` | 必填受控枚举，先覆盖本指令列出的导入、清洗、BDL/确认、配对、CBE、QC、诊断、导出及通用失败类型 |
| `timestamp` | 必填 UTC RFC 3339/ISO 8601，固定 `Z` 或 `+00:00`；不接受无时区时间 |
| `actor` | 必填最小操作者标识，由调用方显式提供；不默认伪造用户。可使用经过项目约定的本地账号/匿名操作员代号 |
| `project_id`, `batch_id` | 可选；没有可信来源时为空，不推断 |
| `sample_ids` | 可选字符串列表，去重并按字典序规范化 |
| `object_type`, `object_id` | 可选对象定位，不放原始数据内容 |
| `action` | 必填受控动作名或简短说明，限制长度 |
| `status` | 描述这条事件所记录操作的结果状态：`started`、`success`、`failed`、`blocked`。它与 `event_type` 不同；前者回答结果如何，后者回答发生了哪类事件 |
| `input_hashes`, `output_hashes` | 键值对；值必须是完整 64 位 SHA256。没有可验证对象时为空，不虚构 |
| `software_version`, `rule_versions` | 可选；只记录可从运行环境/规则目录读取的真实版本 |
| `audit_run_id`, `parent_event_id` | `audit_run_id` 必填并由 Stage 3C 创建/传递；`parent_event_id` 可选，但非空时必须引用同一 `audit_run_id` 中数据库已存在的事件，不能引用自身或未来事件 |
| `details` | 有限结构化 JSON，拒绝不支持对象、非有限浮点、过深/过大内容 |
| `error` | 失败/阻断的结构化错误类别和受限说明；不得默认写 traceback、原始表格值或本机敏感路径 |
| Stage 3A/3B 来源编号 | 可选、只读来源关联：`quality_report_run_id`、`diagnostic_report_run_id`；原报告对象中的编号保持不变 |

`StoredAuditEvent` 除上述业务字段外，包含数据库分配的正整数 `sequence`、`previous_event_hash` 和 `event_hash`。`sequence` 是事件先后顺序的唯一权威依据；时间戳可以相同或非单调，不能据此重排事件。

建议使用大小上限：details 规范化后不超过 64 KiB、error 不超过 8 KiB、嵌套深度不超过 8、字符串不超过 4096 字符。遇到疑似密码、API key、访问令牌、Authorization/cookie 等敏感字段名时拒绝事件并返回校验错误，不静默假装已记录；同时对常见凭据格式做脱敏/拒绝检查。事件内容仅记录必要业务元数据、文件哈希和追溯定位，不复制 Excel 单元格原文、整份报告、DataFrame、个人信息或秘密。

## 6. 哈希链和验证规则

1. 初始前驱值固定为 64 个零字符：`000...000`。
2. 哈希的唯一权威内容是每条事件保存的规范化 JSON `payload`。它按 UTF-8 编码、键排序、紧凑分隔符、固定 Unicode 策略且禁止 NaN/Infinity；包含存储层分配的 `sequence`、事件全部业务字段以及 `previous_event_hash`，但不包含 `event_hash` 本身。
3. `event_hash = SHA256(canonical_payload)`。SQLite 为筛选查询维护的 `audit_run_id`、`event_type`、时间、样品等检索列不是另一份哈希输入；写入时必须由同一规范化事件派生。读取时将 payload 解析后与所有检索列逐项比对，并检查 payload 重新规范化后字节一致。任一不一致均视为完整性错误，不得以检索列覆盖 payload 或静默修复。
4. 下一事件的 `previous_event_hash` 必须等于前一事件 `event_hash`。链首引用上述初始值。
5. 追加在单个 SQLite 写事务内读取链尾、分配连续 sequence、校验 parent 并插入；`event_id` 和 `sequence` 唯一。并发追加由 SQLite 写锁串行化。数据库写入失败回滚并抛出 `AuditWriteError`。
6. `verify_audit_chain()` 按 sequence 顺序检查从 1 开始的连续性、payload/检索列一致性、规范化形式、每条摘要和前驱引用。空日志合法。第一处问题返回 sequence/event_id、错误类别及期望/实际值，不修复源库。
7. 时间戳仅作事件时间信息，允许相同或非单调；不得用时间排序替代 sequence。
8. 完整审计导出必须包含从 sequence 1 到当前链尾的全部连续事件及校验元数据，可独立验证。筛选审计摘录保留原始 sequence、event_hash 和 previous_event_hash，明确标注 `partial=true` 并列出筛选条件；对不连续摘录不得宣称完整哈希链验证通过，只能验证每条记录摘要并说明缺失的前后链上下文。
9. checkpoint 生成前必须验证完整审计链；仅允许为完整提交且验证通过的数据库链尾生成，不得修改任何审计事件。完整链验证、链尾读取和 checkpoint 内容构造必须基于同一个一致性数据库快照，并按以下顺序执行：开启 SQLite 写事务/写锁（例如 `BEGIN IMMEDIATE`）；在该快照中完成完整链验证、链尾读取和 checkpoint 内容构造；写入同目录临时文件；重新读取临时文件并验证内容；原子替换正式 checkpoint；提交 SQLite 事务；仅当文件替换和事务提交都成功时，才向调用方报告 checkpoint 创建成功。写事务/写锁必须覆盖整个流程，避免验证后并发追加；禁止先验证、释放事务，再单独读取链尾的非原子流程。并发追加按既定 busy timeout 等待，超时则明确失败。checkpoint 与数据库路径必须不同。事务开始/验证、文件写入、复读验证、原子替换或事务提交任一步失败均返回明确异常，不得静默降级、自动修复数据库/事件或报告成功。若正式 checkpoint 已替换但 SQLite 事务提交失败，必须尽可能恢复替换前的有效 checkpoint（若原先不存在，则尽可能恢复为不存在）；恢复失败时明确报告 checkpoint 状态不确定，并保留原始提交异常与恢复异常两者。该处理不得修改或修复数据库事件链；下次启动必须通过数据库链与 checkpoint 比对发现不一致，不得静默忽略。进程或系统若在 checkpoint 文件替换与 SQLite 事务提交之间突然崩溃，也可能留下不一致状态；后续 checkpoint 验证应报告该不一致，本设计不宣称跨文件系统与 SQLite 事务具有绝对原子性。checkpoint 生成完成后允许继续追加新事件；追加后旧 checkpoint 按既有规则报告为过期，不得自动更新。读取/验证时比较 checkpoint 的 sequence、event hash、事件数与当前数据库；若数据库尾落后于 checkpoint，报告尾部截断/回退迹象。不得自动改写 checkpoint 或数据库来消除差异。
10. 哈希链和 checkpoint 只提供可检测的篡改/回退迹象，不保证绝对防篡改。缺少外部独立备份的 checkpoint 不能抵御同一权限主体同时改写数据库和 checkpoint。

## 7. 公共接口建议

接口归属于 `AuditStore`/`AuditService`，数据库路径由构造函数明确提供：

```python
start_run(*, actor, project_id=None, batch_id=None) -> str  # 返回新 audit_run_id 并记录 run_started
end_run(audit_run_id: str, *, status: Literal["success", "failed", "blocked"], details=None) -> StoredAuditEvent
append_event(event: AuditEvent) -> StoredAuditEvent
get_event(event_id: str) -> StoredAuditEvent       # 不存在时抛 AuditEventNotFound
query_events(*, project_id=None, batch_id=None, sample_id=None,
             event_type=None, start_time=None, end_time=None,
             audit_run_id=None, actor=None, limit=None) -> tuple[StoredAuditEvent, ...]
verify_audit_chain() -> AuditVerificationResult
export_full_audit(path) -> FullAuditExportResult
export_audit_excerpt(path, *, filters) -> AuditExcerptResult
create_checkpoint(path, *, full_export_path=None) -> AuditCheckpoint
read_checkpoint(path) -> AuditCheckpoint
verify_checkpoint(path) -> CheckpointVerificationResult
get_audit_summary(*, filters=None) -> AuditSummary
```

查询结果按 sequence 升序；时间范围统一转 UTC 并校验起止顺序。sample 查询应有索引（建议单独 `event_samples(sequence, sample_id)` 表），避免依赖 SQLite JSON 扩展。事件表保留规范化 payload 和检索用列；摘要必须从事件表计算，不写回历史事件。API 不提供 update/delete。业务记录删除不会触发审计事件级联删除。完整导出与筛选摘录使用不同接口和不同结果类型，调用方不能用过滤参数把完整导出降格成未标记摘录。

建议异常：`AuditValidationError`、`DuplicateAuditEventError`、`AuditEventNotFound`、`AuditWriteError`、`AuditQueryError`、`AuditIntegrityError`、`AuditOperationError`、`AuditCommitAfterSuccessError`、`AuditCommitAfterFailureError`。失败策略固定如下：

1. 操作开始事件写入失败：不执行对应业务操作，原样抛出审计写入异常。
2. 业务操作成功但结束事件写入失败：抛出 `AuditCommitAfterSuccessError`，明确说明业务结果可能已生成但未完成审计提交；不得返回普通业务成功。
3. 业务操作失败且失败事件写入成功：抛出/传递业务异常，并保留已记录的失败事件。
4. 业务操作失败且失败事件也写入失败：抛出 `AuditCommitAfterFailureError`，其中分别保留原业务异常与审计异常作为可检查字段/异常链，不能用一个异常覆盖另一个。
5. 全程禁止静默降级为无审计运行，也不得把审计写入失败伪装成业务成功。

对被包装操作，适配器先写 `*_started`。操作完成后追加 success/failed/blocked 结束事件，并将 `parent_event_id` 指向开始事件。若业务操作失败，失败记录应包含安全过滤后的错误类别/摘要。上文审计失败策略对每个包装操作均适用。首版端到端流程只执行只读导入、转换、清洗、CBE、QC、诊断，不执行原始工作簿写回。

## 8. 事件覆盖与真实业务流程

首版支持但不声称自动接入所有模块的类型：

- 运行/项目/数据：`run_started`、`run_completed`、`project_created`、`file_imported`、`file_import_failed`、`data_batch_created`、`data_batch_registered`。
- 清洗/追溯：`data_cleaning_started`、`data_cleaning_completed`、`data_cleaning_failed`、`bdl_handling_recorded`、`manual_confirmation_recorded`、`data_pairing_completed`。
- 计算/QC/诊断：`cbe_computation_started`、`cbe_computation_completed`、`cbe_computation_blocked`、`quality_control_completed`、`diagnostics_completed`。
- 导出/错误：`report_exported`、`audit_exported`、`operation_failed`。

事件必须来自实际包装操作或真实结果。没有操作者、批次、版本、输出哈希等可靠来源时允许为空；禁止填入虚构的用户、数据批次或成功状态。

首版端到端集成流程的最小事件集合为：`run_started`、`file_imported`、`data_cleaning_started`、`data_cleaning_completed`、一个 CBE 结束事件（`cbe_computation_completed` 或 `cbe_computation_blocked`）、`quality_control_completed`、`diagnostics_completed`、`run_completed`。确实发生布局/配对、BDL 处理或人工确认时才追加对应事件，不为满足清单制造事件。`run_started` 生成并承载新的 `audit_run_id`；后续每个事件均带同一编号；最后 `run_completed` 记录流程结束状态。

建议集成验收使用现有 `tests/fixtures/sample_hydrochem.xlsx`：读取并计算真实文件 SHA256；通过已有 Excel 读取、布局/表头映射、追溯、清洗及明确的样品选择形成审计事件；使用 Stage 2 正式入口执行一次可验证的 CBE（或使用一个专门夹具触发真实门禁阻断）；接着运行 Stage 3A `run_quality_checks(...)` 和 Stage 3B `run_diagnostics(quality_report)`，最后查询并分别演示完整 JSONL 导出及有筛选条件的摘录。每一步的 parent/run 关联应可从查询结果重建。完整导出必须从首事件连续至链尾并能独立验证；摘录须保留原始链字段并标为部分记录。此流程不修改 Stage 3A/3B 原有 report `run_id`。

这个测试只是在外部适配器旁记录实际函数的调用及返回状态，不在 Stage 3A/3B/计算内核中注入审计逻辑；`manual_confirmation_recorded` 只记录外部已经真实发生的人工确认事实，Stage 3C 不触发、不代替也不调用 `mark_resolved()`，且不得更改任何人工确认状态。测试不改变 DetectionReport、CleaningResult、QualityReport、DiagnosticReport、原始文件或 CBE 放行结果，并比较处理前后原始 xlsx SHA256 与上游对象序列化结果。

## 9. 只读冻结边界和接口风险

- 绝不改 Stage 1、2A、2B-1、2B-2、3A、3B 的代码、测试、基线或验收记录；不修改 CBE 门禁和既有数据结构。
- 审计层只从调用方接收事件数据或只读结果，不自动进入冻结代码。未来若自动覆盖所有业务入口必须先另行获批。
- `DetectionReport.event_id` 是业务问题身份；审计 `AuditEvent.event_id` 是一次操作身份。不得相互覆盖或混淆。
- Stage 3A `QualityReport.run_id`、Stage 3B `DiagnosticReport.run_id` 是源报告运行编号；Stage 3C 的 `audit_run_id` 是独立全流程编号。三者各自生成、各自保留，审计关联不改写报告字段。
- `read_workbook()` 自己计算文件 SHA256，审计适配器应复用 `WorkbookRecord.sha256`，不得用路径或文件名代替，也不必重复读取文件以“重算”同一身份。
- 清洗、CBE、QC/诊断操作可能已返回结果后才写最终审计事件。若写入失败，无法通过只读审计模块回滚已生成的内存结果；包装器必须显式报告“审计未提交”，不能向上呈现审计成功。
- 本地单机 SQLite 可串行化并发写，但不能把数据库文件本身变成不可篡改介质。部署若变成网络共享目录、多主机并写，应重新评估，不假设 SQLite/WAL 适用。
- 首版不得记录原始 Excel 单元格值或完整 DataFrame；只记录哈希、来源位置和经过长度/敏感字段校验的必要元数据。

## 10. 测试设计与实现验收清单

### 模型与规范化

- 必填/可选字段、事件类型、状态、UTC 时区、SHA256、sample_ids、序列化往返；拒绝 NaN/Infinity、非结构化对象、超限 details/error 和敏感字段。
- 验证调用方 `AuditEvent` 无法提供 sequence/previous hash/event hash；存储层追加后返回 `StoredAuditEvent`，并且检索列与规范化 payload 一致。
- `audit_run_id` 每次独立生成并贯穿流程；连续两次流程编号不同。Stage 3A/3B 原报告 run_id 在审计包装前后保持原值。
- 同一事件规范化后哈希输入稳定；时间、sequence、前驱或任一 payload 内容变更都会令摘要不匹配；相同或非单调 timestamp 不改变 sequence 顺序。
- `parent_event_id` 指向同一 `audit_run_id` 中已存在事件时通过；自引用、未来引用、跨运行引用和不存在引用均拒绝。
- `event_type` 标识事件类别，`status` 标识该事件所记录操作的结果状态；组合合法性按事件类型校验。

### SQLite 存储与查询

- 首事件 genesis、追加多事件、重复 event_id、父事件有效性、各查询条件和组合、顺序稳定、空查询、摘要、只读导出。
- 注入路径不可写/约束失败/事务异常，验证 rollback、异常类型明确、库中无半条事件，调用方不把审计失败报告为成功。
- 开始事件写入失败时业务函数未被调用；业务成功后结束事件失败抛专用审计异常；业务失败且失败事件写入失败时两类异常均可读取且互不覆盖。
- `start_run`/`end_run` 生命周期；仅允许 `success`/`failed`/`blocked` 结束；重复结束明确拒绝；并发结束同一 run 时仅一个事务成功；结束后拒绝继续追加；验证 `run_completed` 只标识审计运行结束，业务结果依 status 表示；未正常结束的运行可查询且不被伪造标记为完成。
- 多线程/多进程并发追加后检查唯一 sequence、连续前驱、全部事件数和全链校验；验证 busy timeout 行为。
- WAL 下在线快照和离线备份/恢复流程测试；仅复制主数据库文件的做法不得作为通过的备份路径。异常退出/未提交事务后重开库，SQLite 恢复后链要么完整，要么显式报告损坏，不能静默跳过记录。
- 1000 次连续事件追加、10000 条数据上的筛选查询、1000 条哈希链验证，记录平台、Python/SQLite 版本和耗时；性能指标只作观测，不削弱校验。

### 哈希链和导出

- 空链、单链、多链通过；分别篡改内容、删除中间行、重排记录、跳号 sequence、伪造 previous_event_hash、伪造 event_hash 均失败且指出位置。
- 删除尾部时验证本地链仍可能是有效前缀，并测试数据库尾落后于链外 checkpoint 时明确报告截断/回退迹象；数据库更新而 checkpoint 较旧时报告 checkpoint 过期。创建前必须通过完整链验证；验证失败不得生成 checkpoint。checkpoint 必须与数据库路径分离，生成过程不得修改事件，且生成/读取均不得静默改写另一方。
- 模拟 checkpoint 验证期间发生并发追加，确认最终 checkpoint 对应同一个完整、一致的数据库快照；验证 checkpoint 生成期间链尾与事件数始终匹配。追加方应按 busy timeout 等待或明确失败。
- 模拟临时文件写入失败、临时文件重新读取/验证失败和原子替换失败，确认已有有效 checkpoint 保持不变、临时文件得到清理，且数据库事件及 tip hash 未改变。
- 模拟 checkpoint 文件原子替换成功、随后 SQLite 事务提交失败，确认不返回成功且替换前有效 checkpoint 得到恢复；再模拟恢复失败，确认明确报告 checkpoint 状态不确定并保留提交异常与恢复异常两者。
- 模拟 checkpoint 文件替换后进程异常中止，重新打开数据库并执行 checkpoint 验证，确认报告数据库与 checkpoint 不一致；不尝试静默忽略或自动修复。
- 验证 checkpoint 生成完成后追加新事件时，旧 checkpoint 被正确报告为过期且不会自动更新。
- 上述所有失败路径（包括事务提交失败、恢复失败及替换后崩溃恢复）均比较数据库事件清单和 tip hash，确认审计事件链未被修改。
- 完整 JSONL 导出包含完整连续链、独立验证成功；筛选摘录保留原始 sequence/hash/previous hash，标注 `partial=true` 和过滤条件。不连续摘录不得返回“完整链验证通过”。
- JSONL 读回重验；完整导出文件 SHA256 与 checkpoint 中登记值相符。导出、查询、摘要和验证前后数据库逻辑事件清单及 tip hash 不变。

### 只读与端到端集成

- 使用真实 xlsx 夹具完成导入→追溯/清洗→正式 CBE 成功或阻断→QC→诊断→查询/完整导出/筛选摘录/重验；最小事件集合齐全，事件均带同一 `audit_run_id`，parent 关联和输入文件 SHA256 与实际对象相符，report run_id 保持不变。
- 再运行一次未确认 BDL 或未解决问题，CBE 仍由原门禁阻断；审计写入不解除状态。比较调用审计前后的门禁异常/结果一致。
- 人工确认审计事件只在外部真实确认后追加；验证 Stage 3C 从不调用 `mark_resolved()` 或改变 DetectionReport 状态。
- 验证审计前后原始 xlsx 的 SHA256 一致，`CleaningResult`、`QualityReport`、`DiagnosticReport` 与 DetectionReport 业务状态一致。
- 确认新模块没有导入/修改冻结模块，不在业务对象上写审计字段；历史冻结哈希和 `BASELINE_STAGE3C.json` 守卫通过。

## 11. 实施批准前需要确认的事项

1. 是否批准 SQLite 作为本地权威存储、JSONL 作为两种导出格式，并要求调用方显式提供数据库路径。
2. checkpoint 与数据库分离已列为第一版设计要求；请确定部署时使用的独立备份位置及其访问权限/备份责任。该决定不改变“不能宣称绝对防篡改”的限制。
3. 操作者身份采用何种项目约定：本地账号标识，还是项目内匿名操作员代号。无论选择哪种，均由调用方显式传入，不默认记录姓名/邮箱，也不伪造身份。
4. 端到端验收采用现有 xlsx 夹具验证 CBE 成功，还是使用独立夹具触发 CBE 门禁阻断。无论选择哪种，都另行保留未确认 BDL 的门禁隔离测试。

以上为设计建议，不授权实现。Stage 3C 实现须待用户审查批准；届时只新增本设计列明的模块、测试和独立 Stage 3C 基线。若实现中出现必须修改冻结文件、既有测试或旧基线的需求，应先停止并单独提出原因与最小改动方案。

## 12. 获批后实际实现记录（2026-11-25，追加）

本节保留上文设计审查时的原始措辞。用户通过《Stage 3C 正式实现指令》批准实现；当前状态为 `implementation_complete_pending_review`，不是正式验收冻结。Stage 1–3B 的代码、测试、基线及验收记录均未修改，Stage 4/5 未启动。

实际新增 `audit_trail/__init__.py`、`model.py`、`store.py`、`adapter.py` 及四个独立测试，登记于 `BASELINE_STAGE3C.json`。SQLite 为唯一权威事件源；JSONL 完整导出与筛选摘录使用不同返回类型；事件顺序由 sequence 决定，运行结束由唯一索引及写事务串行化。操作者和文件路径显式传入。

checkpoint 的 `BEGIN IMMEDIATE` 覆盖完整链验证、同快照链尾、临时文件写入/复读验证、原子替换及 SQLite 提交。旧文件恢复在写锁释放前尝试，恢复失败同时保留提交与恢复异常。实现增加独立 `checkpoint_receipts` 元数据表：同一事务记录 checkpoint ID 与内容摘要，只有替换后提交成功凭据才持久化。原因是该事务不写审计事件，崩溃时数据库事件链可能完全不变，单靠 tip hash 无法发现“文件已替换而事务尚未提交”。该凭据不属于事件链，不改变事件、sequence 或 tip hash；重启调用 `verify_checkpoint(path)` 可返回 `uncommitted_checkpoint`。跨 SQLite/文件系统无绝对原子性，外部 checkpoint 仍需权限隔离备份。

实际 `AuditAdapter` 提供导入、真实批次登记、横向布局/映射/追溯、清洗、BDL 状态记录、外部真实确认观察、配对、正式 CBE、QC、诊断及显式导出函数包装。首版编排仅处理显式横向版面；不改上游接口，不自动接管所有业务调用。`clean()` 拒绝传入可写 DetectionReport；`record_external_confirmation()` 仅记录现有已确认对象，不调用确认接口。源单元格原文、DataFrame 和完整报告不进入审计 details。

checkpoint 验证状态为 `matched`、`stale`、`tail_truncated`、`mismatch`、`database_mismatch`、`invalid_chain`、`uncommitted_checkpoint`；格式或内容摘要损坏抛出明确完整性异常。checkpoint 文件路径由调用方负责保管，并在重启恢复时显式执行 `verify_checkpoint(path)`；构造 store 不猜测外部文件位置。在线备份使用 SQLite backup API，恢复需先在新路径检查完整性、事件链及 checkpoint，再切换使用。

实际验收测试：新增模型30项、存储35项、适配器/集成11项、独立基线4项，共80项。全部历史测试654 passed / 0 failed / 2 skipped；默认全量734 passed / 0 failed / 2 skipped；项目外离线 xlrd 2.0.2 / xlwt 1.3.0 全量736 passed / 0 failed / 0 skipped。两项 xls 测试在离线环境真实执行。首轮新增测试/实现问题及修复重跑保留于 `STAGE3C_VERIFICATION_2026-11-25.json`，未删除、跳过失败用例或改变历史断言。

真实工作簿 `tests/fixtures/sample_hydrochem.xlsx` 已执行地下水 D01 的成功 CBE、未知检出限 D001 与修正地下水 D01 的真实门禁阻断；审计前后结果一致，报告 run_id 不变，原始文件 SHA256 前后均为 `F5241B28D338D7F765694097D761903CC5ACB24662F213116DF0F382A5D8E30E`。细节、性能观测和限制见 `STAGE3C_IMPLEMENTATION_2026-11-25.md` 及独立验证报告。

## 13. 正式设计审批记录

- 设计审查：已通过。
- 批准日期：2026-11-25。
- 实现授权：已批准，依据用户《Stage 3C 正式实现指令》及随后增量修复指令。
- 原始审批文档 SHA256：`0DCE9FD18A5F357DEC2092BF8647506C198176CFF10E5525147C16AD19B5A5D3`，继续保留于 `BASELINE_STAGE3C.json.approved_design_sha256_before_implementation`。
- 当前文档 SHA256 应由本轮基线修订记录独立登记，不覆盖原始审批哈希。

## 14. 增量修订记录（2026-11-25）

本节记录获批增量范围，原设计审批记录和 Stage 1–3B 冻结内容不变。适配器现支持默认 `project_id`、`batch_id` 上下文及逐操作覆盖；正式事件载荷含规范化 `sample_ids`，样品关联表按该载荷建立并在读取/校验时比对。同一适配器只服务一个 `audit_run_id`，仅在该运行内累积已知样品编号；不同适配器/运行之间不共享关联信息。导入、映射、追溯、清洗、配对、CBE、QC、诊断和导出事件记录稳定对象标识及可得样品关联。SQLite schema version 2 对旧库从事件 payload 原位填充样品索引，不重写事件或哈希。

重复样品、配对和清洗单位确认只在适配器观察到真实确认结果后写入成功确认事件。配对确认由明确包装器调用原有 `PairingReport.confirm()`；重复解析包装器不传入 `DetectionReport`，因此不调用 `mark_resolved()`。BDL 汇总事件与按规范化 UTF-8 字节大小动态切分的明细事件使用 `append_events()` 单事务写入，明细父事件指向汇总事件。checkpoint 可选校验调用方提供的完整导出文件 SHA256，并区分未提供、匹配、缺失和不匹配；完整链验证另外校验 `run_started` 与 `run_completed` 的父子结构。

本轮增量修订后的实测已于 2026-11-25 在 Python 3.14.6 / pytest 9.0.3 环境完成：Stage 3C 模块 84 passed；Stage 3C 加基线和未登记文件守卫 91 passed；默认全项目 742 passed / 0 failed / 2 skipped；离线 xlrd 2.0.2 / xlwt 1.3.0 全项目 744 passed / 0 failed / 0 skipped。阶段1至3B的冻结守卫包含在全量测试中并通过。实现状态仍为 `implementation_complete_pending_review`，未验收或冻结。

## 15. P1 事件样品隔离修订（2026-11-25，追加）

本节修正第 14 节运行内累积样品的实现缺陷：事件的 `sample_ids` 只表示该事件实际涉及的样品，绝不合并运行历史、前一事件或前一批次的样品。当前适配器不再保存累计样品集合，也不需要运行级样品统计字段。`AuditEvent` 继续负责当前事件样品编号的校验、去重和排序；项目/批次默认上下文规则保持原接口行为。

`operation(..., sample_ids=())` 只在该次调用内传递已知输入样品，供开始、失败及缺少结果元数据的完成事件使用。清洗取当前 TraceTable 的记录，CBE 取当前输入行，QC 取当前输入数据，诊断取当前 QualityReport；重复确认取本次 resolutions，配对确认取本次 issue。完成事件仍使用本次真实结果和调用方本次显式提供的样品集合。导入、布局和导出没有可靠样品来源时为空；配对开始事件可使用本次显式传入的 sample_ids，追溯构建完成事件使用新生成记录。BDL 汇总只关联本次 BDL 样品，明细只关联该明细分批中的样品；单位确认只关联当前确认记录。

未修改 model/store、数据库 schema、既有事件或正式 CBE 门禁。既有 payload—event_samples 校验、查询前完整链核验和 JSONL 独立验证继续生效。历史上已经写错的事件不能靠重算哈希识别其业务语义错误，本修复不改写或清理这些历史事件。

新增 `tests/test_audit_sample_isolation.py` 20 项回归：连续事件、连续批次、多样品和无样品事件、模型校验、操作成功/失败、S1 清洗至 S5 诊断、BDL/确认隔离、导入/布局/追溯/导出、payload/索引/查询/JSONL 一致性，以及索引增加/删除/改绑检测。当前专项 104 passed；守卫另计 7 passed；默认全量 762 passed / 0 failed / 2 skipped，离线全量 764 passed / 0 failed / 0 skipped。原 84/91 和 742/744 结果保留为上一版历史记录。当前状态仍为 `implementation_complete_pending_review`。
