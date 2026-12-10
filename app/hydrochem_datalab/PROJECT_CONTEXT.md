# HydroChem DataLab 项目上下文

这是新会话和新接手者的第一份必读文件。内容以当前项目文件和已登记冻结状态为准。本文档本身是维护文档，不计入代码哈希冻结。

## 1. 项目目标

HydroChem DataLab 面向皇甫川流域地下水与地表水水化学研究。核心价值是：每个数字都能追溯到原始 Excel 单元格、公式、常数和处理记录。

## 2. 铁律

- 原始 Excel 数据只读；读取、追溯和清洗不得写回原文件。
- 不得自动改数；缺失值不得当作 0；BDL 替代值必须与原始文本分离并标记。
- 缺列与缺值必须区分；阶段1必需离子缺列或缺值时不得计算。
- 识别不确定、重复、公式派生、单位缺失或合并列必须标记为“需人工确认”。
- 所有正式 CBE 计算走 `core.consistency.compute_cbe_verified()`，并显式带 `trace_table` 与 `detection_report`。
- `unsafe_` 入口只允许测试使用；生产代码由 `tests/test_unsafe_guard.py` 守护。
- `core/` 不得依赖 Streamlit、Plotly 或其他 UI/绘图库；由 `tests/test_core_isolation.py` 守护。

## 3. 阶段进度

| 阶段 | 状态 | 基线/交付 |
|---|---|---|
| 阶段1：常数、单位换算、CBE | 已冻结 | `BASELINE_STAGE1.json`；保护 `core/constants.py`、`core/units.py`、`core/cbe.py` |
| 阶段2a：Excel读取、布局、列映射、追溯 | 已冻结 | `BASELINE_STAGE2A.json`；保护 `io_excel.py`、`layout_detect.py`、`column_mapper.py`、`trace.py`、`core/consistency.py`、`detection_report.py` |
| 阶段2b-1：BDL、清洗、单位、重复、计算门禁 | 已冻结 | `BASELINE_STAGE2B1.json`；正式候选包 SHA256 `DC61C22BBEBEB3339D35159E0ACE02379E6675A96AA01BE227EB76B264DD6589` |
| 阶段2b-2a：公式识别、原始/修正工作表配对 | 完成并纳入阶段2b-2基线 | `formula_pairing.py`、专项测试；由阶段2b-2b基线正式冻结 |
| 阶段2b-2b：样例工作簿、流程集成、CBE确认门禁 | 已完成并冻结 | `BASELINE_STAGE2B2.json`；未知检出限 BDL 最小修复已获批并登记 |
| 阶段3：质量控制、数据诊断与审计日志整体 | `in_progress` | 各子阶段的正式验收记录独立保存；不将本次 Stage 3C 验收登记视为阶段3整体完成 |
| 阶段3A：质量控制 | 正式验收并冻结（2026-11-25） | `BASELINE_STAGE3A.json` v0.3.0；验收记录 `STAGE3A_ACCEPTANCE_2026-11-25.md`；只读，不影响正式计算门禁 |
| 阶段3B：数据诊断 | 正式验收并冻结（2026-11-25） | `BASELINE_STAGE3B.json` v1.0.1；正式记录 `STAGE3B_ACCEPTANCE_2026-11-25.md`；`run_diagnostics(quality_report)` 只读解释 Stage 3A `QualityReport`，不写回 QC 或改变正式门禁 |
| 阶段3C：审计日志 | `accepted_and_frozen`（2026-11-25） | `BASELINE_STAGE3C.json` v1.0.3；正式状态读取 `formal_acceptance_record.status`；验收范围严格以 `STAGE3C_ACCEPTANCE_REVIEW_2026-11-25.md` 为准 |
| 阶段4：Streamlit交互界面 | `not_started` | 尚未启动；未来编排层负责业务操作统一接入审计适配器 |
| 阶段5：统计、绘图、导出 | `not_started` | 尚未启动 |

## 4. 目录与模块

根目录与 `core/` 混用是历史遗留，阶段4前经批准再统一。

