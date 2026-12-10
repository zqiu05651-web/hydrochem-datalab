# Stage 4 工作流、状态与发布规范

日期：2026-11-26。状态：设计待审查，实现未开始。采用用户已决定的最简协议；本文不授权实施或改动冻结模块。

## 1. 权威状态与标识

磁盘中的当前版本指针及其引用的快照为权威；Streamlit session 只存 project_id、batch_id、revision_id、当前页、选中单元格和正在提交的 command_id。底层可变报告不作为跨重跑共享的权威对象。

| 标识 | 作用 | 规则 |
|---|---|---|
| project_id | 磁盘项目身份 | 创建时独立 UUID，目录更名不变。 |
| batch_id | 一次明确的数据导入范围 | 重复提交同一导入命令不新建；用户明确“另建批次”才生成新身份。 |
| audit_run_id | 一次全流程业务执行 | application 独立 UUID，关联导入到结果管理；恢复打开不重新生成；结束后不再追加。 |
| QualityReport.run_id / DiagnosticReport.run_id | 各冻结报告身份 | 保持原返回值，与 audit_run_id 并列；幂等复用保留原报告 ID。 |
| revision_id | 一个不可变候选/已发布版本 | 不覆盖旧版本；快照含父版本和命令身份。 |
| command_id | 用户一次显式提交 | 重跑/重试保持相同，防双击重复审计；新参数必须新命令。 |
| object_id | 当前业务对象 | 原文件用完整 SHA；其他用命令/快照/报告的明确身份，不借上次事件对象。 |

样品关联使用 `(project_id, batch_id, file_sha256, sheet, sample_id)`；旧 sample_id/trace_id 保留，不重写。每条事件 sample_ids 只含本次真实参与者，不含运行历史集合。导入和版面阶段尚未识别样品时明确为空；识别后填实际样品，绝不用占位编号凑字段。

## 2. 步骤状态与合法转移

```mermaid
stateDiagram-v2
    [*] --> 未开始
    未开始 --> 进行中: 显式命令通过前置校验
    进行中 --> 待确认: 输出含需核实问题
    进行中 --> 已完成: 输出有效并完成发布
    进行中 --> 已阻断: 正式门禁拒绝或当前能力不足
    进行中 --> 失败: 业务异常
    待确认 --> 进行中: 明确确认或调整参数
    已阻断 --> 进行中: 相关上游条件已改变后重试
    失败 --> 进行中: 故障解决后显式重试
    已完成 --> 已失效: 依赖指纹改变
    待确认 --> 已失效: 依赖指纹改变
    已阻断 --> 已失效: 依赖指纹改变
    失败 --> 已失效: 依赖指纹改变
    已失效 --> 进行中: 显式重算
```

“进行中”是命令状态，未发布候选不能当已完成。重开项目发现无终结发布证据的进行中状态，统一进入项目级“恢复待处理”，不是自动重算。QC 的 `blocking` 只作质量复核提示，不转换为正式 CBE 门禁状态。

页面可向前查看，导航不等于放行业务。缺失离子可以展示且可做 QC；“下一步执行”只检查当前动作自己的前置条件，不因为 QC 未评估或警告就发明新 CBE 门禁。正式 CBE 的放行判断永远由冻结入口决定。

## 3. 每一步契约

