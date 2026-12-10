# Stage 4 下一部分完整设计：批次2——追溯、清洗、BDL、单位与重复确认

原设计日期：2026-11-26；R2修订日期：2026-11-27。状态：`design_revised_pending_user_approval`（T003授权的R2增量修订，M4–M6）。**只有设计授权，没有编码授权。**

本文以当前源码、8份基线、既有实施计划及批次1验收证据为输入。用户是唯一决策者；Codex负责设计与后续获准开发；DSH是唯一独立验证者；Claude不参与。本文件不修改任何既有方案、基线或验收决定。 R1已回应DSH首轮10项意见；本次只整合T003的M4–M6及受其影响的语义、测试设计与交接说明，不构成实施批准。

## 目录

- [1. 名称、目标与范围](#1-名称目标与范围)
- [2. 核实结果、历史差异与本轮检查边界](#2-核实结果历史差异与本轮检查边界)
- [3. 当前真实接口与代码位置](#3-当前真实接口与代码位置)
- [4. 数据结构与新增接口契约](#4-数据结构与新增接口契约均未实现)
- [5. 模块边界与依赖](#5-模块边界与依赖)
- [6. 数据流、状态与失效](#6-数据流状态与失效)
- [7. 缺失与BDL政策](#7-用户本轮明确决定的缺失与bdl政策)
- [8. 持久化、数据库与审计](#8-持久化数据库与审计)
- [9. 人工确认与正式计算边界](#9-人工确认与正式计算边界)
- [10. 异常、恢复与界面](#10-异常恢复与界面)
- [11. 测试设计](#11-测试设计全为计划未执行)
- [12. Windows验收动作](#12-用户在本机windows的验收动作)
- [13. 风险与需用户决定事项](#13-风险与需用户决定的事项)
- [14. 未来开发顺序与文件范围](#14-未来开发顺序与预计文件范围)
- [15. 阅读清单与交付核验](#15-本轮实际阅读清单与交付核验)

## 1. 名称、目标与范围

准确名称来自 `STAGE4_IMPLEMENTATION_PLAN.md` 第3节：**批次2：追溯、清洗、BDL、单位与重复确认**。不是完整Stage 4，也不是公式配对或计算批次。

用户将能在已导入批次中核对来源、保存临时推断或正式确认、建立真实单元格追溯、明确选择BDL方法、核对单位，并针对具体重复事件选择一个既有来源或明确不参与。所有写操作经应用服务、审计和候选发布；不能编辑浓度数值，不能撤销旧确认。

| 契约 | 范围 |
|---|---|
| 输入 | 当前有效项目/批次/版本，原件副本及完整SHA256，sheet，人工映射与行集合，真实操作者和依据，显式BDL方法，适用时的ND检出限依据。 |
| 输出 | 版本化TraceTable、CleaningResult、真实DetectionReport、结构化确认/政策记录、只读展示DTO、命令与审计关联；允许输出“仍有未解决问题”。 |
| 与批次1衔接 | 读取 `import_parse.snapshot`、`import_mapping`，核验而不把 `status=completed` 当正式科学确认。0.2.1候选原包、历史快照与审计不改写。 |
| 与批次3衔接 | 提供同版追溯、分析候选值、单位、未解决问题和依赖身份；批次3仍须公式/配对检查及唯一正式CBE入口。批次2不承诺“可以计算”。 |
| 排除 | 配对和公式依据确认、CBE、QC/诊断页面、完整审计页面/导出、人工数值覆盖与撤销、自动修复/迁移、Stage 5与AI服务。 |

## 2. 核实结果、历史差异与本轮检查边界

### 2.1 当前状态与版本身份

- 批次1候选 `stage4-batch1-import-0.2.1` 保留，交接状态为 `implementation_complete_pending_final_acceptance`，尚未正式冻结。
- `BASELINE_STAGE4.json` 实际 `baseline_version=0.2.1`，`implementation_status=batch1_implementation_complete_pending_review`，`formal_acceptance_record=null`。不改字段来迎合交接措辞。
- Stage 3A/3C的权威来源是 `formal_acceptance_record.status`，3B是 `formal_acceptance_addendum.status`，均为 `accepted_and_frozen`。Stage 3整体仍在进行中。
- 原候选ZIP：162,013字节，SHA256 `0682CE337EE0540D55EA0CE5900A0AA57C342B83AE5B9E3DB961FF04E60100F3`。
- Stage 4基线SHA256 `DEC00B4C77D080B3C9B3EE974B24854A7AB31F7EAD14881FADCCC1E4D320D4CE`。

### 2.2 差异清单及处置

| 编号 | 实际差异 | 本设计如何处理 |
|---|---|---|
| C01 | PROJECT_CONTEXT及若干早期设计仍写Stage 4未启动、导入未接入；后续实施附录/代码/基线已有批次1。 | 保留历史；本文区分旧描述、当前实际能力和拟新增能力，不据旧段落否认现有实现。 |
| C02 | 旧批次2计划笼统写“未知检出限0/1/2均无替代”；冻结代码明确区分 `<检出限`、ND、破折号。 | 已提交用户决定；用户本轮明确批准更严格应用政策，见第7节。只规划非冻结适配，不修改冻结实现。 |
| C03 | 旧总体发布规范允许失败/阻断状态候选；当前 `ProjectRepository.inspect()` 要求终结事件为success，`publish()`异常即锁写。 | 下一批建议沿用当前保守实现：预校验错误无写入；启动后异常不发布并锁写；不擅自实现“失败候选正常发布”。若要支持后者需另行批准。 |
| C04 | `software_identity()`覆盖所有application/*.py、指定的requirements-stage4-batch1.lock.txt和除BASELINE_STAGE4.json外的BASELINE文件及其登记文件；新增应用模块/基线即可使旧项目身份不匹配，inspect返回state=None。 | 不绕过身份校验。旧项目接续方式和登记方式列为D01/D02待决，不能声称兼容打开。 |
| C05 | 旧测试计划提出安装时使用 `--require-hashes`，当前精确版本锁没有wheel哈希。 | 规划独立wheel SHA清单和散列锁验证；生成/验证前不宣称现有锁已经支持该参数。 |
| C06 | 3C基线正式记录的部分中文字段已有乱码，status和验收文件引用可读且摘要匹配。 | 仅报告，不修复冻结JSON；范围依据可读的正式验收文档，不推测损坏文本。 |

C01是文档时点差异；C02已有本轮用户决议。D01/D02以及任何不同的失败发布方案必须由用户决定，不能把本文建议当批准。

### 2.3 原设计轮实际执行与未执行（保留历史）

原设计轮读取源码/测试与文档，运行 `inspect.signature`，调用纯函数探查12种BDL组合，核对8份基线中84条当前文件哈希引用（70个不同路径），全部匹配。这里只是只读身份核对，**没有执行pytest或冻结守卫测试**。

运行接口核对的解释器为项目外 `outputs/stage4_batch1_2026-11-26/venv314/Scripts/python.exe`，实际Python **3.14.6**；元数据：pytest 9.0.3、pandas 3.0.3、numpy 2.4.6、openpyxl 3.1.5、Streamlit 1.58.0、xlrd 2.0.2、xlwt 1.3.0。本轮没有建环境、安装依赖、联网或启动服务，也没有重新验证该环境“干净”。交付目标仍仅Python 3.14.x，不声明3.12/3.13兼容。

历史证据：Codex全量839/0/0；DSH A轮启动/健康检查通过，B轮23 PASS/0 FAIL。均不是本轮新运行结果。DSH venv有sitecustomize补丁；AppTest不等于浏览器验收。原件导入的9项历史脚本断言也不是本轮重测。真实浏览器/F5/中断/离线重装/故障注入等缺口按第11节补验。

### 2.4 DSH首轮复核与本次R1修订

依据 `02_回复/S4_NEXT_PART_设计复核_2026-11-26.md`。DSH结论为可进入用户审批、需增量修订；未发现P0，提出2项P1、5项P2、3项P3。用户授权本次修订三条必修并同批处理其余建议；没有授权编码。以下是**设计文本处置**，不是实现或测试通过结论。

| 复核编号 | 本次处置与章节 |
|---|---|
| P1-1（必修1） | §4.3、§7.1明确PreparationService及共享政策入口前置拒绝ND+方法0；§11 U04/U05/U07要求绕过UI直接调用仍拒绝、无新增审计或意图。 |
| P1-2（必修2） | §10、§11 F06、§12、§13 D01改为旧项目文件保留，但新代码身份下state=None、不显示内容；旧内容须原0.2.1完整环境查看。 |
| P2-4（必修3） | §13 D02说明两条登记路径都因新增application模块改变身份，均不能保住旧项目可读性；D02只决定基线/守卫组织。 |
| P2-1 / P3-3 | §7.0增加冻结识别边界；§11 U10及§12列明ND.、未测、<DL、<LOD保持non_numeric，不猜作ND。 |
| P2-2 | R1按原trace_id和精确issue_type重组；R2的§7.1/§11 U08限定为非BDL解释dash，正式表注ND另走ND。 |
| P2-3 | §7.1、§12明确混合ND批次不能将数值BDL用0而ND留空；不自动拆批或剔除ND。 |
| P2-5 | §7.1以独立内部扫描材料和最终逐trace政策凭据隔离；§11 U09验证基准扫描值不能泄漏。 |
| P3-1 | R1保留/与／原符号；R2的§7.0进一步改为dash_unresolved，不能无依据断定缺失、不适用或ND。 |
| P3-2 | 新增15节目录锚点。 |

复核中“任意新文件名依赖锁都会改变identity”的说法需收窄：源码直接读取的是指定的 `requirements-stage4-batch1.lock.txt`；另一个名字的新锁**不会仅因是锁文件就自动纳入**。若被新基线登记/引用则可纳入；无论如何，本设计拟新增application模块已足以改变身份。该核实不改变D01结论。

本次实际重新阅读上述复核报告和相关冻结/应用源码，进行只读哈希核对与BDL纯函数边界探查，证据在R1外部交接目录。没有pytest、AppTest、浏览器、启动、安装或业务数据库操作；§2.3中的接口85项、原12种探查、历史839/23等均保留原轮次，不冒充本次重跑。

### 2.5 T003的R2增量与来源边界

本次只补M4（未定义破折号不直接归缺失）、M5（表注/数据字典证据）、M6（八类检测状态与检出率口径），保留M1–M3和S1–S5的护栏；§7、§11及§12中的旧破折号措辞同步收敛，不能将R1的“全部dash=missing”继续当当前政策。R1历史记录与探查证据保留，不重写成R2执行结果。

输入为T003、DSH首轮/R1两份报告和《BDL处理规则调研与政策建议.md》§1、§4第2/8条。调研SHA256：`D29829762B280FDD5AD96C6BA88B2051E6686A15618CB83F620DB229B4E398CB`。本轮未重新下载或独立核实其中引用的标准原文；这里采用的是用户明确授权的项目设计政策，不声称“已核实标准要求”。

## 3. 当前真实接口与代码位置

以下签名经原设计轮运行时核对并阅读实现（R2未重新导入模块）；无注解返回类型由return路径确认。行号对应0.2.1工作树，完整签名见外部 `interface_and_hash_evidence.json`。异常列列出相关显式异常，文件系统/依赖异常仍可能传播，未逐一注入。

| 现有接口及位置 | 返回与异常 | 复用方式与限制 |
|---|---|---|
| `application/service.py:192` `ProjectService.get_import_view(batch_id)` | 分离dict；ValidationError/ProjectBlockedError等 | 取当前snapshot/mapping，不信任浏览器上传的报告。 |
| `application/service.py:205` `preview_mapping(batch_id, settings, *, column_fields=None)` | dict；ValidationError | 只读候选；未提交不改变权威数据。 |
| `application/service.py:214` `confirm_mapping(batch_id, settings, column_fields, decisions, *, command_id, expected_revision)` | CommandResult | 仅有三种basis；不能通过它保存provisional并伪称正式确认。 |
| `io_excel.py:296` `read_workbook(path, *, engine=None)` | WorkbookRecord；ExcelReadError及其缺文件/格式/损坏/引擎子类 | 从SHA核验的只读副本读取；不执行公式。 |
| `trace.py:424` `build_traces(sheet, *, file_sha256, ion_columns, header_texts, mapping_methods, sample_ids, unit_by_column=None, detection_report=None)` | TraceTable；TraceIdFormatError | 直接传**有效人工映射和明确行号**，不是重新自动识别。 |
| `trace.py:247` TraceTable及其 `query/query_all/resolve_duplicates` | CellTrace或None/tuple/新TraceTable；DuplicateSampleError、ValueError | query不替用户选择；全量来源保留。跨来源确认优先下述事件接口。 |
| `core/cleaning.py:318` `clean_records(traces, *, bdl_method=0, batch_id=None, unit_status=None, unit_confirmed_values=None, unit_confirmed_by=None, unit_confirmed_at=None, mapping_report=None, detection_report=None)` | CleaningResult；TypeError/ValueError/UnitError | 必须显式传真实batch；应用政策适配见第7节；不使用默认方法0。 |
| `core/cleaning.py:107,146` `detect_bdl(raw_text)`、`bdl_replacement_value(detection, method=0)` | BdlDetection、(value或None, reason)；非法方法ValueError | 仅复用解析和数值限值替代公式，不能把其默认政策当新应用政策。 |
| `core/duplicate_utils.py:177` `resolve_duplicate_events(trace_table, resolutions, detection_report=None)` | 单表/字典/tuple按输入形状；ValueError | 在候选中按DuplicateEventResolution处理；支持部分事件确认，来源不得含糊。 |
| `detection_report.py:149` `DetectionReport.mark_resolved(*, sheet, sample_id, ion, error_type='DUPLICATE_SAMPLE_ION', confirmed_by, note='', event_id=None)` | bool；空确认人ValueError；不唯一/不存在返回False | 只在候选、真实用户确认后精确调用并检查True；不能“全部解决”。 |
| `audit_trail/adapter.py:60` `AuditAdapter.record(event_type, *, status='success', parent_event_id=None, details=None, **fields)` | StoredAuditEvent；AuditValidationError/存储异常 | 显式补齐当前project/batch/sample/object；事件不继承历史样品。 |
| `audit_trail/adapter.py:179` `record_bdl(cleaning_result)` | tuple[StoredAuditEvent,...] | summary/detail一组原子追加，summary为批次级，detail只关联本分批样品。 |
| `audit_trail/adapter.py:220` `record_external_confirmation(confirmation)` | StoredAuditEvent；未真实resolved/confirmed_by时AuditValidationError | 可观察真实确认；不调用mark_resolved。需要额外上下文时用record显式组合，避免同动作双记。 |
| `application/repository.py:163` `ProjectRepository.publish(*, project, command_id, fingerprint, batch_id, object_id, started_type, terminal_type, build_state, expected_revision, initial=False, sample_ids=(), audit_details=None)` | CommandResult；ValidationError/StaleRevisionError/PublicationError | 当前无候选审计钩子、终结object_type固定，尚不是下一批通用发布器。 |
| `application/storage.py` `atomic_json/replace_file/write_new_json/canonical_bytes` | 写文件或规范JSON bytes | 有限替换重试和复读复用；没有跨SQLite/文件原子承诺。 |
| `application/audit_facade.py` `checked_store/adapter_for` | 已检查AuditStore/AuditAdapter | 打开前检查已有库schema=2及结构、全链；不自动新建替代库。 |
| `core/consistency.py:651` `compute_cbe_verified(source_df, units_map, df_meq, thresholds=None, *, trace_table=MISSING, detection_report=MISSING, **cbe_kwargs)` | VerifiedCBEResult；MissingContextError/UnconfirmedIssueError/TraceCoverageError/MeqConsistencyError等 | 是后续唯一正式计算入口，本批UI/业务不接计算。MISSING为真实哨兵，不是可传字符串。 |

`AuditAdapter.build_traces(workbook,sheet,layout)` 只按layout取列、范围和单位，不能直接承接批次1排除行及人工冲突选择；`clean()`拒绝非None的DetectionReport；`resolve_duplicates()`拒绝报告且不是跨来源入口。因此拟采用 **AuditAdapter.record + 冻结业务原语**，不修改3C、不伪造包装参数。

## 4. 数据结构与新增接口契约（均未实现）

### 4.1 身份、内容与状态分离

- Context：project_id、batch_id、audit_run_id、file完整SHA、sheet、expected_revision、command_id、actor；服务从磁盘推导身份，校验调用方提供的ID。
- 行身份：完整SHA + sheet + Excel行号。sample_id是业务编号，不能替代行身份；重复编号保留所有行。Trace ID沿用冻结格式，另附完整SHA防止把12位前缀当完整来源身份。
- 对象身份：输入指纹表示语义依赖；object_id为命令预分配的候选对象UUID，开始/完成一致；artifact_sha256是实际快照内容摘要。三者分开，不把含时间的结果哈希当幂等键。
- 来源类型沿用measured/formula_derived/BDL_replacement等；人工确认是状态轴，不把确认后的派生值改成“原始检测值”。

### 4.2 结构化确认模型

拟新增 `ReviewRecord`，存于新快照，而不是修改历史事件：

| 字段 | 明确含义 |
|---|---|
| review_id / target_ref | 独立ID；目标为mapping摘要、单位列或确切问题/trace；包含batch、sheet、来源摘要。 |
| review_state | `unreviewed`、`provisional`、`user_confirmed`；旧映射无新状态时只读投影为 `legacy_unclassified`，不回填旧数据。 |
| basis_type | `original_detection_record`、`laboratory_statement`、`user_formal_review`、`temporary_inference`，与reason分开。 |
| actor / recorded_at / reason | 真实操作者、应用记录时间、去空格后至少5字理由。 |
| evidence_refs / decision | 引用§4.4的evidence_id、完整source_sha256及原文定位；引用必须覆盖当前sheet/列/目标trace。decision明确选列/单位/行排除/来源选择或标记解释；不自动采信比值线索。 |
| input_fingerprint / supersedes_review_id | 绑定当时输入；新真实确认可引用旧provisional，旧记录仍原样存在，不是修改它的状态。 |

规则：temporary_inference只能对应provisional；user_confirmed必须有用户本次明确动作和非临时依据；实验室说明或原始记录仅是依据，读取到它们不自动构成用户确认。服务拒绝“临时依据+正式状态”，也拒绝只靠reason中的provisional字样决定放行。

Review按目标分别保存：版面/选列/排除行的正式核对与单位核对是不同目标。用户可正式核对结构、同时保留单位待确认；这时可建追溯和产生带单位问题的清洗报告，不能计算。新应用结构投影只复用propose/map_headers等识别原语并验证明确选择，不为了满足批次1confirm()“所有单位齐全”的要求而伪填单位/勾选units_confirmed。

旧0.2.1 `completed`、`mapping_confirmed=True`、`basis_type=用户核对`和actor字段都不足以自动升级。DSH测试项目仍是测试证据，不导入正式业务项目。再次正式确认产生新记录和新审计，不能修补旧SQLite。

### 4.3 拟新增服务入口

统一由拟新增 `PreparationService(path, *, actor)` 接入；UI不直调底层。写命令一律带 `command_id, expected_revision`，返回现有CommandResult形状或明确异常；只读查询返回分离DTO。名称是设计，不宣称当前已存在。

| 拟新增接口 | 输入 → 输出 / 约束 |
|---|---|
| `get_preparation_view(batch_id)` | 当前版本 → 步骤、有效输入、结构化确认、问题和只读记录；查询不写审计。 |
| `save_mapping_review(batch_id, review, *, command_id, expected_revision)` | 当前映射候选及ReviewRecord → 新版本；provisional只存草稿、不触发底层确认；结构和单位分目标校验，不假称调用批次1confirm()即可接受缺单位。 |
| `build_trace_artifact(batch_id, *, command_id, expected_revision)` | 有正式确认的映射/行集合 → 原始TraceTable和真实问题报告；单位仍可待确认，不能伪造表头单位。 |
| `run_cleaning(batch_id, policy, *, command_id, expected_revision)` | 当前追溯、显式BDL方法及已有正式单位依据 → CleaningArtifact；服务先调用共享政策校验，ND（含经正式表注确认的dash=ND）+方法0直接抛现有ValidationError，先于基础扫描、意图和审计；不依赖UI。未知ND在方法1/2可生成带阻断结果，不是计算许可。 |
| `confirm_unit(batch_id, target, review, *, command_id, expected_revision)` | 明确列/离子/当前问题+正式单位依据 → 候选重建及审计；不是任意浓度换算或覆盖。 |
| `confirm_duplicates(batch_id, decisions, *, command_id, expected_revision)` | 一组确切event_id、selected_trace_id或明确None、正式依据 → 新追溯解析/候选报告；不得影响其他来源同名样品。 |
| `get_preparation_cell_details(batch_id, trace_id, *, revision_id)` | 当前/指定历史对象 → 原格、解析、派生、确认、相关审计；指定版本不符须显式拒绝或显示历史标签。 |

无“确认任意问题”万能入口；`<检出限`、缺数、Na_K不能靠勾选解决。未知ND检出限依据通过policy中逐trace的结构化项目提交，不新增冻结函数参数。该记录只解释ND，不改原始数值；仍须真实依据和正式确认。

### 4.4 表注 / 实验室说明 / 数据字典证据（拟新增，M5）

拟在应用快照的 `preparation.evidence_records` 保存不可变的 `ReportNoteEvidence`；这不是冻结解析器的新参数，也不承诺自动读取Excel脚注、PDF或颜色。初版由用户录入并核对原文片段，应用核对来源文件实际字节的完整SHA256；哈希证明文件身份，不证明片段录入准确或实验室解释正确。

| 字段 | 约束 |
|---|---|
| evidence_id / evidence_kind | 独立ID；report_note、laboratory_statement或data_dictionary，不与Review确认状态混为一谈。 |
| source_file / source_sha256 | 来源文件名/项目内原件引用及完整64位SHA256；从实际可读来源计算并比对，不能用手填摘要冒充核验。不得覆盖原件。 |
| applies_to | 目标数据文件完整SHA256、明确sheet名称及Excel列号集合；必要时收窄行/trace范围。不能把一个文件/列的说明推广到其他批次、sheet或离子。 |
| original_excerpt / source_locator | 表注或数据字典原文片段；定位为sheet+单元格范围或文档页/条目；保留原文，不自动改写为“确认”。 |
| recorded_by / recorded_at | 实际记录人和记录时间；记录人不自动等于正式确认人。 |

`ReviewRecord.evidence_refs` 的单项示意：`{"evidence_id":"E-note-01","source_sha256":"<来源文件完整64位SHA256>","source_locator":{"sheet":"Sheet1","cell_range":"A36:D36"}}`。示意不是实际证据或伪造的SHA。服务须在同一候选中解析到对应证据对象，并校验其SHA与目标适用范围；无记录、缺SHA、范围不符或相互冲突时不得采信，也不得自动选一个解释。

证据登记与Review随拟议的 `save_mapping_review(..., review, ...)` 等目标核对命令提交为同一候选，提交数据包含Review及其引用的新增evidence_records；不新增独立无审计写入口。标记解释以确切目标trace/列为Review目标，decision记录“未检出/未测或缺失/不适用”等原文支持的结论。仅有文件或provisional记录不能改变有效检测语义；须当前输入下真实 `user_confirmed` 动作才采纳。未定义、冲突或临时解释均保留待核实。

修改说明必须新建证据/Review、引用旧ID并触发下游失效；不覆盖旧快照和审计。证据原文、来源SHA、适用范围和有效Review均进入输入指纹并随快照往返；审计details记录这些引用和前后语义，不增加SQLite字段/事件类型。原始CellTrace与冻结detect_bdl返回不改写。

## 5. 模块边界与依赖

| 拟新增模块 | 职责 | 依赖 |
|---|---|---|
| `application/preparation_models.py` | ReviewRecord、CleaningPolicy、Artifact/问题DTO；schema和允许状态 | 只依赖标准库和现有分离DTO。 |
| `application/confirmation_policy.py` | 确认状态、目标/依据校验；禁止临时推断充当正式确认 | models；不写数据库、不调用mark_resolved。 |
| `application/cleaning_policy.py` | 第7节缺失/ND/numeric BDL政策适配 | 冻结解析/清洗函数、公开数据类；不改CellTrace。 |
| `application/preparation_codecs.py` | 明确字段编解码、类型标记、内容/版本验证 | models及冻结公开构造器；无pickle、动态导入或任意类实例化。 |
| `application/preparation_workflow.py` | 前置条件、依赖指纹、失效及重复确认投影 | policy、codecs；不重写CBE或QC规则。 |
| `application/preparation_service.py` | 唯一新服务门面，候选构建和调用编排 | 以上模块、现有仓储/锁/审计外观。 |
| `pages/2_清洗与确认.py` | 表单和只读详情 | 只调用application；新页面不会因渲染自动执行业务。 |

发布器需要最小扩展候选审计钩子、真实object_type和artifact摘要检查；未来预计涉及 `application/repository.py`，不是修改冻结3C。仍只有四步协议，不增加恢复引擎。**这项未来改动必须单独获得实施范围批准**，当前不动该文件，不通过绕过require_writable/inspect来接续旧项目。

依赖顺序：状态/codec契约 → 发布钩子与身份决策 → 追溯 → 清洗政策 → 单位/重复确认 → UI → 综合验证。契约稳定后，codec、政策及UI草案可分支推进；实际开发只有Codex一位写者，DSH只做独立验证，不改变四方分工。

## 6. 数据流、状态与失效

```mermaid
flowchart TD
    A[有效导入snapshot及人工映射] --> B[结构化正式核对]
    B --> C[按真实行列建立原始TraceTable]
    C --> D[冻结清洗原语与应用政策适配]
    D --> E[候选CleaningResult及DetectionReport]
    E --> F[逐事件单位或重复确认]
    F --> G[同版本分析候选与未解决问题]
    G --> H[未来批次3：公式配对及正式门禁]
    P[临时推断或旧未分类记录] --> Q[草稿展示；不能充当正式确认]
```

步骤状态：`not_started → running → completed/awaiting_confirmation/failed`；任何已生成结果在依赖改变时转 `invalidated`。running只用于在途命令；完成审计、指针未切换时不能显示completed。依赖不满足时显示blocked，但前置阻断不一定要产生写命令。

| 步骤 | 人工/进入条件 | 失败与审计 |
|---|---|---|
| 映射正式核对 | 逐冲突、单位与排除行按实际范围确认；草稿无默认正式勾选 | 预校验拒绝无副作用；manual_confirmation_started/recorded只记真实动作。 |
| 追溯构建 | 正式有效映射、原件SHA、行/列边界可核验 | trace_build_started/completed；缺/重复保留，解析异常不发布。 |
| 清洗 | 显式政策；可保留缺单位、ND未知等问题 | data_cleaning_started/completed，BDL summary/detail；完成表示清洗输出已保存，不表示问题全解决。 |
| 单位确认 | 明确来源/适用离子、原单位和确认单位、正式依据 | 新候选重建，不改raw_unit；必要真实确认与终结审计成功后发布。 |
| 重复确认 | 当前event_id匹配完整冲突trace集；选择确在集合中 | 精确候选解决两类重复报告项；其他重复仍阻断。 |

上游SHA/sheet/样品列/列选择/行排除变化，追溯和全部下游失效；单位/BDL方法/ND依据/重复选择变化使清洗及后续依赖失效；确认由临时转真实也必须产生新依赖指纹。历史结果只读标“已失效”，不能作为当前输入。配对/CBE/QC/诊断在本批仍为not_implemented，不能伪造已有结果再标通过。

指纹包括project/batch、来源完整SHA、sheet、有效行列顺序、映射摘要、单位/Review内容、表注/字典原文与来源SHA/适用范围/解释Review、BDL政策版本/参数/ND依据、重复选择与适用软件/schema身份；不包含随机对象ID、执行时间或UI选择。先校验同command输入一致，再比较expected_revision；同批同指纹且结果当前有效时复用，审计不重复。进行中/失败意图不能当幂等成功。

## 7. 用户本轮明确决定的缺失与BDL政策

政策名建议 `application_missing_nd_policy_v1`；它只定义下一批应用行为，**不改变冻结core的历史语义**。以下分支必须独立建模、独立测试，不能统称“无具体限值”。

| 原始类型 | 应用行为 | 数值/确认要求 |
|---|---|---|
| 已确认缺失（表注明确为未测/缺失并正式核对，或空白/纯空格） | `missing`，保留原文、缺失原因及适用证据；不属于BDL | 所有方法含0均不得生成analysis_value或替代值；不是0，也不能用户勾选后凭空补数。 |
| 未获明确解释的破折号类（—、–、−、-、--、---、/、／、－） | 独立 `dash_unresolved`；界面显示“请核实原表注”，不是missing | 任何方法都不产生数值，不进BDL明细；正式表注明确“未检出”后走ND分支，明确“未测/缺失”后归missing。 |
| ND/未检出等非检出标记，无具体限值 | `nd_without_limit`，保留为BDL和待补充依据 | 任何方法均无数值；方法0明确拒绝。 |
| ND且有明确、有限正数检出限及单位/证据 | `nd_with_limit`，记录该限值来自外部依据，不伪称原格解析得到 | 只允许明确选择方法1或2，分别DL/2或DL；0即使给了DL也拒绝。临时推断的DL不够。 |
| `<0.05`等带数值BDL | 保留原文与独立替代标识，按既有数值限值算法 | 方法0/1/2均需显式选择；0为BDL替代0，不是缺失填0。 |
| 字面 `<检出限` | 原冻结unknown_limit能力保持 | 0/1/2都无替代值；本批不把ND外部限值入口泛化给此类型。 |
| 原始数值0 | 正常原始数值 | 不混同缺失、ND或BDL替代。 |
| 公式/非数值/负值 | 沿用原问题，保留公式及缓存身份 | 不借缺失/BDL政策解除公式确认；公式无缓存不能执行公式补值。 |

破折号集合覆盖冻结detect_bdl的dash类；没有已正式核对的表注定义时保持dash_unresolved，单独保存原始标记和解释状态。空白/纯空格按本项目政策归missing，不由空白反推ND。有明确表注及正式Review时，dash=未检出走ND分支（无DL仍无数值、有正式DL仅方法1/2），dash=未测/缺失归missing，明确不适用则记录not_applicable且无数值；这不是单凭符号生成数值的许可。ND token仍以冻结nd_en/nd_zh为解析依据，表注解释另存应用语义；未知符号保持non_numeric，不能随意扩展识别白名单。遇公式应先遵守公式分支，不能只看显示文本将公式伪装成ND或实测值。

### 7.0 冻结识别边界与应用分类白名单

依据 `core/cleaning.py:76–143` 的实际集合、正则和分支。冻结函数先做NFKC、去首尾空白；英文ND再转小写；**只把其返回的token_type当白名单依据**，不改冻结集合、不用宽泛子串匹配扩展政策。

| 原始输入/归一化范围 | 冻结detect_bdl结果 | 本应用处理 |
|---|---|---|
| ND、nd、N.D.、N.D、N/D、not detected、non-detect、non detect（英文不区分大小写） | nd_en / is_bdl=True | 独立ND分支，方法0禁止；有正式DL才可1/2替代。 |
| 未检出、未测出、低于检出限、低于检测限 | nd_zh / is_bdl=True | 同上；“未测”不在此集合。 |
| —、–、−、-、--、---、/；全角－与／经NFKC对应-与/ | dash / is_bdl=True | 无正式表注时dash_unresolved、is_bdl=False；按§4.4核实后再分流missing/ND/不适用，原文不改。 |
| <0.05、<=0.05、≤0.05及冻结正则支持的小数/科学计数法 | less_than / limit_parsed=True | 数值BDL；由明确方法替代，不等于缺失。 |
| <检出限、< 检出限 | unknown_limit / limit_parsed=False | 三种方法均无替代，不泛化ND外部DL接口。 |
| **ND.、未测、<DL、<LOD** | is_bdl=False、token_type=None | 原格解析为非数值时保持non_numeric/待核对，不模糊匹配为ND或数值BDL。 |
| None、空串、纯空白 | is_bdl=False、token_type=None | missing；任何方法不补0。 |
| 原始0、0.0、12.5 | is_bdl=False、token_type=None | 正常数值，保留原值；detect_bdl本身不负责数值解析。 |

`/`、`／`同属dash集合；无定义时必须是dash_unresolved，不能直接当missing、ND或已确认不适用。只有§4.4有效证据及真实正式Review才能改变应用语义。ND.、未测、<DL、<LOD等在冻结解析中仍为non_numeric；表注可以提供单独的待核对解释依据，但不使冻结解析器突然认识它们，本批不新增这些变体的数值解析/替代能力。


### 7.1 非冻结适配方式

现有clean_records没有 `detection_limits` 参数，且method0会为ND/dash产生0；不能直接按用户所选方法对全表调用。建议在新的cleaning_policy中：

0. **服务层前置拒绝**：拟新增共享内部校验 `validate_cleaning_policy(traces, policy)`，由 `PreparationService.run_cleaning()`在进入发布器前调用，政策适配入口亦复用同一校验。扫描当前批次实际纳入清洗的非公式TraceTable记录；若policy.method==0，且（冻结detect_bdl返回nd_en/nd_zh，或有效正式表注明确当前dash为ND），直接抛现有 `application.errors.ValidationError`，包括已经提交外部DL的ND。policy须携带按§4.4校验的当前有效解释投影，不能仅检查原始token而漏掉表注ND。UI禁用只是辅助。拒绝先于clean_records、候选构建、意图、业务/BDL审计和指针写入；审计事件**不增加**，空测试库仍为0，不修改旧记录。公式优先，参考列/已排除非样品行不作为清洗输入。不得用未知文本猜测ND。
1. 校验通过后，对原始TraceTable调用冻结clean_records的**内部基础扫描（显式method1）**，传真实batch与明确单位输入、不传DetectionReport。这一步对dash/未知ND不产生数值，但会为数值BDL `<0.05`产生0.025；所以“安全”仅指不产生缺失/ND替代0，绝非最终可发布结果。内部材料暂名 `_base_scan_only`，不能作为返回或发布对象。
2. 根据原始非公式文本及当前有效证据独立区分missing、dash_unresolved、ND、numeric BDL、unknown_limit；原始token、§7.3检测状态及数值政策分开保存，不能用空值判断检测状态。将扫描结果包装为应用私有 `BaseScanMaterial`，类型上不接受为CleaningArtifact；不可将该对象或其records直接返回、序列化为最终结果或传给record_bdl。异常路径只能抛错，禁止提前return基础CleaningResult。基础扫描中暂时不合政策的问题分类不发布/审计。
3. 新建本次应用输出记录：missing与dash_unresolved均保持None、is_bdl=False，但前者为缺失、后者为标记待核实；正式表注确认的dash=ND与原ND一起进入ND分支，ND无限值保持None且未解决；ND有真实依据时，以公开BdlDetection构造器承载“外部已核实DL”，再调用公开bdl_replacement_value的1/2算法；numeric BDL按显式方法调用同一算法。原始CellTrace、raw_text不改；外部限值来源存在独立PolicyDecision中。
4. 构造新的CleaningResult，bdl_method记实际应用方法，不混用一个假全局方法；本版采用**每批一个显式方法**，含ND时方法0禁止，ND仅在1/2及限值依据齐全时能替代。实际限制：同批含 `<0.05`与ND时，不能表达“前者替代0、ND保持缺失”；方法0整次命令拒绝，方法1/2下数值BDL分别为0.025/0.05，ND无有效DL仍为空。须在提交前说明限制，不自动拆批、删除ND行或悄改成方法1；本批没有拆批能力，逐trace方法需未来独立设计/批准。
   最终结果由专用构造步骤新建每条CleaningRecord与CleaningResult；在应用CleaningArtifact旁存逐trace的PolicyDecision凭据（branch、policy_version、method、依据）。**不向冻结数据类增字段**。发布/返回入口使用显式运行时校验（不用可被-O关闭的assert）：记录与凭据trace_id集合、数量和唯一对应一致，每条分支/方法/数值相符；最终result/record不得是基础扫描对象的同一实例。校验失败抛ValidationError，不允许返回基础对象兜底。仅加私有变量名不足以满足该护栏。
5. 重新组合真实issues：以本次输入trace_id为键，排除公式后识别原始dash集合 `D`，再用当前有效正式证据区分 `D_non_bdl`（未定义、确认缺失或确认不适用）和 `D_nd`（正式表注确认ND）；仅当 `issue.trace_id in D_non_bdl` **且** `issue.issue_type == 'UNPARSEABLE_BDL'`，才剔除该基础扫描产生的BDL提示。当前冻结扫描对dash方法1生成的就是这个确切类型；不得按含“BDL”的消息文本、按样品/离子或按整类severity批量删除。没有trace_id的单位/重复/合并列提示全部保留，公式及其他trace的UNPARSEABLE_BDL同样保留；若以后遇到无法归属的新类型，停止并报错，不能猜删。
   对D_non_bdl的最终CleaningRecord设analysis_value=None、is_bdl=False、is_bdl_replacement=False、detection_limit=None、bdl_method=None、bdl_replacement_value=None，清除基础BDL issue_detail；missing可用现有value_type='empty'、issue_type='EMPTY_VALUE'。dash_unresolved在应用旁表和独立未解决解释问题中保存，不能标成已确认缺失；候选DetectionReport可通过现有公开ConfirmationItem/add记录应用问题（conflicting_trace_ids指向原格，以文件SHA、trace_id和解释指纹生成稳定event_id，避免重复编号的不同格被合并），不增加冻结字段/枚举，也不把确认此问题实现成直接mark_resolved。**不解除同一记录的单位或其他真正未解决问题**。D_nd按ND是否有正式DL精确重建BDL记录/提示，不能误删它的未解决ND问题。
   ND（含D_nd）有DL、numeric BDL等其他重算分支也按确切trace_id和当前已核对的处理类issue_type重建；独立保留所有单位/重复/公式/其他异常，所有未知限值ND（含D_nd）仍应有UNPARSEABLE_BDL。从最终真实issues生成候选DetectionReport，不能先把基础扫描写入报告再批量resolved；不是修改历史报告或CleaningResult。

输出附policy_version、每条处理分支、原trace_id、外部DL/单位/依据ID和应用方法。不把“新增候选派生记录”写成“修改原始检测值”。该算法当前只有设计，尚未实现/测试；DSH重点复核issues重组是否遗漏真正阻断，以及单一方法限制是否清楚。

ND外部DL必须与该trace当前有效单位一致，不在本批偷偷换算限值；单位缺失、作用范围不明确或依据不是user_confirmed时，保留ND无数值和未解决状态。用户选择方法1/2可以保存这种有待解决问题的清洗输出，不要求造出DL才能查看报告。暂不支持同批不同BDL方法是拟议的首版限制，须随设计一并审查，不把它说成冻结接口已有逐条政策能力。

### 7.2 单位与重复的精确处理

- build_traces的unit_by_column只用**原表实际单位**；批次1用户手填单位保存在Review，经真实确认后通过clean_records的unit_confirmed_*传入，不能假装来自表头。保存原单位、确认值、人和时间；不做浓度换算。
- 单位确认影响整列时，sample_ids应列当前真正受影响样品；每个确认记录绑定真实列/离子/来源，不能用同名离子跨批复用。
- 原始TraceTable保留所有重复及原格。`resolve_duplicate_events`按event_id产生新解析；再检查候选报告对应DUPLICATE_SAMPLE_ION、DUPLICATE_SAMPLE_ID项是否确已解决，不唯一或False即失败，不扫全表确认。
- CleaningResult.query在多记录时仍会报MultipleMatchError，不因TraceTable已选来源就变唯一。分析视图必须先用已解析TraceTable.query定位selected_trace_id，再按trace_id取CleaningRecord；不能对全量清洗记录取第一条。
- 全量CleaningResult的历史issues/blocking_reasons可能仍含原重复发现。界面分开显示原始发现和候选报告/确认台账所表达的当前未解决问题，不能称冻结属性已经自动改写。

### 7.3 八类检测状态与检出率口径（M6，仅设计）

这张表是**检测语义轴**，不同于上面的原始token/处理分支表，也不同于Review状态和数值来源。拟在应用逐trace旁表记录 `detection_state`、`marker_kind`、语义依据引用与适用Review；不向冻结CellTrace/CleaningRecord增字段。`dash_unresolved`是独立处理状态，并映射为第8类的marker_kind，**不是第9种检测状态**。

| 检测状态 | 拟议状态值 | 确定依据及数值边界 |
|---|---|---|
| 定量检出 | detected_quantified | 有效定量检测记录及适用报告语义；原检测值保留，不以替代后值>0作为证据。 |
| 检出但定量不足 | detected_below_quantification | 报告明确已检出但未满足定量要求；不是ND。只保留原报告实际提供的估计值/标记，不自动补LOQ/2、不剥离限定符制造浓度。 |
| 未检出且界限已知 | nondetect_limit_known | 有效ND及逐条明确界限、单位、界限类型和来源；数值替代另受§7政策约束。 |
| 未检出但界限未知 | nondetect_limit_unknown | 有效ND但缺少可用界限；保持无数值和待补依据，禁止方法0。 |
| 缺失/未测 | missing | 空白/纯空格，或正式表注明确未测/缺失；不属于有效检测数，永不补数。 |
| 无效结果 | invalid_result | 有明确作废/无效依据；解析失败本身不能证明实验结果无效，不参与正式数值输入。 |
| 不适用 | not_applicable | 有明确不适用依据及适用范围；不能仅见斜线就断定，不生成数值。 |
| 标记含义待核实 | marker_unresolved | 未定义/冲突/未正式确认标记，包括marker_kind=dash_unresolved；保留原文并提示核实；dash_unresolved不进BDL明细、不生成数值，已有数值BDL证据按下述独立政策保留。 |

界限需保留类型（如MDL/LOD、LOQ/MQL、RL或未知）、单位、方法及依据；不把这些界限当同一种DL。`<数字`是冻结BDL解析类别，不能仅据这个格式断定“确已检测到”或“ND”；检测语义未明确时保持marker_unresolved并保留原有BDL表示，不能新增一条未实施的限定符解析器。上表“不进BDL明细”对未定义标记的适用对象是dash_unresolved等非BDL标记，不删除冻结已识别数值BDL/unknown_limit的真实BDL证据。确认ND且界限满足现有政策时才走ND数值分支；检测但定量不足不借ND方法生成估计值。

**检出率契约：**按同一分析指标、样品范围和已明确的重复来源选择计算，分子为有效定量检出数+有效“检出但定量不足”数；分母为有效检测数（这两类检出+有效ND，包含界限已知和未知）。缺失另报；无效、不适用、含义待核实以及仅有provisional解释的记录分别列数且不混入有效检测分母。分母为0时为不可计算，不写0%。不得按替代后数值是否大于0判断检出；同一条ND无论保留空值或采用允许的替代值，检测状态和检出计数均不变。

本批只保存状态/依据及上述未来统计口径；**不新增检出率统计服务、图表或页面，不启动Stage5**。表中名称和相关测试均为待实施设计，不表示现有冻结模块已提供八态模型或检出率计算。正式计算还须§9的有效Review及冻结CBE门禁，不能以状态分类替代门禁。

## 8. 持久化、数据库与审计

### 8.1 快照而非新增业务数据库

继续项目目录：project.json、intents、revisions、current.json、audit/audit.sqlite；运行数据不进源码ZIP。下一批业务对象保存到候选manifest.state中版本化的preparation段；初版优先内嵌JSON以沿用现有manifest摘要核验，不引入未受摘要覆盖的旁路文件。规模不足再单独评审外部artifact文件方案。

preparation段至少保存schema/policy版本、输入指纹、object_id、TraceTable完整记录/重复异常字段/确认选择、CleaningResult记录/issues/units、DetectionReport全部项、Review/PolicyDecision、表注/字典证据及引用、逐trace八类检测状态/原始标记/解释依据、选中来源索引、步骤状态和失效原因。metadata中的全流程audit_run_id沿用，不覆盖3A/3B未来报告run_id。

缺失None与NaN、正负无穷使用明确类型标记，严格JSON `allow_nan=False`；不能NaN→0或NaN→普通字符串。恢复用冻结公开构造器与显式字段，未知schema/多余字段/重复JSON键拒绝；不使用pickle、eval、动态getattr绕守卫。重开恢复原已存时间/确认记录，不自动重跑清洗生成“同一个旧结果”。

审计库保持schema2：metadata/events/event_samples/checkpoint_receipts。不新增列、表、event_type、迁移或直接SQL修补。checked_store先核验已有schema和结构再构造Store；checkpoint和完整JSONL沿用3C能力，但完整审计页面/导出仍属后批。

### 8.2 最简四步发布与最小扩展

1. 锁内校验当前revision和纯参数/人工动作；写不可变意图，预分配对象与终结event_id。
2. 开始审计成功后，构造完全隔离候选，包含新确认和派生对象；序列化、复读及manifest摘要核验。
3. 通过显式AuditAdapter写必要确认记录及record_bdl的summary/detail，最后写与候选摘要绑定的终结事件。
4. 同目录临时指针复读后原子替换current.json；只有切换成功才返回已发布。

现有publisher只有build_state回调，缺少在manifest确定后、terminal前传入真实候选对象的受控审计钩子。建议未来增加一个**应用内部、非UI可配置**钩子和object_type参数；失败走原PublicationError/锁写。不得把record_bdl挪到发布后，也不得直接由UI调用publisher。禁止引入自动补偿/自动重放或第五阶段提交协议。

替换复用最多4次、间隔0.05秒；暂时占用成功可发布，持续失败保留旧指针、已有审计和候选并锁写。SQLite已提交审计不能回滚成“从未发生”；候选未发布必须明确显示。没有跨文件/SQLite绝对原子性承诺。

### 8.3 事件契约

| 操作 | 既有event_type | 真实对象和参与关系 |
|---|---|---|
| provisional映射草稿保存 | layout_mapping_started/completed | object_type=mapping_draft，details.review_state=provisional、formal_confirmation=false；绝不用manual_confirmation_recorded冒充正式确认。 |
| 新真实映射/单位/重复确认 | manual_confirmation_started/recorded | Review/issue/trace真实对象，目标前后状态、依据（含表注/字典ID、SHA及适用范围）、理由、受影响样品；登记或临时解释不冒充正式确认。 |
| 追溯 | trace_build_started/completed | 候选trace对象及实际映射/行范围，开始/完成都传已知当前样品。 |
| 应用清洗 | data_cleaning_started/completed；异常data_cleaning_failed/operation_failed | 当前cleaning对象，policy版本/方法、实际记录与八类检测状态计数、dash_unresolved及依据引用，不能把无ND数据虚称已验证ND。 |
| BDL | bdl_handling_recorded | 仅在最终is_bdl记录非空时调用record_bdl，传最终应用CleaningResult；missing/dash_unresolved不进入明细；正式表注确认ND的dash按最终ND记录处理。summary全本批BDL样品，detail仅本分批。现行包装即使零条也会写summary，故服务需显式跳过零BDL调用；清洗终结事件仍记录缺失数，不改3C。 |

每事件都有真实project_id/batch_id/object_id/sample_ids；项目/运行事件才允许batch=null且样品空。业务确实没有样品时说明原因，不借上次事件填充。sample_ids是唯一编号集合，sample_row_count另记真实行数；重复编号不能靠set抹去行证据。

主终结事件记录command/revision/fingerprint/manifest SHA和已生成必要审计ID；BDL summary自带object_id可能是其内部内容哈希，不强迫改成服务UUID，在终结details记录两者关联及event_id。所有查看/选择/排序/F5不写业务审计；同确认不能外层record与专用包装重复写两次。

## 9. 人工确认与正式计算边界

provisional/legacy_unclassified可以查看和保存草稿，不能投影为confirmed_by、不能mark_resolved、不能进入正式确认后的追溯/分析路径。真实确认必须在当前输入摘要下发生；上游变化后旧确认保留历史但不能直接复用。

本批只准备输入，不调用正式计算。后续批次3必须先检查当前政策/Review均有效，再用**真实同版TraceTable与DetectionReport**调用compute_cbe_verified；应用前置检查不能替代、削弱或跳过冻结门禁。只有该调用返回才能写“正式CBE计算成功”。

空白/确认缺失永不补数，未定义破折号保持dash_unresolved、不进入正式就绪；核实表注不是填数操作，正式定义为ND时才按ND分支校验；ND无DL、`<检出限`、未确认单位/重复/公式、Na_K等仍按实际问题保留。公式及配对确认不在本批，不能为展示清洗完成而提前解决。QC/诊断不写DetectionReport、不解除门禁。

`.xls`公式/合并为未知；可以生成有明确能力标记的追溯/清洗候选，不把冻结CellTrace的formula=None当“已证明不是公式”。preparation保存source_capabilities与待核实原因；批次3正式使用前须另行明确该不确定性的解决证据/范围，不把批次1警告升级成“已核实”。本轮不替用户决定XLS正式计算政策。

## 10. 异常、恢复与界面

| 场景 | 行为和失败判据 |
|---|---|
| 参数、target、依据、未正式确认、错误ND方法 | 锁内预校验明确拒绝；无新意图/业务/审计，旧版本仍可读。 |
| 旧页面或并发写者 | StaleRevisionError/ProjectBusyError，要求重新读取；不静默合并草稿。 |
| 开始审计失败 | 业务调用数为0；保留意图并锁写，不能显示普通成功。 |
| 候选/codec/必要BDL或确认/终结审计失败 | 旧版本与原始对象不变；候选与错误保留，PublicationError标明阶段。 |
| 业务及失败审计双失败 | 同时保留business_error和audit_error；显示需核查，不覆盖主因。 |
| 指针替换失败 | 有限重试后旧指针完整，锁写；已提交审计仍是真实证据，不删除。 |
| 重开有未闭合意图、未发布候选、SHA矛盾、缺库/schema/代码身份不同 | 禁止所有应用写操作；仅已成功核验且state非None的内容可只读展示。代码身份不符时当前inspect返回state=None，UI只显示blocker、不呈现业务内容；不能承诺仍可只读打开。不补事件、不自动修复/升级/换库。 |
| 只读查询失败 | 仅在已有独立核验且允许展示的DTO时显示明确标注的内容和“审计未核验/不可用”；state=None时无快照展示退路。不能绕过身份检查读manifest、显示审计成功或放开写操作；损坏证据不当有效结果。 |

当前publisher对业务异常同样锁写；测试和文案须按此实际行为，不声称失败后可直接重试。普通未解决数据问题是有效清洗输出中的问题状态，不应人为抛异常将项目无故锁死。

页面草案：顶部常驻步骤/版本/写锁状态；左栏批次与问题筛选；中央并列原始文本、解析值、分析候选值、单位、来源类型、八类检测状态与review_state；右栏来源格、原始公式/缓存能力、trace、依据和相关事件。浅白=原始，浅蓝=公式/BDL派生，浅米色=人工确认叠加角标；provisional始终有橙色文字标签。不存在浓度输入框、自动合格或自动修正按钮。

空状态分别提示先导入、正式核对、建追溯；不能统一显示“没有问题”。UI表单须同时携带revision与target fingerprint，换版本清空旧勾选。保存草稿和正式确认是独立动作；reason不能代替状态字段。点击追溯保留单元格选择和“选行+选列”退路，均以真实坐标寻址。dash_unresolved明确显示“请核实原表注”，旁列原文片段/来源SHA/范围与解释Review；没有依据不能用普通确认按钮消除该语义不确定性。

### 首次启动邮箱提示的后续方案

实读Streamlit 1.58.0 `runtime/credentials.py:337` 与 `config.py:858`：无credentials时，server.headless或server.showEmailPrompt=false可跳过邮箱交互。建议下一批新增独立启动入口显式设置 `--server.showEmailPrompt=false`，保留127.0.0.1和gatherUsageStats=false；无需为避邮箱强制headless导致不打开浏览器。

不改原0.2.1 BAT，不写/清除用户credentials.toml或用户配置，不修改site-packages。已有损坏credentials导致启动失败应明确报错，不能覆盖修复。新增入口是否纳入下一批实施范围须批准；“该开关存在”不是“首次启动已通过”，须无credentials/已有正常配置/损坏配置、交互与非交互分别验证。

## 11. 测试设计（全为计划，未执行）

每条记录输入、预期状态/输出/审计/版本和失败判据。未来结果必须写环境绝对路径、Python/pytest/依赖、是否有sitecustomize、实际passed/failed/skipped/errors及原始日志；不预测总数，不挪用839或23。

### 11.1 单元及模块集成

| 编号/层次 | 输入和动作 | 通过证据；任一相反即失败 |
|---|---|---|
| U01 状态 | 四种basis × review_state组合 | temporary只provisional；临时reason或旧completed不能变user_confirmed；非法组合被服务拒绝。 |
| U02 codec | TraceTable重复/解析、含NaN的CleaningResult、完整报告与Review往返 | 字段/类型/顺序/时间/原ID一致；未知schema/字段/非法JSON拒绝，缺失不变0。 |
| U03 缺失/未定义dash | None、空串、空格和无表注dash集合 × 方法0/1/2；另测正式表注=缺失 | 空白/已确认缺失为missing，未定义dash为dash_unresolved/marker_unresolved；两类均analysis_value/replacement=None、is_bdl=False且无BDL明细，但状态不同；数值0原样保留。 |
| U04 ND无DL | ND/未检出 ×0/1/2，无依据、临时依据；绕过UI直接调用PreparationService.run_cleaning | 方法0抛ValidationError，clean_records/候选构建调用0次、意图/指针不变、审计事件增量0（空库仍0）；1/2无数值、保留未解决且不能正式就绪，不误归missing。 |
| U05 ND有DL | 正式DL=0.05、匹配单位，方法1/2；反例0/负值/NaN/单位不符/别的trace | 分别0.025/0.05且外部依据回链；直接调用服务的ND+方法0仍抛ValidationError且审计/意图增量0，非法DL拒绝；原始ND文本/trace不变。 |
| U06 数值BDL | `<0.05` ×0/1/2；`<检出限` ×0/1/2 | 前者0/0.025/0.05及替代来源标记；后者全None，未因ND输入扩展而被填值。 |
| U07 混合表 | 数值BDL+ND+dash+blank+原始0+公式+负数 | 含ND选择0即使绕过UI也由服务前置抛ValidationError；基础扫描/候选调用0、审计/意图增量0；不得返回部分成功或自动换方法。方法1/2各分支正确、不丢单位/公式/重复issues，并展示整批单方法限制。 |
| U08 dash精确重组 | 仅含无定义dash的表；再加入正式表注=缺失/ND、不匹配或provisional证据，以及单位/重复/公式问题 | 无定义dash为dash_unresolved、无BDL属性/BDL issue/明细，纯未定义dash批次无BDL summary/detail，仍有应用语义待核实问题。正式表注=缺失归missing；正式ND走ND，无DL保留UNPARSEABLE_BDL，有DL方法1/2按ND且方法0前置拒绝（审计/意图增量0）。仅剔除D_non_bdl对应trace的基础UNPARSEABLE_BDL；其他真正问题不删。 |
| U09 扫描材料隔离 | **不含ND**、含<0.05的表，用户方法0；另注入基础对象泄漏、缺少凭据、分支/方法不符 | 最终该trace只为0，不得泄漏内部method1的0.025；最终对象/记录均新建，凭据逐trace全覆盖且匹配。故意把基础对象交给最终校验/发布时明确拒绝，不发布、不返回成功。不要断言全表不能有合法原始值0.025。 |
| U10 识别边界 | §7.0全白名单及ND.、未测、<DL、<LOD、/、／，含前后空白/全角归一化反例 | 与冻结token_type一致；四种未知变体仍为non_numeric，不自动扩展数值解析/替代；斜线无依据时为dash_unresolved且保留符号，有正式证据才分流，不能默认显示缺失/不适用/ND。公式分支仍优先。 |
| U11 表注证据 | 原文件/SHA、明确sheet/列、原文、记录人；缺字段/篡改SHA/错列/冲突/provisional反例 | 合法证据随Review引用往返；无效或临时依据不能改变有效解释。正式dash=ND、=未测/缺失、=不适用分别正确；旧原文/旧审计不改。修改依据指纹变化并使下游失效。 |
| U12 八态/计数契约 | 八类有效状态样例及相同ND采用空值/允许的不同替代；无效/缺失/NA/待核实/provisional、零有效检测反例 | 八态均可无损往返；检出计数依据状态而非数值，ND替代不改变分子/分母；缺失另报，非有效状态不进分母，零分母不可计算。此处是未来口径测试设计，不表示本批新增统计功能；不虚构测试数。 |
| I01 映射→追溯 | 手工样品列/冲突选列/排除行；参考列和非样品行 | trace只覆盖真实选中行列，原Excel坐标和完整SHA匹配；原格/参考列仍保留，不能重用自动layout覆盖人工结果。 |
| I02 单位 | 无表头单位、正式人工单位；header与确认不同 | raw_unit仍原始；effective取确认且人/时间/依据俱全；临时单位无confirmed投影。 |
| I03 重复 | 同编号跨行/跨表/跨文件/跨批；只确认一个event | 只该事件生效；未选择来源不取首条；另一事件仍未解决；按selected_trace_id取清洗值。 |
| I04 报告重建 | 已确认重复/单位后重新清洗，再改上游 | 原问题历史保留；只重放仍匹配的真实确认；新问题不自动resolved，失效清楚。 |
| I05 幂等 | 相同command和同指纹新command；同command不同输入 | 前两者复用且事件数不增，后者拒绝；变化Review/DL/映射则显式新版本及失效。 |

### 11.2 审计、异常与恢复

| 编号 | 输入和动作 | 通过证据；任一相反即失败 |
|---|---|---|
| A01 | 同adapter连续S1/S2及不同批次；多样品清洗 | payload/event_samples/query样品完全对应当前事件；行数和唯一ID数分别可对账。 |
| A02 | missing+dash_unresolved+正式表注ND+数值BDL大批次 | missing/dash_unresolved不在BDL明细，正式表注ND按ND；依据引用及语义前后状态可追溯；summary/detail按最终记录/分批，单组失败原子回滚，不能把其他已提交事件抹去。 |
| A03 | provisional草稿与真实确认 | 草稿无manual_confirmation_recorded；正式动作有前后状态/理由/依据及当前上下文，无双写。 |
| A04 | 完整JSONL/哈希链核验临时测试库 | 导出独立验证有效，样品和object回链正确；筛选摘录不冒充全链。 |
| F01 | 意图/开始审计故障 | 当前指针不变，开始失败业务调用0，重开锁写；原始证据保留。 |
| F02 | 基础清洗/政策/codec/BDL明细/确认/终结审计逐点故障 | 无候选发布、不显示成功，旧快照字节一致；双失败两异常可查。 |
| F03 | 指针模拟前2次占用、第3次成功；持续占用 | 短暂重试成功仅一次发布；持续最多4次、旧指针不变且重开锁写，不先删目标。 |
| F04 | 真进程在意图后、候选后、审计后、替换后分别终止 | 重开按证据一致性正常读或锁写；不自动补写/重跑；记录真实进程证据，mock不能代替此项。 |
| F05 | 中文空格路径/中文文件名/双进程/过期页 | 路径正常；竞争一位写者，过期写无副作用；原件与历史事件清单/tip验证不被修补。 |
| F06 | 原0.2.1项目，分别用原完整0.2.1环境/批次2代码检查；缺审计库/schema不符/快照篡改另测 | 原环境且证据完整时可查看；新身份下inspect.state=None、只显示blocker、不渲染内容也不写。对其余故障只展示已核验可读状态或拒绝；绝不自动重建库/迁移/改变身份字段。 |

### 11.3 真实数据、UI、部署与整体流程

| 编号 | 输入和动作 | 通过证据；任一相反即失败 |
|---|---|---|
| R01 真实XLS | 原始水质检测数据.xls，以用户真实确认选列/单位/排除 | Sheet1/34×24及25候选样品行与原件逐格核对；六冲突不预选；27–34排除保留；参考误差小数不覆盖；SHA前后一致。不得复制DSH临时配置冒充科学确认。 |
| R02 能力缺口 | XLS公式/合并未知；另提供含真实结构的XLSX样例 | XLS始终未知并保留待核实；XLSX公式/合并/平均行定位可比对；没样例时该项记未验证。 |
| B01 AppTest | 清洗/确认/重开、连续run、结构化provisional | 控件和磁盘状态一致、无自动业务；这是AppTest结果，不声称浏览器通过。 |
| B02 真浏览器 | 用户Windows点击数值，排序/筛选/翻页；F5/重开标签 | 详情坐标与原表一致，两交互模式一致；F5不重复审计、正式状态与草稿不混；记录动作/截图/事件数。 |
| B03 格式标记 | 勾选/取消用户报告格式标记 | 文案明确来自用户，程序不读色；不影响清洗值或正式确认。 |
| D01 首启 | 无credentials、已有配置、损坏配置，非交互stdin | 新入口不等邮箱；用户配置字节不改；健康200与进程/退出端口证据齐全；损坏配置如失败则明确原因。 |
| D02 离线 | Python3.14.6外部新venv、完整锁全部wheel、断网 | 从精确锁及wheel SHA清单安装、pip check、全量/守卫/启动实际运行；xls两项真实执行，补丁使用与否如实登记。不能拿两只xls wheel称完整离线验证。 |
| E01 批次业务 | 新建→导入→人工映射/正式复核→追溯→清洗→单位/重复确认→重开→追溯审计 | 每步输入/输出/状态/事件相互对应；不编辑原件；provisional不能当正式确认；后续计算/QC等仍未接入。 |
| G01 冻结/层次守卫 | 全部既有测试、新专项、登记/AST守卫 | 真实运行并保留失败日志；Stage1–3C字节/基线不变；UI只调application，无unsafe_或直接compute_cbe，禁止文案扫描适用UI代码而非设计里的反例。 |
| G02 后续门禁契约 | 测试专用场景调用compute_cbe_verified，传真实同版上下文 | 未解决单位/重复/公式仍拒绝；缺失不是数值、ND无DL仍无候选浓度；应用状态不能令原门禁跳过。属于独立测试，不在本批UI开放计算。 |

E01是本批端到端，**不是**“导入→CBE→QC→诊断→结果管理”整个Stage4端到端。完整流程待对应批次获准、实现并分别验证后验收。

## 12. 用户在本机Windows的验收动作

以下均为未来可勾选动作，当前没有执行结果，也不替用户填写：

- [ ] 用交付Python3.14.6精确锁环境及新入口启动；首次无需邮箱输入，页面正常，退出端口释放；记录是否使用任何环境补丁。
- [ ] 在中文空格目录新建测试项目，导入原始XLS；与Excel核对六组列、单位、样品和排除行。真实依据尚不确定就保存provisional，预期不能当正式确认继续。
- [ ] 取得真实依据后逐项正式确认；预期产生独立新记录，旧临时记录仍可查；追溯格坐标与原件一致。
- [ ] 在明确标合成的工作簿中检查空白、破折号、ND、数值BDL、原始0；预期空白归missing、无定义破折号为dash_unresolved并显示“请核实原表注”，均不产生数值/BDL明细；提供真实表注并正式核对后，未测/缺失归missing、未检出走ND；ND无DL不替代、有DL仅方法1/2。
- [ ] 在明确标合成的工作簿中放入 `<0.05`，不提供解释其检测含义的表注/数据字典；预期检测状态为“标记含义待核实”（marker_unresolved），界面提示核实原表注，未来检出率统计不纳入有效检测分母；不得因替代值大于0认定已检出。原文及数值BDL证据仍保留；本项仅为验收设计，不表示已实现统计功能。
- [ ] 在同批<0.05与ND场景选择方法0；预期整次被拒绝、解释ND不能方法0且不能逐格混用，审计/版本不增加；不自动改方法、拆批或剔除ND。方法1/2时前者为0.025/0.05、无DL的ND仍缺值。
- [ ] 用ND.、未测、<DL、<LOD各试一次；预期non_numeric/待核对而非BDL替代；斜线/与／无表注时为dash_unresolved、仍为空且保留符号，不声称已认定缺失/不适用；核对证据面板的来源SHA、适用sheet/列、原文和记录人。
- [ ] 在原完整0.2.1代码/锁定环境下仅查看旧项目，再用下一批代码打开同目录；预期前者可显示原有内容（原证据完整时），后者仅显示代码身份blocker、无业务内容且锁写。旧文件字节不变；不为验收修改身份或迁移。
- [ ] 确认一个单位/一个重复事件，再查其他样品/批次；预期无跨事件影响，原始单位和全部冲突格仍可见。
- [ ] 关闭重开、真实F5、双标签重复提交；预期恢复当前版本/确认、事件不重复，旧页写被明确拒绝。
- [ ] 在专用故障项目按验证脚本测试审计不可写/持续占用/进程中断；预期旧版本不被半切换，重开锁写并可查看证据。不得破坏研究项目验收。
- [ ] 改上游映射/政策，预期依赖结果明确已失效；正式计算/QC/诊断仍不开放。原始XLS SHA不变。

关闭标准：本批所有功能的单元/模块/审计/故障测试实际运行；真实数据及用户动作有证据；尚未验证项单列并由用户判断是否接受。DSH提交独立报告后用户最终决定，任何一方都不能自行冻结。

## 13. 风险与需用户决定的事项

| 决策/风险 | 建议及停止条件 |
|---|---|
| D01 旧项目接续 | 建议下一批用新运行项目重导入原件并真实重确认；**原0.2.1项目文件保留，但在下一批新代码下不可读取业务内容**：software_identity不符使inspect返回state=None，UI只显示blocker。查看旧内容须使用原完整0.2.1代码与同一锁定环境；保留ZIP并不等于已经准备可用运行环境。不自动迁移/回填确认。若要求新版本查看或接续旧目录，先独立设计并批准迁移/兼容范围，不能绕过身份保护。未决。 |
| D02 新代码/基线与批次1硬编码守卫 | 当前test_baseline_stage4.py精确要求batch1清单/范围。建议新增独立 `BASELINE_STAGE4_BATCH2.json`及新守卫，保留BASELINE_STAGE4.json与旧守卫；现有未登记文件守卫会读BASELINE_*.json。另一条路是获准更新Stage4自身基线/守卫并保留旧候选证据，不暗改断言。**两条路径均因拟新增application/*.py改变identity，都会使旧项目锁写且state=None；D02只决定登记/守卫组织，不能解决D01。** 独立新基线本身也纳入identity；原BASELINE_STAGE4.json本身被排除。指定的requirements-stage4-batch1.lock.txt亦直接纳入，修改它会改变identity；其他名字的新锁仅在被纳入引用等情况下参与，不能声称自动扫描一切锁文件。未决。 |
| D03 下一批具体写范围 | Review/政策/codec/页面可新增；publisher最小钩子、启动器新入口属于必要衔接，须用户确认授权后才实施。原0.2.1包永不覆盖。 |
| D04 XLS结构未知 | 真实文件公式/合并/实验室单位未科学核实；批次2可保留带未知标记的输出，批次3正式使用前应有明确证据规则。该决策不由DSH临时推断代替。 |
| R01 ND依据输入 | 缺少冻结逐trace检出限接口；新应用PolicyDecision须验证单位和适用范围，不能假装改动原格或给全部样品默认DL。若适配无法保持来源/问题完整，停下交复现，不改冻结模块。 |
| R02 性能 | inspect/checked_store全证据校验仍昂贵，嵌入快照会增加体积。先测量，不引入mtime缓存降低证据强度。超出实测规模明确限制。 |
| R03 新环境 | Python3.14/pandas3.x较新，换机使用相同锁；仅验证过3.14.6。完整离线重装仍未验证。DSH环境补丁须披露，不等同标准干净Windows。 |
| R04 历史语义 | 旧provisional审计文本不能修改；链有效也不证明业务确认真实。新模型必须保守投影，不能回填历史以制造通过。 |

**已决（T003 R2）：**空白/纯空格或正式表注明确的缺失归missing且永不补数；未定义破折号归dash_unresolved、不产生数值/BDL明细，正式表注为ND则走ND，为未测/缺失则归missing。ND无DL不允许方法0、有DL仅1/2；八类检测状态与替代数值独立。此决议只解决设计政策，不构成本轮编码授权；D01–D03仍未决。

## 14. 未来开发顺序与预计文件范围

| 顺序 | 任务与先决条件 | 可验收结果 |
|---|---|---|
| P0 | 用户/DSH审查本设计，决定D01–D03；保留批次1未正式冻结状态 | 明确下一批写范围和项目接续路径，未批准不编码。 |
| P1 | Review/Policy/codec及边界测试 | provisional隔离、缺失/ND分支、严格往返可独立验证。 |
| P2 | 发布器最小钩子与新项目身份/登记 | 原四步协议、必要审计失败不发布、占用重试/中断锁写通过；不新增自动恢复。 |
| P3 | 人工映射→真实追溯，安全基础扫描→应用清洗 | 不重识别覆盖人工输入，所有政策分支/原始来源正确。 |
| P4 | 单位/重复的真实确认和失效 | 逐事件闭环、不跨批污染、重建不丢问题，缺失/ND不会被万能确认放行。 |
| P5 | 新页面与独立启动入口 | 控件/磁盘一致、首启无邮箱、浏览器/F5与退路实际核对。 |
| P6 | 本批E2E、全量/冻结、真实Excel/Windows、DSH独立复核 | 原始日志、精确环境、SHA、限制及用户动作记录；用户决定验收，不自行冻结。 |

预计新增：第5节六个application文件；`pages/2_清洗与确认.py`；拟 `run_stage4_batch2.bat`；拟独立批次2基线/守卫；`tests/test_stage4_preparation_policy.py`、`test_stage4_preparation_codecs.py`、`test_stage4_preparation_integration.py`、`test_stage4_preparation_ui.py`、`test_stage4_preparation_recovery.py`。按真实实现拆分，不为清单造空模块。

预计获准后最小修改：`application/repository.py`（候选审计钩子/object_type及必要一致性检查）；`application/service.py`（映射变更时新preparation结果失效；若采用独立服务组合可不改）；`app.py`（新页导航/真实结构化核对入口，需批准后整合）。这些都属于未来审批清单，**不是本轮改动**。`application/models.py`仅在确需登记新软件版本时提请批准，不靠改版本字符串解决旧身份不匹配。

不得改：Stage1–3C全部冻结代码/测试/基线/正式记录；原始Excel、历史SQLite和0.2.1候选包。现有Stage4基线和测试是否未来更新由D02决定，当前保持原样。

## 15. 本轮实际阅读清单与交付核验

### 15.1 原设计轮阅读清单（保留历史）

- 上下文：`PROJECT_CONTEXT.md`。
- 全部当前基线：`BASELINE_STAGE1.json`、`BASELINE_STAGE2A.json`、`BASELINE_STAGE2B1.json`、`BASELINE_STAGE2B2.json`、`BASELINE_STAGE3A.json`、`BASELINE_STAGE3B.json`、`BASELINE_STAGE3C.json`、`BASELINE_STAGE4.json`（完整JSON解析、关键正式状态和登记引用核对；非把所有历史测试重跑）。
- Stage4设计：`STAGE4_DECISIONS.md`、`STAGE4_MODULE_INVENTORY.md`、`STAGE4_DESIGN.md`、`STAGE4_WORKFLOW_SPEC.md`、`STAGE4_TEST_PLAN.md`、`STAGE4_IMPLEMENTATION_PLAN.md`。
- 批次1资料：`STAGE4_BATCH1_IMPLEMENTATION_REPORT.md`、`STAGE4_BATCH1_WINDOWS_ACCEPTANCE_CHECKLIST.md`、`STAGE4_BATCH1_OFFLINE_XLS_VERIFICATION.md`、`STAGE4_REAL_HEADER_REVIEW_2026-11-26.md`、精确依赖锁和原BAT。
- 源码全文/相关实现段：全部9个 `application/*.py`、`app.py`、`trace.py`、`core/cleaning.py`、`core/duplicate_utils.py`、`detection_report.py`、`audit_trail/adapter.py`；`io_excel.py`对象/读取能力、`column_mapper.py`对象/映射、`audit_trail/model.py`模型/白名单、`audit_trail/store.py`schema及相关公开方法、`core/consistency.py`正式入口和验证段。运行时接口核对覆盖上述候选入口和类公开方法。
- 测试全文/相关断言段：`tests/test_stage4_foundations.py`、`test_stage4_import.py`、`test_stage4_ui.py`、`test_baseline_stage4.py`、`test_unregistered_files.py`、`test_cleaning.py`、`test_duplicate_event_resolution.py`、`test_audit_integration.py`、`test_audit_incremental.py`、`test_audit_sample_isolation.py`、`test_stage2b2_integration.py`。后四类涉及的部分测试先用rg定位，再阅读对应调用/断言；不声称逐行重审所有历史测试。
- 验收边界：`STAGE3C_ACCEPTANCE_REVIEW_2026-11-25.md`、`STAGE3B_ACCEPTANCE_2026-11-25.md`；3A正式范围从其基线正式记录读取。
- 外部验收交接目录 `outputs/stage4_batch1_acceptance_handoff_2026-11-26/`：A/B报告、遗留问题、HANDOFF_STATUS.json、B_round/B_results.json和最终日志/启动日志节选、historical_codex_evidence/03_full.json、original_excel_hashes.json。只读引用，不执行其中可能清理临时项目的历史脚本。
- 已安装Streamlit源码：`runtime/credentials.py`邮箱检查与 `web/bootstrap.py`浏览器启动条件、`config.py`的showEmailPrompt定义。仅作现版本实现核对，不修改依赖。

### 15.2 本次R1阅读范围与交付证据

本次R1直接阅读DSH首轮复核报告、协作说明、这两份原设计文档，回查core/cleaning.py的检测/替代/issue构造、application/repository.py的身份与inspect、app.py的state=None分支、trace.py的构建/解析及audit_trail/adapter.py的record_bdl分支。其余文件仅作只读字节哈希比对，不声称本次重读全部历史。BDL边界探查为42个输入×3种方法，共126个替代组合；只验证冻结纯函数，不验证尚未实现的PreparationService政策。

原设计轮仅新增 `docs/STAGE4_NEXT_PART_DESIGN.md` 和 `docs/STAGE4_NEXT_PART_REVIEW_HANDOFF.md`，原证据保存在项目外 `outputs/stage4_next_part_design_2026-11-26/`。本次R1仅修改这两份非冻结设计文档；旧文档字节副本、复核报告摘要、增量差异、当前前后SHA与交接清单另存 `outputs/stage4_next_part_design_revision_2026-11-26/`，不覆盖原轮证据。其余现有项目文件逐项比较保持原字节，原候选ZIP/Excel及基线保持原哈希。手工审查清单与运行时证据分列；哈希身份一致不等于功能通过。

本轮没有编写Stage4业务代码、测试或启动器，没有执行pytest/服务/浏览器/离线重装，没有修改冻结文件、任何已有基线或验收记录，没有读取或修改运行SQLite历史。独立复核按配套交接说明进行；DSH阅读任务须由用户转交，不自动唤醒/轮询。

### 15.3 本次T003 R2的实际检查

本次阅读T003、两份DSH报告、BDL调研、当前设计与交接说明，并回查core/cleaning.py的检测/替代分支、application/errors.py和repository.py相关段落。实际执行仅为文档前后差异、目录锚点/交接定位检查及文件字节/SHA核对；核对清单和结果见R2交接清单及verification_after.json。本次未执行pytest、冻结守卫pytest、BDL纯函数探查、AppTest、浏览器/服务、安装、标准原文核实或SQLite操作，不能引用旧839/23、42×3或DSH35/35作为R2测试结果。

R2只修改本设计和交接说明，新增逐条修订说明；项目外新建 `outputs/stage4_next_part_design_R2_T003_2026-11-26/` 保存修订前字节、差异、前后哈希及核验材料，R1证据不覆盖。代码、测试、基线和验收状态均保持原样；八态/证据/检出率契约均尚未实施。

T003 R2设计交付后立即停止，等待DSH独立复核及用户批准。D01–D03仍待决定，不开始批次2编码、不合并、不冻结。