- `BASELINE_STAGE1.json`：阶段1冻结哈希和冻结政策；冻结。
- `BASELINE_STAGE2A.json`：阶段2a六个保护文件及获准变更记录；冻结。
- `BASELINE_STAGE2B1.json`：阶段2b-1代码、测试和阶段1/2a交叉哈希；冻结记录。
- `BASELINE_STAGE2B2.json`：阶段2b-2生产模块、样例工作簿和专项测试哈希；不替代阶段2b-2b全部验收状态。
- `BASELINE_STAGE3A.json`：阶段3A只读质量控制模块与测试哈希；阶段3整体仍在进行中。
- `requirements.txt`：pandas、numpy、Excel引擎、pytest及后续界面/绘图库依赖声明；未冻结。
- `pytest.ini`：pytest测试路径和项目根路径配置；未冻结。
- `io_excel.py`：只读读取 `.xlsx/.xlsm/.xls`，保留单元格、公式、缓存值、工作表和文件SHA；阶段2a冻结。
- `layout_detect.py`：识别横向、纵向、多层表头和不规则版面；阶段2a冻结。
- `column_mapper.py`：把表头映射到标准离子、单位和待确认状态；阶段2a冻结。
- `trace.py`：生成单元格级 `CellTrace`/`TraceTable`、重复检测和原始位置查询；阶段2a冻结。
- `detection_report.py`：集中保存需人工确认的问题，含事件级 `event_id`；阶段2a冻结。
- `formula_pairing.py`：阶段2b-2安全公式识别、公式来源核对、工作表分类和原始/修正表配对；由 `BASELINE_STAGE2B2.json` 冻结。
- `scripts/make_sample_xlsx.py`：生成确定性四工作表模拟工作簿，含公式缓存和未缓存公式；阶段2b-2冻结。
- `tests/fixtures/sample_hydrochem.xlsx`：阶段2b-2模拟 Excel 输入夹具，含原始/修正地下水和地表水。
- `tests/test_stage2b2_integration.py`：真实 Excel读取、布局、映射、清洗、配对和 raw/corrected CBE 门禁集成测试。
- `tests/test_baseline_stage2b2.py`：阶段2b-2基线哈希守卫。
- `core/__init__.py`：计算内核包导出；未冻结为独立代码文件，但随阶段1交付。
- `core/constants.py`：离子、摩尔质量、化合价、必需集合、CBE阈值和状态常量；阶段1冻结。
- `core/units.py`：mg/L、mmol/L、meq/L转换及单位错误；阶段1冻结。
- `core/cbe.py`：CBE计算、状态判定、逐项解释和结果追踪；阶段1冻结。
- `core/consistency.py`：meq/L一致性验证、追溯覆盖和正式CBE门禁；阶段2a获准变更后冻结。
- `core/cleaning.py`：BDL识别/替代、非正常值标记、单位确认记录和清洗查询；阶段2b-1冻结记录。
- `core/duplicate_utils.py`：重复查询、唯一性检查和跨来源事件确认辅助逻辑；阶段2b-1冻结记录。
- `core/quality_control.py`：阶段3A只读质量检查，读取 DataFrame、CleaningResult、TraceTable、DetectionReport、PairingReport 和已有验证 CBE 结果；只生成带稳定 `finding_id`、独立 `run_id`、状态、trace_ids、QC blocking 描述、确认要求和期望条件的 `QualityReport`。追溯字段范围遵循 `CellTrace.ion`，只检查离子；缺少 `CleaningResult` 默认汇总为一条无法评估提示，可通过 `report_cleaning_record_details=True` 请求逐字段结果。不修改输入对象、不调用 `mark_resolved()`、不产生正式计算放行状态。
- `core/quality_control_rules.py`：阶段3A规则元数据与常量，包括规则版本、规则依据、阈值、适用限制、TDS 公式 HCO3 系数 `0.4917` 和 MAD 稳健 z 系数 `0.6745`；不修改阶段1冻结的 `core/constants.py`。
- `core/diagnostics.py`：阶段3B只读数据诊断，公开 `run_diagnostics(quality_report: QualityReport) -> DiagnosticReport`；每项结果回链到源 finding/trace，区分上游记录状态、规则异常和不可评估，可能原因只作为有限的人工核实假设；不重新运行 QC、不修改 QualityReport、原始数据或正式门禁，不写入文件。
- `pages/`：当前目录存在但未提供阶段4页面实现；未冻结。
- `sample_data/`：当前目录存在，未作为阶段2b-1代码基线；未冻结。
- `scripts/check_phase1.py`：阶段1黄金样品和拒绝计算自查脚本；未冻结。
- `tests/_excel_fixtures.py`：真实 Excel 测试夹具；未冻结代码。
- `tests/_trace_fixtures.py`：合成全覆盖追溯表夹具；阶段2b-1测试登记。
- `tests/conftest.py`：pytest临时目录夹具；未冻结代码。
- `tests/test_baseline_frozen.py`：阶段1哈希守卫；阶段2b-1测试登记。
- `tests/test_baseline_stage2a_frozen.py`：阶段2a六文件哈希守卫和修改副本失败演示；阶段2b-1测试登记。
- `tests/test_baseline_stage2b1.py`：阶段2b-1哈希交叉守卫；阶段2b-1测试登记。
- `tests/test_constants.py`：离子常数和别名测试；未冻结代码。
- `tests/test_units.py`：单位换算和单位错误测试；未冻结代码。
- `tests/test_cbe.py`：黄金样品、缺失、零值、非有限值和阈值边界测试；未冻结代码。
- `tests/test_core_isolation.py`：core不依赖UI库守卫；未冻结代码。
- `tests/test_io_excel.py`：Excel读取、公式、合并单元格和只读测试；未冻结代码。
- `tests/test_layout_detect.py`：版面识别测试；未冻结代码。
- `tests/test_column_mapper.py`：列映射、单位和歧义测试；未冻结代码。
- `tests/test_trace.py`：追溯ID、公式和重复基础测试；未冻结代码。
- `tests/test_consistency.py`：单位/浓度一致性测试；未冻结代码。
- `tests/test_trace_coverage.py`：正式入口追溯覆盖门禁测试；阶段2b-1测试登记。
- `tests/test_gate_context.py`：上下文必填、未确认问题和unsafe测试入口；阶段2b-1测试登记。
- `tests/test_duplicate_trace.py`：重复记录确认闭环和解释追踪测试；阶段2b-1测试登记。
- `tests/test_cleaning.py`：BDL、清洗、单位确认和查询测试；阶段2b-1测试登记。
- `tests/test_detection_report_contracts.py`：`ConfirmationItem`兼容、事件去重和多匹配返回值测试；阶段2b-1测试登记。
- `tests/test_duplicate_event_resolution.py`：跨工作表/跨文件重复事件测试及额外BDL/单位边界测试；阶段2b-1测试登记。
- `tests/test_unsafe_guard.py`：生产代码不得引用unsafe入口的AST守卫；未冻结代码。
- `tests/test_formula_pairing.py`：阶段2b-2公式写法、缓存值、跨表来源和配对差异测试；由阶段2b-2基线冻结。
- `tests/test_stage2b2_integration.py`：阶段2b-2端到端集成和门禁测试；由阶段2b-2基线冻结。
- `tests/test_unregistered_files.py`：未登记生产Python文件守卫；由阶段2b-2基线冻结。
- `交接说明_给ChatGPT.md`：维护交接文档，随包交付但不计入代码哈希；未冻结。
- `阶段2b-1修复说明.md`：阶段2b-1修复和验收说明；未冻结。
- `PROJECT_CONTEXT.md`：本项目接手上下文文档；未冻结、不计入代码哈希。
- `NEW_CHAT_HANDOFF_2026-11-24.md`：新窗口完整交接说明；维护文档，不进入代码哈希。