| 步骤 | 输入 → 输出 | 人工确认 / 下一步条件 | 失败处理 / 审计位置 |
|---|---|---|---|
| 项目创建/打开 | 路径、操作者 → 项目元数据与只读视图 | 新建需明确路径；打开先校验指针/文件/审计/意图 | 新建失败不显示项目成功；打开异常只读提示。project_created、run_started。 |
| 文件导入 | 上传内容/路径 → 原件副本、SHA、WorkbookRecord、batch | 扩展名、读取引擎和摘要有效；原件副本可验证 | 损坏/缺依赖明确失败；不覆盖已有原文件。file_import_started/imported/failed、data_batch_registered。 |
| 版面与列映射 | 选定 sheet、原格网 → effective layout/mapping、有效行集合 | 用户确认表头/单位/样品列/字段及汇总行；首批只横向 | 纵向/多块不强行改横向；映射冲突待确认。layout_mapping_started/completed，人工动作附子类型。 |
| 建追溯 | 已确认映射、真实 SHA、有效行集 → TraceTable、问题集合 | 不猜样品编号、不静默去重；映射覆盖全部本次参与列 | 追溯缺失/重复保留原问题；不选首条。trace_build_started/completed。 |
| 清洗/BDL | traces、BDL方法、单位输入 → CleaningResult、候选 DetectionReport | 数值替代不等于人工确认；未知限值仍 None/未解决 | clean 不向 Adapter 传 DetectionReport；service 登记真实 issues。data_cleaning_started/completed/failed、bdl_handling_recorded。 |
| 处理确认 | 当前确切 issue、用户、原因、依据类型 → 新候选确认和重建结果 | 逐事件核实；原因去空格后≥5字；不能确认一个无关问题解除其他问题 | 不改权威旧对象；任何审计失败不发布。manual_confirmation_started/recorded，保留旧异常。 |
| 公式/原始修正配对 | 原工作簿、版面范围、角色依据 → PairingReport、来源差异 | 角色/公式/来源不明确须确认；人工映射与配对内识别一致才复用现有入口 | 不能注入人工映射时标明能力限制；corrected 分支保持受控。data_pairing_started/completed。 |
| 单位换算/正式 CBE | 同版 source、units、meq、trace、DetectionReport → VerifiedCBEResult 或阻断理由 | 必须 compute_cbe_verified；无未确认问题才可能放行，不能凭 UI 状态跳过 | 单位转换异常不填零；阻断无伪结果。cbe_computation_started/completed/blocked；换算信息记对应 details。 |
| QC | 当前数据、单位、水体类型、可用报告 → QualityReport | 可以在 CBE 被阻断时运行；缺少 CBE 的规则 not_assessable | 不解决上游问题；quality_control_started/completed。 |
| 诊断 | 当前 QualityReport → DiagnosticReport | QC 未失效即可生成；固定提示“排查线索，非结论” | 不接原始 Excel、不改 QualityReport/门禁。diagnostics_started/completed。 |
| 结果管理/最小导出 | 当前有效结果和筛选范围 → 结果视图/最小文件 | 过期结果只能标注历史查看；正式导出不得冒充当前 | 导出先候选目录，审计后发布路径；report_export_started/exported。 |
| 审计/追溯 | 项目/批次/样品/对象筛选 → 事件与完整性状态 | 来源不明显示缺项；部分记录不声称完整链通过 | 只读查询可报错降级；不得显示伪验证成功。无须每次单元格点击写审计。 |

## 4. 最简持久化发布协议

唯一发布顺序为：**写意图记录 → 生成候选快照 → 写审计完成记录 → 原子重命名切换当前版本指针**。不加入双库事务、自动重放队列、自动补偿或后台修复协议。

1. 在任何写入前取得项目单写者锁，核对 base_revision 与当前指针；完成纯参数校验。将 `intents/<command_id>.json` 完整落盘，包含 project/batch、操作者、步骤、base_revision、输入指纹、candidate_revision、预分配 terminal_event_id。意图保存失败时不执行业务。意图一旦提交即保留，不删除以掩盖中断。
2. 在唯一候选目录生成不可变快照；原始文件如需复制，复制到候选的 raw 子目录并核对 SHA。业务前用 AuditAdapter.record 写开始事件，开始写入失败不执行业务。候选包含原始/派生/确认数据及预期终结事件 ID，但不含尚不存在的 event_hash；完成后复读校验并计算候选 manifest SHA。
3. 通过显式 AuditAdapter 写终结审计记录，带 command_id、base/candidate_revision、候选 manifest SHA、真实当前上下文和结果状态。所有必要 BDL 明细/确认事件须先成功；最后这条记录作为该意图的完成依据。审计失败保留候选但不发布，向用户明确报错。
4. 生成同目录指针临时文件，包含 revision_id、manifest SHA、terminal_event_id/event_hash，复读后以同卷原子重命名替换 `current.json`。只有切换成功才返回命令的最终 outcome。指针失败不重写/撤销已提交审计，仍报错并锁定写操作，等待人工检查。

