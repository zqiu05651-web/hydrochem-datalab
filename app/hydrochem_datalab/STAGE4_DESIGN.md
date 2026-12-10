# Stage 4 架构与界面设计

日期：2026-11-26。批次1已获准，当前仅实现 service/持久化/发布基础；导入页和人工映射等待真实表头核对。批次2–6未获准。以下总体结构仍为设计，实际范围见本批次实施报告和独立基线。

## 1. 目标、边界与调用关系

Stage 4 将既有读取、追溯、清洗、确认、配对、正式 CBE、只读 QC/诊断和显式审计编排成可操作软件。首批只做 service 骨架、项目持久化、导入页的横向版面和人工映射；人工数值修正与撤销放最后一批。

```mermaid
flowchart TD
    UI[Streamlit app.py / pages] --> S[application 服务与只读视图]
    S --> W[工作流状态 / 参数校验 / 输入指纹]
    S --> R[项目目录 / 意图 / 候选快照 / 当前指针]
    S --> A[非冻结审计外观]
    A --> AA[冻结 AuditAdapter 公开入口]
    AA --> DB[冻结 AuditStore / SQLite]
    S --> C[冻结读取 / 映射 / 追溯 / 清洗 / 配对]
    S --> G[compute_cbe_verified + 真实双上下文]
    S --> Q[run_quality_checks]
    Q --> D[run_diagnostics]
```

service 内执行的业务调用由审计外观显式包围；图中通向冻结函数的箭头不表示可以脱离审计。可用专用 Adapter 包装且满足上下文语义时复用；否则使用 AuditAdapter.record＋公开业务函数组合，不能改内部实现或新增冻结事件类型。

UI 不能导入底层业务模块、修改报告或持有共享的权威可变对象。application 也不得引用 unsafe_ 函数或直接调用底层 compute_cbe。正式门禁唯一入口保持不变。QC/诊断不接入门禁，不自动解决问题。

## 2. 计划新增模块与职责

以下均为候选结构，尚未创建；实现批次中按实际最小需要拆分，不为了文件清单造空模块。

| 新模块 | 单一职责 |
|---|---|
| `application/models.py` | ProjectView、BatchView、StepView、CellDetail、CommandResult 等只读 DTO，显式版本和状态。 |
| `application/service.py` | UI 唯一业务入口；新建/打开、导入、确认映射、后续步骤命令和只读查询。 |
| `application/repository.py` | 项目锁、意图、候选、指针；原件只读副本与 SHA；严格最简发布。 |
| `application/codecs.py` | 带 schema 版本的对象/表格快照读写和字段检查，不用 pickle。 |
| `application/workflow.py` | 步骤前置条件、依赖、失效、幂等复用；不重写水化学规则。 |
| `application/audit_facade.py` | 显式 AuditAdapter 接入、真实事件上下文、异常保留；不处理数据库 schema。 |
| `app.py` / `pages/` 新页面 | 渲染、用户输入、服务调用；不承载计算或确认状态变更逻辑。 |
| `BASELINE_STAGE4.json` / Stage 4 新守卫 | 实现获批后独立登记新增范围、版本、哈希和实际测试；不修改旧 JSON/守卫。 |

现有根模块和 core 文件保持原位置；application 用显式兼容导入组合它们。项目根作为启动导入根，不在页面临时修改 sys.path，也不移动冻结文件后伪称哈希身份未变。未来若必须移动，需另行审批；本方案没有此需求。

## 3. 计划服务契约

这些名称为**拟定接口**，不是盘点到的现有函数；实现批准后以类型签名和独立测试收敛。

| 服务动作 | 输入 | 返回 / 业务边界 |
|---|---|---|
| create_project / open_project | 项目目录、操作者 | ProjectView；打开先检查来源、快照、审计和未闭合意图。 |
| import_batch | 文件内容/源路径、项目/基版本、command_id | CommandResult＋BatchView，保留源文件副本及 SHA。 |
| preview_sheet / get_cell_detail | 项目/批次/版本/sheet、分页/坐标 | 只读视图；禁止因查看触发重新清洗。 |
| propose_mapping / confirm_mapping | sheet、行范围/排除行、字段和单位映射、明确确认 | 识别提案/新的映射版本；提案只读，确认才发布。 |
| run_cleaning / confirm_issue / run_pairing | 当前版本、参数、明确 issue | 候选结果或待确认/阻断；审计成功后才发布。 |
| run_cbe / run_qc / run_diagnostics | 当前有效依赖及参数 | 结果视图；区分计算门禁与 QC 复核。 |
| query_audit / explain_cbe | 上下文、筛选/结果样品 | 只读事件和现有 explain；对象过滤由 service 完成。 |
| list_results / export_minimal_result | 当前有效对象和范围 | 最小视图/文件；不做 Stage 5 全套导出。 |

