# HydroChem DataLab 交接说明

更新日期：2026-11-25

当前状态：阶段1至阶段2b-2b 已冻结。Stage 2B-2 工作簿生成器获准修复 `dcterms:modified` 确定性问题，旧哈希与追加式变更记录保留于 `BASELINE_STAGE2B2.json`。Stage 3A 已于 2026-11-25 正式验收并冻结；Stage 3B 数据诊断已实现并通过全量测试，待独立审查，分别见 `STAGE3A_ACCEPTANCE_2026-11-25.md`、`STAGE3B_DESIGN_2026-11-25.md` 和 `BASELINE_STAGE3B.json`。Stage 3C、阶段4、5未启动。

阶段2b-1历史候选包 SHA256 保留为 `DC61C22BBEBEB3339D35159E0ACE02379E6675A96AA01BE227EB76B264DD6589`。本次批准变更记录了 `core/cleaning.py` 修改前后哈希。Stage 2b-2 当前环境：Python 3.14.6、pytest 9.0.3、pandas 3.0.3、numpy 2.4.6、openpyxl 3.1.5、无 xlrd。全量测试 535 项，535 passed、0 failed、2 skipped（`.xls` 依赖未安装）。

## 冻结纪律

- 阶段1冻结 `core/constants.py`、`core/units.py`、`core/cbe.py`。
- 阶段2a冻结 `io_excel.py`、`layout_detect.py`、`column_mapper.py`、`trace.py`、`core/consistency.py`、`detection_report.py`。
- 阶段2b-1冻结范围以 `BASELINE_STAGE2B1.json` 的 `files` 和阶段1/2a交叉哈希为准。
- 未获用户批准不得修改冻结文件、基线或冻结测试；发现问题先提供现象、复现步骤和建议改法。
- `formula_pairing.py`、`scripts/make_sample_xlsx.py`、`tests/fixtures/sample_hydrochem.xlsx` 与阶段2b-2测试已登记于 `BASELINE_STAGE2B2.json`。

## 2b-2a功能

`formula_pairing.py` 安全解析单元格引用与数字常量的乘除、括号和跨表引用，不执行公式或使用 `eval`/`exec`。它保留公式文本、来源表/单元格、倍率和缓存值，识别原始/修正表，生成包含原始/规范化编号、配对状态和公式一致性的差异记录，并将无法解析、来源不一致、倍率不一致、缓存缺失、重复或缺失样品等问题标为待确认。四表模拟工作簿的正式 `compute_cbe_verified()` 门禁集成见 `tests/test_stage2b2_integration.py`。

阶段2b-2专项与公式测试、全量测试结果和环境信息见本次交接记录。当前执行环境未安装 xlrd，`.xls` 测试将有既有 skip；历史 516 项全通过属于另一套 Python 3.12.14 / pytest 9.2.0 / xlrd 2.0.2 环境。

## 数据身份规则

用户已批准 raw 与 corrected 独立保存、独立追溯、分别计算 CBE 并显式标记身份。两套数据不得混合或覆盖；原始数据按既有门禁计算。corrected 只有在公式来源、修正依据及相关质量问题都完成必要确认后，才可进入正式 CBE。公式倍率匹配不等于用户确认。

`<检出限` 修复已完成：`detect_bdl()` 返回 `unknown_limit`、无具体限值且不推测；`bdl_replacement_value()` 对方法 0/1/2 均返回无替代值；`clean_records()` 登记 `UNPARSEABLE_BDL` 并写入 DetectionReport。阶段3仍未启动。

阶段3A 使用 `core/quality_control.py` 与 `core/quality_control_rules.py`，生成带稳定 finding ID、独立 run ID、状态、trace IDs、QC blocking 描述、人工确认要求和期望条件的只读 `QualityReport`。除了既有 pH/TDS/EC/CBE/MAD 等规则，也可只读检查 CleaningResult、TraceTable、DetectionReport、PairingReport 的 BDL、重复、追溯、公式/配对及原始/修正差异。QC 不修改这些对象、不调用 `mark_resolved()`、不实现门禁适配器，也不改变正式 CBE 门禁。当前专项 68 passed；完整回归待结束后记录。阶段3B/3C未开始。