这里“完成记录”指命令真实终结的审计证据：正常为白名单 completed/recorded 事件；正式门禁拒绝为 cbe_computation_blocked；已捕获的业务失败为 operation_failed 或对应 failed 事件。不能给 completed 事件强行设置 failed/blocked 状态。已明确记录失败/阻断时，可发布仅含该状态、错误摘要和既有有效输入的候选；不带部分成功结果，向用户返回 failed/blocked。审计未写成功则绝不发布，三者不能混淆。

此设计不额外增加“已提交”日志文件：当前指针及其可追溯父版本、不可变意图和终结审计相互核对即可。快照 manifest 不含自身哈希；指针引用它。原件大文件可由 manifest 引用既有不可变 blob，避免每版重复复制。

### 重启检查与失败边界

| 检查结果 | 行为 |
|---|---|
| 指针、候选摘要、终结审计、意图一致，旧意图能在版本历史中对应到已发布/明确失败版本 | 正常只读打开；再次执行同命令复用既有结果，不写重复事件。 |
| 有意图但无匹配完成记录；只有 started、半个候选或审计不可读 | 阻止一切写操作，显示 command_id、候选路径和原因；不自动重试/丢弃意图。 |
| 有完成记录但指针未切换，或指向版本/摘要不符 | 同样阻止一切写操作；不得自动切换或补写“成功”。 |
| 原件被改、审计链损坏、checkpoint 不一致、未知快照版本 | 只读显示明确异常；不自动修复原始数据、数据库或旧记录。 |

恢复提示允许用户只读查看/复制证据，不能在应用内进行新的业务、确认、导出写入或补事件。独立人工核查/恢复须另行批准，本轮不设计自动恢复功能。锁竞争按明确超时拒绝第二个写者；网络共享盘不作为首版运行目录。

SQLite 审计提交与文件指针替换之间可能进程/系统崩溃；单文件原子重命名不提供跨文件和 SQLite 的绝对原子性。即使审计已有业务终结，也只有指针切换成功才是应用发布成功。审计保留“业务已完成、版本未发布”的事实，不能删掉该事件。Windows 断电持久性、杀进程边界均须实际验证后才可作交付承诺。

## 5. 失效传播

```mermaid
flowchart LR
    R[原文件与sheet选择] --> M[有效版面/映射/行集合]
    M --> T[追溯]
    T --> C[清洗/BDL/单位与重复确认]
    R --> P[公式与配对]
    M --> P
    C --> G[正式CBE]
    P --> G
    C --> Q[只读QC]
    P --> Q
    G --> Q
    Q --> D[只读诊断]
    G --> E[当前结果/最小导出]
    Q --> E
    D --> E
```

图中 P→G 只作用于依赖配对的 corrected 数据分支；原始分支不因无修正表而虚构配对成功。QC 可缺 G，相关规则不可评估；这不是跳过正式计算门禁。

| 变化 | 必须失效 |
|---|---|
| 文件 SHA、sheet、样品列、表头/单位行、数据行范围/排除行、字段映射 | 相应范围追溯及全部依赖结果；配对若受影响也失效。 |
| BDL方法、单位确认、重复选择 | 清洗及其 CBE/QC/诊断/当前导出；不改原始网格。 |
| 公式/配对依据及确认 | 相应配对和 corrected CBE/QC/诊断/当前导出。 |
| CBE阈值 | CBE分类及依赖该结果的 QC/诊断/导出。 |
| QC配置/规则版本/水体类型 | QC及诊断/导出，不改变正式门禁。 |
| 诊断规则版本 | 诊断/导出，不改变 QC/CBE。 |
| 最后一批人工数值覆盖或撤销 | 对应数据分支清洗/计算/报告及导出，必须显式重算。 |

旧结果留存，显示“历史版本/已失效”及原输入指纹；不能默认选它作为当前结果。改变页面筛选/排序/选中项不使业务失效，也不新建审计业务事件。

## 6. 幂等性与数据契约

输入指纹使用规范化 JSON＋SHA256，包含文件完整 SHA、sheet、选定行/字段及其顺序、单位、数据分支 raw/corrected/manual、BDL方法、确认记录内容/修订、计算参数、规则版本和对应软件/快照 schema 版本；不含当前时间、UI 页码、随机 run_id。每一步只含自己的实际依赖，避免无关点击触发重算。