所有写命令携带 expected_revision、command_id，拒绝旧页面写入当前版本。CommandResult 应含 outcome、published_revision、object_id、audit_event_ids、blockers、错误类别和可采取动作；不得仅用 true/false 混淆业务失败、审计失败与发布失败。

## 4. 项目持久化布局

```text
<用户选择的项目目录>/
  project.json                 项目身份、schema、创建信息；非权威可变计算状态
  current.json                 唯一当前版本指针
  intents/<command_id>.json    不可变意图
  revisions/<revision_id>/
    manifest.json              来源、参数、依赖、文件摘要及父版本
    raw/<sha256>.<ext>         本次导入的原件只读副本；后续版引用既有副本
    data/                      版面/映射、清洗/报告、确认等版本化快照
    results/                   最小结果及其来源身份
  audit/audit.sqlite           运行数据；SQLite 自行管理 WAL/SHM
  .write.lock                  本机单写者锁，不靠手工删除解锁
<单独配置的 checkpoint 目录>/  与数据库文件分离的 checkpoint
```

原文件导入时仅复制；源路径与副本 SHA 前后核对，设置只读属性并在服务层拒绝写入。Windows 只读属性不被当作防篡改保证；重开还需校验 SHA。首版只支持本机磁盘，不承诺网络盘/同步盘的锁和 WAL 行为。

快照保存原始值、派生值、实际确认、门禁输入及报告独立身份；WorkbookRecord.to_dict 只是概要，恢复需原件重读＋严格 schema 编解码。每版引用所用代码/规则身份，恢复时身份不兼容进入只读提示；不静默在新规则下生成“同一个旧结果”。打开既有项目先检查库文件和 schema，不能因构造 AuditStore 自动新建缺失库或触发旧库迁移；历史库迁移不属于本设计的自动打开流程。审计库和依赖目录不纳入源码 ZIP。

发布严格为意图→候选→完成审计→原子替换指针；详见 [工作流规范](STAGE4_WORKFLOW_SPEC.md)。有意图无完成记录、已有完成但未切换指针等异常均阻止写入。没有自动重放、自动修复或跨 SQLite/文件的绝对原子性承诺。

## 5. Streamlit 重跑、预览与交互原型

每次交互从 service 读取当前版本并渲染。只有显式按钮/表单提交生成命令；绘制页、切换筛选、选择单元格不能启动业务。会话记录 command_id 防双击，磁盘幂等和项目锁是最终约束；不依赖按钮临时禁用保证一致性。

缓存只保存按完整输入指纹键控的只读 DTO/预览副本；不在全局 cache_resource 缓存可变业务报告、跨项目 Adapter 或确认状态。版本变化后清空不再匹配的 UI 选择，展示“数据版本已变化，请重新选择”。

先在目标 Python/Windows 上验证 `st.dataframe(on_select=..., selection_mode='single-cell')`：分页、排序、筛选、缺失、公式/BDL、相同样品跨表、重跑后选择都必须指到真实 Excel 坐标。当前仅核实本机 Streamlit 1.58.0 API 存在该能力，浏览器原型**尚未验证**。

**退路**：选中一行＋下拉选列；按稳定行身份和字段映射取详情，不按当前屏幕下标猜坐标。两种模式均只调用 get_cell_detail。若单元格选择不可靠，首版直接采用退路，不能在不可靠状态下交付“点击任意数值”。

预览默认一页 100 行，可选 50/100/200；这是起始设置，不是性能承诺。底层读取器仍会物化工作簿网格，分页只减少 UI 传输，不能声称已实现流式超大 Excel。原型后以真实样例和本机规模确定限制；超限明确提示，不截断数据冒充全部导入。

## 6. 视觉与通用布局

主色 #0B2A4A；白与 #F4F6F8 背景。状态绿=合格/已确认，橙=警告/待确认，红=失败/阻断，灰=不可计算/不适用，蓝=信息；所有颜色配文字和图标，不能仅靠颜色表达。

数值使用等宽字体、右对齐，表头固定；浓度(mg/L)、当量(meq/L)、CBE(%) 分列；单位不是脚注中的隐含默认值。缺失显示“缺失/—”，不显示成 0。

| 数据来源类别 | 底色/角标 | 说明 |
|---|---|---|
| 原始检测值 | 浅灰 #F4F6F8＋“原始” | 原文与解析数值分开；保留原单位。 |
| 公式派生 / BDL替代 | 浅蓝 #EAF2FB＋“公式”或“BDL替代” | 显示公式/处理方法和确认状态；不把二者混称实测。 |
| 人工修正 / 人工确认 | 浅米色 #FFF3D6＋“人工修正”或“已人工确认” | 确认本身未改数时明确标注；最后一批才出现数值覆盖表单。 |