## 5. 关键概念与公共契约

- `trace_id` 格式为 `{file_sha256前12位}:{sheet}!{address}`，例如 `a1b2c3d4e5f6:Sheet1!B5`。
- `event_id` 是稳定的重复事件身份，依据来源文件SHA前缀、工作表、样品编号、离子和冲突trace ID生成；用于避免跨文件/跨工作表确认串联。
- `DUPLICATE_SAMPLE_ION` 是阶段2a的重复离子事件；`DUPLICATE_SAMPLE_ID` 是清洗侧对应的重复样品问题；两者按同一事件闭环确认。
- `unit_confirmed_value` 保存用户确认后的规范单位；`raw_unit`、确认人和确认时间独立保存，`effective_unit`按确认值优先。
- BDL替代值写入 `analysis_value`/`bdl_replacement_value`，原始文本写入 `raw_text`，并标记 `value_type="BDL_replacement"` 和 `is_bdl_replacement=True`。
- `TraceCoverageError`：参与CBE的 `(sample, ion)` 缺少或重复追溯时拒绝。
- `MissingContextError`：正式入口缺少 `trace_table` 或 `detection_report` 时拒绝。
- `UnconfirmedIssueError`：存在未确认的重复、公式、单位或合并列问题时拒绝。

## 6. 黄金样品与CBE规则