同批同一步同指纹、且当前已发布结果仍有效时，复用该对象及原报告 run_id；显式要求重新运行才使用新 command_id/run 并如实新增事件。重复命令若上次处于意图未闭合状态，不重跑，进入恢复待处理。不同 batch 即使 sample_id 相同，也不共享确认。

项目快照保存所有会影响门禁的状态与来源。DataFrame 使用显式列名/类型/索引/值的版本化格式，缺失、NaN、非有限数采用带类型标记，避免 JSON 非法数或偷偷填零。恢复不默认“重跑后就是原结果”，只在原件、schema、代码身份满足要求时重建对象并核对稳定内容；报告时间及原 run_id 保留。

## 7. 审计事件映射与上下文

application 新的审计外观只组合已有公开接口：优先用 AuditAdapter.record 显式补齐开始/完成/失败对象上下文；计算业务函数仍为 compute_cbe_verified。可以复用 record_bdl 等语义满足的包装，但不得在外层和专用包装上重复写同一业务事件。

| 业务 | 现有白名单事件 | 真实对象/样品来源 |
|---|---|---|
| 项目与运行 | project_created、run_started、run_completed | 项目/运行对象；允许 batch=null、samples=[]。 |
| 导入与批次 | file_import_started、file_imported、file_import_failed、data_batch_registered | 导入命令/工作簿完整 SHA、预先分配的真实 batch；读取前不猜样品。 |
| 映射与追溯 | layout_mapping_started/completed、trace_build_started/completed | file+sheet+mapping revision；追溯完成来自实际有效行。 |
| 清洗/单位/BDL | data_cleaning_started/completed/failed、bdl_handling_recorded | 当前 CleaningResult、方法和实际记录；单位转换过程可用清洗/CBE事件 details 子类型，不增新 event_type。 |
| 人工确认 | manual_confirmation_started/recorded | 当前 issue_id/trace_id、前后状态、确认人、理由、依据类型；不能记录未发生的确认。 |
| 配对 | data_pairing_started/completed | 当前 workbook/PairingReport，开始显式样品、完成实际样品；不继承前批。 |
| CBE | cbe_computation_started/completed/blocked | 当前来源/结果、实际参与样品，失败保留 gate 异常分类。 |
| QC/诊断 | quality_control_started/completed、diagnostics_started/completed | 当前报告对象，保留其独立 run_id。 |
| 最小结果导出 | report_export_started/report_exported | 候选导出对象、范围、SHA；禁止覆盖原 Excel。 |
| 其他业务失败 | operation_failed | 对应命令、明确异常类别；审计与业务双失败分别保留。 |

业务事件必须传真实 project/batch/object；样品集合只能按当时已知参与关系填写，尚不可得时明确空集并记录原因。到清洗、配对、计算、QC、诊断阶段不得遗漏已知参与样品。BDL summary 属批次汇总，按样品查询命中 summary＋detail 是既定语义。

运行生命周期可用同一 AuditAdapter 显式 record(run_started/run_completed)，由数据库继续强制父事件和最多一次结束约束；不能调用结束再在该 run 追加导出。页面普通打开/刷新不启动新运行。一个完整执行的审计终结与一个命令的终结不同，不用 run_completed 代替每一步完成事件。

对象筛选通过验证过的 query_events 结果过滤 object_id，再分页，不能先 limit 后过滤漏记录。摘要查询、checkpoint、完整/部分 JSONL 继续使用 3C 原能力；checkpoint 是独立完整性锚点，不成为新发布协议的第 5 步，也不代替命令完成证据。

## 8. 人工数值修正与撤销边界

最后一批才考虑数值覆盖及撤销；记录原值、覆盖值、理由、依据类型、操作者和目标 trace/issue，原件及历史版本不变。撤销生成新覆盖状态和独立 manual_confirmation_recorded 事件，details 明确 operation=revocation，不删除原确认。

对尚无合法冻结入口承载的覆盖，不伪造 CellTrace.parsed_value 或空 DetectionReport 让门禁通过。实现前必须用合成复现验证“覆盖值→来源/单位/meq→正式门禁”的现有契约；如不满足，仅交付只读差异/保留阻断，并提交最小适配或冻结改动审批请求，不自行扩权。