角标可叠加：公式值被人工确认仍保留“公式”，不能涂成人工实测。状态色用于独立标签，不覆盖来源底色。各页表格都有图例；多源数值并列或明确来源列，不能混排无标记。

全站顶部步骤条常驻；“进入下一步/执行”禁用时就地列出相关阻断和定位链接。只读查看与 QC/诊断入口仍可按其自身前置条件使用。无“自动修正”“一键合格”按钮；人工操作必填操作者、原因≥5字、依据类型（原始记录/实验室复核/项目方法/其他说明），不能默认勾选确认。

右侧详情固定显示文件名与 SHA、sheet、单元格、原始文本、解析值、公式标志/公式文本、BDL/替代方法、trace_id、相关确认和审计事件。字段不存在显示“未提供/不适用”，不制造信息；CBE 等派生数值显示 explain 的逐离子来源列表，不假称来自某一个 Excel 单元格。

## 7. 页面线框与后端依赖

以下七页可合并相邻导航减少负担；首批只出现项目和导入页面，其余显示“尚未实现”，不提供假按钮。线框是设计稿，未做浏览器验收。

### 页 1：项目

```text
[项目名 / 当前版本] [导入 ○ 映射 ○ 清洗 ○ 配对 ○ CBE ○ QC ○ 诊断 ○]
| 项目目录 / 创建、打开 | 当前批次、原件身份、最近有效步骤          |
| 操作者               | [继续当前步骤] [只读查看]                 |
|                      | 恢复待处理：原因、命令ID、证据位置         |
```

组件：路径/项目选择、操作者、批次列表、最近步骤。service：create/open_project、get_project_view；底层 AuditStore 验证链/checkpoint，AuditAdapter.record(project_created/run_started)。空状态给出创建/打开；锁、损坏或未闭合意图显示只读和明确写入禁用。不能仅因项目目录存在就显示“恢复成功”。

### 页 2：数据导入与核对

```text
[步骤条] [当前文件 SHA / sheet / 原件只读]
| 文件导入、sheet选择、分页                  | 单元格来源详情       |
| 预览表：真实Excel行号＋表头，三类值图例      | sheet / 坐标 / 原文  |
| 表头行 / 单位行 / 起止行 / 汇总排除行       | 公式 / 缓存 / 审计   |
| 列→标准字段 / 单位 / 未识别列 / 冲突        | trace尚未建立则说明  |
| [提交映射确认]   阻断：列映射冲突…          |                     |
```

service：import_batch、preview_sheet、propose/confirm_mapping、get_cell_detail；底层 read_workbook、detect_layout、apply_manual_layout、map_headers、AuditAdapter.record。空状态先导入；坏文件/缺 xlrd 说明原因；纵向/多块/未识别版面显示待核实，不自动变形。平均值行和合并单元格高亮待确认，不算作样品自动混入。

### 页 3：清洗与确认

```text
[步骤条] [批次 / 数据分支 raw 或 corrected / 当前版本]
| BDL | 单位 | 重复 | 公式/配对 |            | 来源与相关事件       |
| 原值 / 解析 / 替代 / 有效单位 / 未解决问题 |                      |
| 当前问题的明确选择、原因、依据、操作者     |                      |
| [确认当前问题]   [按当前参数重新清洗]       |                      |
```

service：run_cleaning、confirm_issue、run_pairing；底层 build_traces、clean_records、resolve_duplicate_events、PairingReport.confirm、DetectionReport 精确确认、显式 AuditAdapter。空状态提示先确认映射；无问题显示“当前未发现需确认事项”，不能称数据真实可靠。未知限值 BDL 保留无数值和阻断；没有数值录入接口。审计失败弹出明确错误且权威版本未改变。人工数值编辑和撤销尚未到最后一批时不提供。

### 页 4：计算与门禁

```text
[步骤条] [正式门禁：可尝试 / 已阻断 / 输入已失效]
| 未解决问题及定位链接 | source浓度 | meq/L | ΣC | ΣA | CBE(%) |状态|
| [正式计算]           | 选中结果 → 逐离子公式/换算/来源面板          |
```

service：run_cbe、explain_cbe；底层 convert_dataframe、compute_cbe_verified、VerifiedCBEResult.explain_with_trace、显式审计。空状态无数值占位成功；前置缺上下文显示阻断；CBE 不合格是真实计算结果，红色标签与门禁拒绝说明不同。旧 CBE 已失效时不得继续作为当前。

### 页 5：质量与诊断

```text
[步骤条] [QC状态] [正式CBE门禁状态，独立显示]
| [运行QC] [生成诊断] | rule / 等级 / 实际值 / 阈值 / 证据          |
| 诊断固定提示：排查线索，非结论           | 相关finding/trace/审计 |
| 规则异常 / 已记录状态 / 无法判断         |                     |
```

