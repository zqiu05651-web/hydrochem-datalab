# HydroChem DataLab 新窗口交接

更新日期：2026-11-25  
交付状态：阶段1至阶段2b-2b已冻结；Stage 3A 已于 2026-11-25 正式验收并冻结；Stage 3B 已完成实现和全量测试，基线状态为待独立审查。Stage 3C、阶段4、5尚未开始。  
本文件记录当前工作树状态，不代表用户已独立复核本机测试。

## 1. 项目与环境

项目名称：`hydrochem_datalab`。项目目标是支持皇甫川流域地下水与地表水水化学研究，核心价值是使每个数字可追溯到原始 Excel 单元格、公式、常数和处理记录。

本次执行环境：Python 3.14.6；pytest 9.0.3；pandas 3.0.3；numpy 2.4.6；openpyxl 3.1.5；未安装 xlrd。`requirements.txt` 还声明了阶段4/5使用的 Streamlit、Plotly、Matplotlib；这些界面和绘图依赖不是当前阶段运行测试所需项。此前记录的 Python 3.12.14 环境是另一套运行环境。

实际工作树结构：

```text
hydrochem_datalab/
|-- .streamlit/                 空目录，保留目录结构
|-- core/                       8个Python文件：新增只读质量控制模块
|-- pages/                      空目录，阶段4页面未开始
|-- sample_data/                空目录，当前没有样例数据文件
|-- scripts/check_phase1.py     阶段1手动自检脚本
|-- tests/                      29个Python测试/夹具文件
|   |-- fixtures/sample_hydrochem.xlsx  四表端到端模拟工作簿
|-- scripts/make_sample_xlsx.py  可重复生成模拟工作簿
|-- BASELINE_STAGE1.json
|-- BASELINE_STAGE2A.json
|-- BASELINE_STAGE2B1.json
|-- BASELINE_STAGE2B2.json
|-- BASELINE_STAGE3A.json
|-- PROJECT_CONTEXT.md
|-- NEW_CHAT_HANDOFF_2026-11-24.md
|-- 交接说明_给ChatGPT.md
|-- 阶段2b-1修复说明.md
|-- pytest.ini
|-- requirements.txt
|-- column_mapper.py
|-- detection_report.py
|-- formula_pairing.py
|-- io_excel.py
|-- layout_detect.py
|-- trace.py
```

阶段3A实现后共57个交付文件：16个非测试 Python 文件、29个测试 Python 文件、5个基线 JSON、1个Excel夹具，其余为配置和文档。归档排除 `.venv`、`venv`、`.git`、`__pycache__`、`.pytest_cache`、`tests/_tmp_pytest` 和 `.pyc`。

当前软件包括阶段1离子常数/单位换算/CBE，阶段2a Excel读取/布局识别/列映射/单元格追溯，阶段2b-1 BDL清洗/单位确认/重复数据处理/CBE正式门禁，以及阶段2b-2的公式识别、原始/修正配对和四表工作簿集成门禁。`BASELINE_STAGE2B2.json` 登记公式配对模块、工作簿生成脚本、模拟工作簿及阶段测试。

## 2. 阶段进度

| 阶段 | 状态 | 说明 |
|---|---|---|
| Stage 1 | 完成并冻结 | `BASELINE_STAGE1.json`，3个保护文件 |
| Stage 2a | 完成并冻结 | `BASELINE_STAGE2A.json`，6个保护文件，含获批的 `detection_report.py` 变更 |
| Stage 2b-1 | 完成并冻结 | `BASELINE_STAGE2B1.json`；正式候选 ZIP SHA256 为 `DC61C22BBEBEB3339D35159E0ACE02379E6675A96AA01BE227EB76B264DD6589` |
| Stage 2b-2a | 完成并冻结 | 由 `BASELINE_STAGE2B2.json` 登记 |
| Stage 2b-2b | 完成并冻结 | 工作簿、集成测试、批准的未知检出限 BDL 修复和最终基线已登记 |
| Stage 3A | 正式验收并冻结（2026-11-25） | `BASELINE_STAGE3A.json` 与验收冻结记录；只读 QC，不影响计算门禁 |
| Stage 3B | 实现完成，待独立审查 | `BASELINE_STAGE3B.json`；只读诊断 Stage 3A QualityReport |
| Stage 3C | 尚未开始 | 等待阶段3B审查 |
| Stage 4 | 尚未开始 | Streamlit交互界面 |
| Stage 5 | 尚未开始 | 统计、绘图、结果导出 |