项目中的黄金样品A来自 `scripts/check_phase1.py` 和 `tests/test_cbe.py`：

```text
Na=100, K=5, Ca=60, Mg=20, HCO3=300,
Cl=90, SO4=80, NO3=10, F=1  （mg/L）
```

样品A期望：`ΣC=9.117514 meq/L`、`ΣA=9.334992 meq/L`、`CBE=-1.1786%`、状态“合格”。

样品B是在样品A基础上将 `Na` 改为 `300 mg/L`；期望：`ΣC=17.816949 meq/L`、`ΣA=9.334992 meq/L`、`CBE=+31.2389%`、状态“不合格”。

CBE默认边界：`|CBE| <= 5%` 为合格，`5% < |CBE| <= 10%` 为警告，`|CBE| > 10%` 为不合格；边界比较容差为 `1e-9` 个百分点。缺必需离子、行缺值、全零总量或非有限值时不可计算；缺列不当作缺值，也不填0。

## 7. 已修复漏洞与回归位置

- 空追溯表进入CBE：`tests/test_trace_coverage.py`。
- 重复确认后报告仍阻塞：`tests/test_duplicate_trace.py`、`tests/test_duplicate_event_resolution.py`。
- 清洗查询静默取第一条：`tests/test_cleaning.py`。
- 单位确认值未保存：`tests/test_cleaning.py`。
- 修改冻结文件未登记基线：`tests/test_baseline_frozen.py`、`tests/test_baseline_stage2a_frozen.py`、`tests/test_baseline_stage2b1.py`。

## 8. 冻结纪律

不得直接修改冻结文件。发现问题时先提交现象、最小复现步骤和建议改法，等待用户批准；获批后只改批准范围，并更新对应 `BASELINE_*.json` 与冻结测试。每个阶段新增独立基线和冻结测试。未登记文件不得被静默纳入或排除；维护文档可以随包交付，但不进入代码哈希清单。

## 9. 如何运行

在项目根目录安装 `requirements.txt` 中依赖。基本命令：

```powershell
python -m pytest -v -ra
```

阶段2b-2接手环境为 Python 3.14.6、pytest 9.0.3、openpyxl 3.1.5、pandas 3.0.3、numpy 2.4.6；未安装 `xlrd`，因此 `.xls` 相关测试会按既有规则跳过。阶段2b-2完整测试结果见最新交接文档。旧环境在安装 `xlrd 2.0.2` 时曾实测 516 项全通过；两次结果环境不同，不可混为一谈。`xlwt`仅用于生成 `.xls` 测试夹具。

Stage 3A 正式验收环境为 Python 3.14.6、pytest 9.0.3、pandas 3.0.3、numpy 2.4.6、openpyxl 3.1.5；正式批准范围为只读质量控制报告，不包含正式 CBE 门禁适配器、不修改正式计算门禁，QC blocking 仅是 QC 层复核提示。Stage 3A 已正式验收冻结，完整记录见 `STAGE3A_ACCEPTANCE_2026-11-25.md`。其有效状态读取 `BASELINE_STAGE3A.json` 的 `formal_acceptance_record.status`，当前为 `accepted_and_frozen`；原 `acceptance_status` 保留历史实现状态，不作为当前验收状态判断依据。六个冻结文件及基线哈希保持原登记值。

Stage 3B 已正式验收并冻结，验收记录见 `STAGE3B_ACCEPTANCE_2026-11-25.md`，基线为 `BASELINE_STAGE3B.json` v1.0.1。其有效状态读取 `formal_acceptance_addendum.status`，当前为 `accepted_and_frozen`；实现期 `acceptance_status` 原值保留为历史状态。Stage 3B 只读消费 Stage 3A `QualityReport`，不包含门禁适配器，也不修改正式 CBE 门禁。Stage 3 整体仍为 `in_progress`。Stage 3C 核心实现及获批增量修复均已完成：关联传播、真实确认审计、BDL 动态分批原子写入、checkpoint 导出核验和事件结构检查。2026-11-25 早期增量轮次全量默认测试 742 passed / 0 failed / 2 skipped；离线 xlrd/xlwt 全量 744 passed / 0 failed / 0 skipped；84 项 Stage 3C 专项和守卫 91 passed。当轮状态为 `implementation_complete_pending_review`；这些是历史记录，后续 P1 修复及正式验收见第11–13节。Stage 4/5 尚未启动。