service：run_qc、run_diagnostics；底层 run_quality_checks、run_diagnostics、显式 Adapter。空状态说明尚未生成；缺少 CBE/水体类型等展示 not_assessable 依据，不能删掉不可判断条目营造全绿。诊断异常不会修改 QualityReport；共现不等于因果。

### 页 6：审计与追溯

```text
[步骤条] [链校验 / checkpoint状态]
| 项目 / 批次 / 样品 / 对象 / 时间筛选 | sequence / 事件 / 状态      |
| 事件父子、command_id、版本关联       | 原始payload只读、来源链接   |
| [查看完整性] [完整审计导出] [部分摘录] | partial醒目标记            |
```

service：query_audit、get_audit_status、导出审计；底层 query_events、verify_audit_chain、verify_checkpoint、export_full_audit/excerpt、verify_full_export。空筛选显示“无匹配事件”；查询失败不显示空列表冒充无事件。完整链失败红色阻断，部分摘录不能标完整验证通过。审计导出用既有 3C 能力，不扩展 Stage 5 成果导出。

### 页 7：结果管理

```text
[步骤条] [当前版本 / 历史版本]
| 结果对象、来源、有效性、参数 | 当前结果预览 / 追溯 / 版本差异      |
| [保存最小结果]              | 文件范围、行数、SHA与相关审计         |
```

service：list_results、export_minimal_result；底层无现成专业结果导出器，需非冻结最小导出实现＋AuditAdapter 显式事件。建议仅当前 CBE表 CSV 与关联身份 JSON，原始/修正分开，先审核字段后实现；统计/绘图/完整成果导出归 Stage 5。空状态提示先生成结果；失效结果只作历史查看，写入/审计失败不显示普通成功。

## 8. 交付环境与未验证事项

**交付目标：Python 3.14.x（本轮干净 Windows x64 venv 实际小版本以 `BASELINE_STAGE4.json` 记录为准）。** 不声明 Python 3.12/3.13 兼容性；未在目标版本实测的环境不列为支持。

新增独立批次1精确版本锁 `requirements-stage4-batch1.lock.txt`，保留旧 requirements.txt。只记录干净 Python 3.14.x venv 实际安装的包，版本精确到 `==`。更换电脑或重装时须使用同一锁定文件。Python 3.14 与 pandas 3.x 较新，不能推定其他 Python 小版本兼容；需按此锁重装并实际验证。

批次1预表头实现与实际测试结果见 STAGE4_BATCH1_IMPLEMENTATION_REPORT.md 和 BASELINE_STAGE4.json。尚未验证：run.bat、离线安装、浏览器单元格选择、大表性能、皇甫川真实样例及版面处理；后者必须收到脱敏表头与样例后再核对。阶段1–3C冻结内容、旧基线和历史验收记录保持原样。
## 本轮批次1实际实施登记（2026-11-26）

批次1 v0.2.1已实现：application项目/原件/解析/人工映射，单页Streamlit入口 `app.py`，外部解释器启动器 `run_stage4_batch1.bat`。旧文中“预表头/尚未实现导入”描述为先前记录，以此实施登记及独立Stage4基线为当前状态。批次2–6未实现。

UI数据读取只调用ProjectService；同一版本的控件使用batch/revision身份。映射变化清空确认，发布后恢复保存的样品列/单位行/字段/冲突/单位；编辑草稿与已保存版本明确区分。所有冲突必须逐组选择，可明确全部保留参考；比值建议不选择列。

比值提示读取冻结IONS的|z|/M；至少3组正数，3%相对容差，80%配对匹配。记录样本数、中位比值、理论比值、阈值和常数版本。仅为可解释的单位线索，不证明meq/L。无效、零、负数、BDL及非数值不参与建议。

全部缺单位时可一次性填缺失单位，仍必须逐列核对/明确确认；原表已识别单位优先，差异显示提示，未知/不支持的原单位不被批量掩盖。参考列不接收输入单位，不换算数值；计算TDS/阳离子/阴离子/小数误差只能保留为参考。

原始值白底、可识别公式浅蓝、参考列灰色，颜色是本软件展示标签，不读取原Excel颜色。原生单元格选择及右侧来源面板已在本机headless Chrome用原XLS验证；保留选行＋选列及键盘坐标定位退路。右侧直接展示文件/坐标/原始文本/公式可见性，完整摘要折叠。大表性能、用户交互式Windows体验仍待用户验收。

不为所有XLS新增硬阻断：当前仅保存导入映射，尚未形成可计算数据。显著提示公式/合并不可核实，请逐行核对样品编号，必要时把副本另存XLSX；保存映射不代表放行正式计算。不读取原件格式标记；仅当用户明确报告时显示带来源的提醒。