阶段3A 的 QC API 可只读接收 `CleaningResult`、`TraceTable`、`DetectionReport`、`PairingReport` 和既有验证 CBE 结果；它不修改这些对象、不调用 `mark_resolved()`，也不产生正式门禁放行状态。QC finding 的 `blocking` 只描述 QC 层面需要人工确认，不接入正式 CBE 门禁。Stage 1、2a、2b-1 历史冻结文件和基线未修改；Stage 2b-2 生成器 `dcterms:modified` 时间戳稳定性按用户 2026-11-25 的定点授权修复，原始哈希及修订记录保留在 `BASELINE_STAGE2B2.json`。

阶段3A增量新增/修改文件：`core/quality_control.py`、`core/quality_control_rules.py`、`tests/test_quality_control.py`、`tests/test_quality_control_b_rules.py`、`tests/test_stage3a_gate_isolation.py`、`tests/test_baseline_stage3a.py`、`BASELINE_STAGE3A.json` 与本上下文文档。规则包含原水化学范围检查和 BDL 状态、重复处理、单元格追溯、公式/配对异常、原始/修正值差异检查。`finding_id` 由稳定输入组成，`run_id` 每次运行独立生成。B 类对象读取为只读，QC 报告与正式计算门禁隔离。

Stage 3A 正式验收全量测试：619 passed、0 failed、0 skipped。使用项目外临时安装的、哈希已验证的离线 xlrd/xlwt wheels 执行，两项 `.xls` 测试实际通过；此前 617 passed、2 skipped 的无 xlrd 记录保留为历史结果。详细文件哈希、Stage 1–2B2 核验和既有遗留事项见 `STAGE3A_ACCEPTANCE_2026-11-25.md`。

Stage 3B 当前全量回归为 652 passed、0 failed、0 skipped。新增 `core/diagnostics.py` 从 `QualityReport` 生成可追溯 `DiagnosticReport`；未改 Stage 1–3A 文件、原始样例工作簿或正式 CBE 门禁。设计、数据结构、接口和限制见 `STAGE3B_DESIGN_2026-11-25.md` 与 `BASELINE_STAGE3B.json`。Stage 3C 尚未启动。

Stage 2B-2 时间戳问题根因为 openpyxl 在每次保存时将当前时间写入 `docProps/core.xml` 的 `dcterms:modified`。获批修复仅把该字段固定为 `2026-01-01T00:00:00Z`。此前针对故障状态连续 20 次测试为 17 passed、3 failed；修复后 20/20 通过，归档成员内容差异为 0，单元格/公式/样式/工作表快照相同。Stage 2B-2 相关基线/配对/集成/未登记文件测试为 42 passed、0 failed、0 skipped。修改前后生成器哈希及原基线文件哈希见 `BASELINE_STAGE2B2.json`。

## 3. 冻结纪律与哈希

任何已冻结文件均不得擅自修改、恢复或删除。发现不一致时，先给用户文件路径、现象、复现步骤和建议改法，等待批准；不得自动更新基线。维护文档不进入代码哈希清单。

以下是基线文件所列哈希；2026-11-24 保存核查逐项重算，均与当前文件一致。阶段1/2a/2b-1登记哈希有重复交叉项，合并后检查21个唯一文件，0项不一致。

### Stage 1：3个冻结文件

| 文件 | SHA256 |
|---|---|
| `core/constants.py` | `F1CE41A96879242E97BEEC198DC89A70F9A60A2A2B53C5FE69A5DDBC2B262E44` |
| `core/units.py` | `DB979F1F96696BB379866ECB6915426CD7E0B2293583E553667AEFF0BE1EEA30` |
| `core/cbe.py` | `E7E7F68E009B7D0CBEBE234FC62CB90D162575FCFD9EC37596C6AFB2CD9126CE` |

### Stage 2a：6个冻结文件

| 文件 | SHA256 |
|---|---|
| `io_excel.py` | `5D8C14502E48769CF978FACF4CC16740305CC397AD7BE0EE3C8E9354834023A3` |
| `layout_detect.py` | `4F61DF99CDE5D2B4D9AB2944A870234A7FF3458D99C318DBB231F42FF337EDD9` |
| `column_mapper.py` | `1922EE41B1614267AA0F43B2BD6FEB3DC879A7FF88242E486A51AC41099DDA5C` |
| `trace.py` | `7C39E41329680BEA353B7784884CC91FA0B68CAB657DD01BAA3F65CDB2561A52` |
| `core/consistency.py` | `3DF18F91EDDCE4896FF7C97B7CA41BEDDFE9A460996B632F8EE631DCDCAF38F1` |
| `detection_report.py` | `916D4091E2F21B766D983A3038F4866699EA87B25374497A20CE47656D345E97` |