Stage 2B-2 的历史原始基线 SHA256 为 `50EDF6D3F8795CF6D2E42D9116AEB9F50E393CB91B6FFB168BF431708217C32A`，现行获批修订基线 SHA256 为 `13CBC8072D085EBE348810C98739A3B164F51BB489550391A7F7F30BB0F0B1DA`。该修订只稳定生成工作簿 `docProps/core.xml` 的 `dcterms:modified` 时间戳；批准原因和验证记录见 `BASELINE_STAGE2B2.json` 的 `revision_history[revision=2026-11-25-workbook-metadata-determinism]`。原始哈希未覆盖。

## 10. 后续阶段计划

- 阶段2b-2：已生成四表工作簿并完成读取、追溯、清洗、公式配对和独立 CBE 门禁集成；`<检出限` 已作为 `unknown_limit` BDL 识别，三种替代方法均不生成替代值并进入人工确认阻断。批准变更已登记于 `BASELINE_STAGE2B1.json` 和 `BASELINE_STAGE2B2.json`。阶段2冻结文件保持不变。
- 阶段3A：已由用户正式批准验收并冻结。批准范围为只读 `QualityReport`；不实现门禁适配器、不修改正式计算门禁，QC blocking 仅表示 QC 层复核提示。只读检查样品编号、必需离子、浓度与单位、pH、TDS/离子总量、TDS/EC、既有 CBE 阳离子当量/EC、CBE 状态和按水体类型分组的 MAD 离群；也只读检查 BDL、重复状态、追溯完整性、公式配对及原始/修正数据差异。QC 不修改输入、不自动确认、不改变正式 CBE 门禁。正式验收和历史哈希关系见 `STAGE3A_ACCEPTANCE_2026-11-25.md`。
- 阶段3B：已正式验收并冻结。实际接口为 `run_diagnostics(quality_report)`，无 config 参数；已记录数值 BDL 替代状态单独归类为 `recorded_state`，共现分析排除 `not_assessable` finding。模块只读 QualityReport，不改 QC 状态或正式 CBE 门禁。验收记录、测试和限制见 `STAGE3B_ACCEPTANCE_2026-11-25.md`、`STAGE3B_DESIGN_2026-11-25.md`、`STAGE3B_IMPLEMENTATION_2026-11-25.md` 与 `BASELINE_STAGE3B.json`。
- 阶段3C：已由用户正式批准验收并冻结，当前状态为 `accepted_and_frozen`。验收范围严格以 `STAGE3C_ACCEPTANCE_REVIEW_2026-11-25.md` 为准，正式记录见 `BASELINE_STAGE3C.json` 的 `formal_acceptance_record` 及本文第13节。事件只关联当前操作实际参与样品；仅显式 AuditAdapter 操作被审计，不自动覆盖直接业务调用或未来 UI/编排层。
- 阶段4：Streamlit交互界面，调用已验证的内核入口，不把UI依赖带入 `core/`。
- 阶段5：统计分析、图形和结果导出，保留结果与原始追溯/审计信息的关联。

## 11. 2026-11-25 Stage 3C P1 修订接手说明

最新修订修复 `sample_ids` 跨事件、跨批次累积污染。只修改 Stage 3C 的 `audit_trail/adapter.py`，新增独立回归测试并更新 Stage 3C 基线和相关说明。事件样品仅来自本次操作；不再保存运行累计集合。开始/失败事件使用本次已知输入样品；BDL 和确认事件只保留当前记录参与者。model/store、schema、正式门禁以及 Stage 1–3B 全部冻结内容保持原哈希。

P1 修复轮次实测：新增隔离测试 20 passed；原 adapter/integration 19 passed；全部 Stage 3C 模块 104 passed，另有基线/登记守卫 7 passed；Stage 3A/3B 回归 116 passed；Stage 1–3B 回归 654 passed / 0 failed / 2 skipped；默认全量 762 passed / 0 failed / 2 skipped，离线 xlrd 2.0.2 / xlwt 1.3.0 全量 764 passed / 0 failed / 0 skipped。本文上方叙述中 84/91、742/744 和 v1.0.1 均为前一轮历史记录；P1 结果见 `STAGE3C_P1_SAMPLE_ISOLATION_VERIFICATION_2026-11-25.json` 与 `STAGE3C_P1_SAMPLE_ISOLATION_REPAIR_2026-11-25.md`。已有错误关联事件不被改写；修复保证后续事件独立记录，历史语义问题仍须单独复核。当轮未自行冻结或启动后续阶段；后续正式验收授权见第13节。