`BASELINE_STAGE2A.json` preserves the authorized history: `detection_report.py` old hash `4A5007DA8B7501DB3B5BB7CA4C5CE913C0182114C7F480462C1E00D6E3A7AC76`, new hash above, reason “重复事件需按来源区分，引入event_id”, approved date 2026-11-24. The separate `core/consistency.py` allowed-change history is also retained in that JSON.

### Stage 2b-1：全部14个 `files` 登记项

| 文件 | SHA256 |
|---|---|
| `core/consistency.py` | `3DF18F91EDDCE4896FF7C97B7CA41BEDDFE9A460996B632F8EE631DCDCAF38F1` |
| `core/cleaning.py` | `5E7A9DDE5010C5EEBE308C38EEDA3A48362F3CCF5249DA4B3221DF7168304358` |
| `core/duplicate_utils.py` | `9E3D08CC01C393F9B523478DEEAFE221235DE5B16541D4326187050B9DDC2270` |
| `detection_report.py` | `916D4091E2F21B766D983A3038F4866699EA87B25374497A20CE47656D345E97` |
| `tests/test_cleaning.py` | `7ABB0E33343E5DE3E1B81325002BA92707339EEC58A27E237397FD01D47B5FDC` |
| `tests/test_duplicate_trace.py` | `7ABC0B0E9C258FB62C93CB42BCDC34A7F6A83F4799183B6598CCA09961ADA545` |
| `tests/test_gate_context.py` | `11BB3FBF8A257B04359637A5DA6C6AF3316FE0E3E9B2F674ECC70637F1844850` |
| `tests/test_consistency.py` | `53DCA732EFCB9D44612D9CC31D3A7C2343AB90F0B5F720372603BCE729A2197B` |
| `tests/test_trace_coverage.py` | `1CEB1E93C416660A56738ECBC40845C81A8449B526756191FB18701FDF168886` |
| `tests/_trace_fixtures.py` | `68253F8BD535733825FC9E117E4D2AC7B251EF3D4F9E0FD7CC046C0B45D6C975` |
| `tests/test_baseline_stage2a_frozen.py` | `F156DF1C39AC9996C3B1CDE80368C49B2757794FCA7005E7C2DD4138F6ED902C` |
| `tests/test_baseline_stage2b1.py` | `63C4BF61768928B63B455D76B0AC59D64F021726B74247C1AA77B0561F8D3CDB` |
| `tests/test_detection_report_contracts.py` | `B49504D705F4098074A1E23D2B72E96202285729C714A52692A034C98784D74E` |
| `tests/test_duplicate_event_resolution.py` | `9D0ACE98E681C9BC4234F3DDBD0B1696F07D3CDB5BD66A89E3F5091D69DE2843` |

### Baseline JSON file hashes

| 基线文件 | SHA256 |
|---|---|
| `BASELINE_STAGE1.json` | `93D9981B2136CC95FF8CB5A47697906494845AA9A823A8EA437E80636810CDE6` |
| `BASELINE_STAGE2A.json` | `B12AE47FA73F446ABCFDFDB6DBB57AF1E8302FA93C294480455C418B4B73F9E9` |
| `BASELINE_STAGE2B1.json` | `71B0A33F0F94C178C2A87C4E31D3EE4BD079DACD84E9ACA4D88DCC05607F9856` |

`BASELINE_STAGE2B2.json` is registered with `acceptance_status: complete`. It includes `formula_pairing.py`, the workbook generator, the fixture workbook, the integration and baseline tests, and the approved unknown-limit BDL repair cross-stage hashes.

## 4. Stage 2b-2a implementation and test evidence

`formula_pairing.py` reads the existing workbook/layout objects and does not write to source workbooks. It tokenizes formulas without `eval`/`exec`; supported forms are cell references, numeric constants, `*`, `/`, parentheses, absolute references, same-sheet and cross-sheet references, and quoted sheet names. Unsupported formulas return “含公式，未解析”; unresolved sheet/cell references return “引用无效”. `FormulaFlag` records the formula sheet/cell/text, multiplier, dependency sheet/cell, cached value, status, and reason.

The workbook pairing identifies raw/corrected roles and groundwater/surface-water types, pairs unique sample/ion values, records source trace IDs and values, calculates corrected/raw ratios, and flags formula multiplier differences using a configurable relative tolerance (default 1%). It cross-checks formula source sheet/cell against the raw cell paired in the difference row. Duplicate IDs, missing samples/ions, ambiguous pairing, invalid formula references and uncertain classifications become unresolved issues. In-memory confirmations include user, time, rationale and associated trace IDs, and serialize to dictionaries.

Formula-derived values create confirmation issues. The four-sheet workbook exercises raw/corrected groundwater and surface water, cached and uncached formulas, formula mismatch, unmatched/duplicate/space-normalized IDs, zero and missing values, merged K+Na and unknown columns. Integration tests call the production `compute_cbe_verified()` separately for raw and corrected datasets. Corrected CBE remains blocked until applicable issues are explicitly resolved.

The XML fixture writes formula cached `<v>` values directly into the XLSX package. There are tests for both cached values present and absent. The focused 2b-2a tests last ran as `30 passed`; this is the prior phase report. Historical full-suite evidence from the earlier Python 3.12 environment follows:

```text
Python 3.12.14, pytest 9.2.0, xlrd 2.0.2
Command: python -m pytest -o addopts= --tb=no -ra
Collected: 516
Passed: 516
Failed: 0
Skipped: 0
Duration: 7.17s
```

Current Stage 2b-2 verification after the approved BDL repair:

```text
Python 3.14.6, pytest 9.0.3, pandas 3.0.3, numpy 2.4.6, openpyxl 3.1.5
xlrd: not installed
Command: D:\\Anaconda3\\python.exe -m pytest -p no:cacheprovider -o addopts= -q -ra
Collected: 535
Passed: 535
Failed: 0
Skipped: 2 (.xls tests require xlrd)
Duration: 8.44s
```

The approved `<检出限` BDL repair is covered by focused tests and the full suite below.

## 5. Current temporary allowlist

`tests/test_unregistered_files.py` currently contains exactly:

| File | Reason |
|---|---|
| `core/__init__.py` | Existing package exports; absent as a distinct item from the Stage 1/2a/2b-1 manifests. |
| `scripts/check_phase1.py` | Existing manual Stage 1 diagnostic script, not a production calculation entry. |

`formula_pairing.py` and `scripts/make_sample_xlsx.py` are registered in `BASELINE_STAGE2B2.json`. The guard scans non-test `.py` files and requires a baseline entry or explicit allowlist entry.

## 6. Approved raw/corrected data identities

The user approved the following design:

- `raw` and `corrected` are separate data identities, each with its own trace records.
- Raw groundwater and raw surface water may enter their own verified CBE calculations under the existing gate.
- Corrected groundwater/surface-water values are stored separately and may enter a separate CBE only after required user confirmations.
- Never merge corrected rows into raw data or overwrite raw values. Keep both results separately labeled `raw` and `corrected`.
- Formula multiplier agreement is only a numerical consistency check; it is not user approval.
- Formula source, correction rationale, sample pairing, unit/quality issues and formula-derived basis each require their own applicable confirmation. Any unresolved required issue blocks corrected formal CBE.
- Results may be compared, but the two datasets are not one combined analytical batch.

All formal computation must continue to use `core.consistency.compute_cbe_verified()` with `trace_table` and `detection_report`. No unsafe test-only entry point may be used by production code; `core/` must remain independent of UI libraries.

## 7. Next work and stop line

The approved minimal repair changes `core/cleaning.py`: `<检出限` and its supported normalized full-width form are `unknown_limit` BDL; all BDL methods return no replacement for this token; cleaning records `UNPARSEABLE_BDL` and DetectionReport keeps the formal gate blocked. The before/after hashes and authorization are recorded in `BASELINE_STAGE2B1.json`.

Stage 3A was formally accepted and frozen on 2026-11-25. Stage 3B implementation and full-suite verification are complete and awaiting independent review. Stage 3C remains stopped.

## 8. New-session checklist

The next AI must:

1. Read `PROJECT_CONTEXT.md`, all existing `BASELINE_*.json`, and this handoff first.
2. Verify current project structure and re-hash all protected Stage 1, 2a and 2b-1 files.
3. Confirm the current allowlist and `BASELINE_STAGE2B2.json` entries.
4. Review the approved `<检出限` change record and before/after hashes.
5. Preserve Stage 3A and all earlier frozen files; do not start Stage 3C.

The Stage 3A QC module is observational and does not modify frozen gate behavior.