## 12. 2026-11-25 Stage 3C 最终验收收尾

Stage 3C 基线 v1.0.3 将本轮 P1 修复后的实际结果提升至主字段 `test_results`；原主栏 742/744、84/91 完整保留于 `test_results_history`。既有 `incremental_validation`、`historical_test_results` 和 P1 专项验证记录仍是相应轮次的历史证据，本文第9节旧增量数字及旧实现/P1报告中的文件哈希均按其生成时版本理解。当前结果、日志摘要和文件哈希以 `STAGE3C_CLOSEOUT_VERIFICATION_2026-11-25.json` 及最终包外清单为准。

验收范围和限制见 `STAGE3C_ACCEPTANCE_REVIEW_2026-11-25.md`。Stage 3C 提供显式适配器审计，不自动拦截直接调用旧业务接口的操作。未来 Stage 4 编排层负责统一接入，当前没有实现该职责。BDL 样品查询可以同时返回批次 summary 和对应 detail；配对开始事件 `data_pairing_started` 使用本次显式 sample_ids，未传可以为空；clean() 不直接修改 DetectionReport，直接使用旧接口完成的确认不保证进入审计日志。

最终收尾轮次无生产代码或测试逻辑变更，历史 Stage 1–3B 冻结文件、基线、验收记录及既有 SQLite 事件均未修改。当轮提交状态为 `implementation_complete_pending_review`，保留为独立复核前的历史记录；后续用户正式验收登记见第13节。

## 13. 2026-11-25 Stage 3C 正式验收与冻结登记

用户已通过《Stage 3C 正式验收与冻结指令》明确批准验收。当前 Stage 3C 为 `accepted_and_frozen`，权威状态读取 `BASELINE_STAGE3C.json` 的 `formal_acceptance_record.status`，日期为 `2026-11-25`，基线版本保持 v1.0.3。原 `acceptance_status`、`acceptance_review`、历史修订状态及全部测试记录均保持原样，仅表示各轮次实现或复核时状态，不作为当前验收状态依据。原复核文档中的待审查表述同样保留其历史身份。

验收范围严格以 `STAGE3C_ACCEPTANCE_REVIEW_2026-11-25.md` 为准：SQLite 审计存储及事务/并发追加、事件哈希链与完整性验证、checkpoint、JSONL 导出与验证、项目/批次/样品/对象关联、显式 AuditAdapter 操作记录及当前操作级样品隔离，包含文档限定的 BDL summary/detail 分批和显式人工确认审计包装。该文档 SHA256 为 `19F953BF4E1FB28DFC72060F7715FEB8BE54849F666BE15C31F7D2C37233AB1A`。

不包含未经过 AuditAdapter 的直接业务调用自动审计，也不包含未来 UI 或 Stage 4 编排层自动接入。未来 Stage 4 负责将业务操作统一接入审计适配器并处理审计异常，本轮未实现该职责。Stage 3 整体保持 `in_progress`；Stage 4、Stage 5 均为 `not_started`。

本轮仅追加正式验收记录并更新本文，不修改 Stage 3C 生产代码或测试逻辑，不修改 Stage 1–3B 的冻结文件、历史基线或验收记录，不修改历史 SQLite 事件。既有主测试证据仍为默认全量 762 passed / 0 failed / 2 skipped、离线全量 764 passed / 0 failed / 0 skipped、sample isolation 20 passed、3C 模块与守卫 111 passed；它们是上一轮真实测试记录，本次正式登记不重新运行全量测试、不覆盖或冒充历史结果。

## 无法从当前项目文件核实的事项

- Stage 3B 首版诊断目录、接口和边界见 `STAGE3B_DESIGN_2026-11-25.md`。Stage 3C 已验收范围以 `STAGE3C_ACCEPTANCE_REVIEW_2026-11-25.md` 为准；Stage 4/5 的详细产品需求仍待后续授权明确。
- “皇甫川流域地下水与地表水”的研究背景来自项目目标要求，当前代码中没有独立的研究说明文件。
