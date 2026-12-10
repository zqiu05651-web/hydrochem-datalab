# Stage 3B 数据诊断设计与实现记录

日期：2026-11-25  
状态：已实现，正式验收并冻结（2026-11-25）  
基线：`BASELINE_STAGE3B.json`（Stage 3B 独立登记；Stage 3 整体仍为 `in_progress`）

## 1. 目标与边界

Stage 3B 只把 Stage 3A 已生成的质量发现整理成可追溯诊断，帮助人工理解规则结果。模块不重新执行质量检查，不判断水样是否真实可靠，不作地质因果解释，也不修改输入、上游状态或原始数据。

Stage 3A 已由用户正式批准验收并冻结，定位为只读 `QualityReport` 生成器。其有效验收状态读取 `BASELINE_STAGE3A.json` 的 `formal_acceptance_record.status`，当前为 `accepted_and_frozen`；`acceptance_status` 保留历史实现状态，不作为当前验收状态判断依据。Stage 3A 不包含正式 CBE 门禁适配器；QC 的 `blocking` 只表示质量控制层复核提示，不连接正式 CBE 门禁。该批准和边界见 `STAGE3A_ACCEPTANCE_2026-11-25.md` 的正式验收记录。

## 2. 实际接口与调用关系

唯一公开调用接口为：

```python
run_diagnostics(quality_report: QualityReport) -> DiagnosticReport
```

首版不提供 `config` 参数。模块位于 `core/diagnostics.py`，输入只接受 `core.quality_control.QualityReport`，输出是内存中的 `DiagnosticReport`。输入 SHA256、源 QualityReport run ID、源 finding ID 和 trace ID 会保留在结果中；诊断 `run_id` 每次独立生成，稳定 `diagnostic_id` 按规则版本、输入文件 SHA256、样品、字段、类型和来源标识生成。

```text
Excel / 上游对象
  -> Stage 2 清洗、追溯、配对及正式确认状态
  -> Stage 3A run_quality_checks(...) -> QualityReport
  -> Stage 3B run_diagnostics(quality_report) -> DiagnosticReport
```

Stage 3B 不接收原始 Excel、`TraceTable`、`DetectionReport`、`PairingReport`、原始 DataFrame、`CleaningResult` 或 CBE 结果。它只读取 `QualityReport`，不修改该对象，不调用 `mark_resolved()`，不自动确认 BDL，不改变正式 `compute_cbe_verified()` 门禁，也不写文件。

## 3. 已实现诊断行为

- 对 Stage 3A 已登记的 15 条规则，保留规则类型映射、原始观察值、阈值、证据、限制、源 finding ID 和 trace ID。
- 分类为 `recorded_state`、`rule_anomaly` 或 `not_assessable`。未知 `rule_id` 或不支持的 `rule_version` 保留源证据并标为 `not_assessable`。
- 对数值 BDL 替代记录（`rule_id=bdl_handling`、`severity=info`、`finding_type=bdl_replacement_recorded`）标为 `recorded_state`；提示人工核对处理方式是否符合项目规则。该提示不表示已确认，不生成“检出限信息不足”的原因，也不改变 BDL 状态。
- 未解决 BDL 继续保留其原始 `unresolved` 状态、证据和人工核查假设；不会套用“替代已记录”的专用分类文案。
- 原始值与修正值差异只描述已有证据，不增加阈值、不判断差异错误。
- 同一样品的共现诊断只纳入分类为 `recorded_state` 或 `rule_anomaly` 的 finding；`not_assessable` finding 保留在逐项诊断中，但不参与共现。共现结果只表示关联，不代表因果关系。
- 可能原因是有限、固定且需人工核实的假设；不可评估项不补造原因或数据。

## 4. 结构和稳定性

`DiagnosticFinding` 包含诊断 ID/类型、样品和字段、分类、触发条件、观察值、证据、结论、可能原因及其人工核实状态、复核建议、可信程度、适用限制、源 finding ID 和 trace ID。`DiagnosticReport` 包含独立 `run_id`、源 QC run ID、输入 SHA256、诊断规则版本、结果和生成时间，并支持字典 JSON 往返。

相同输入与规则产生相同 finding 的 `diagnostic_id`，每次执行的 `run_id` 独立。未知规则/版本的稳定身份也保留源规则版本和 source finding ID。输入校验失败时抛出明确的 `TypeError` 或 `ValueError`，不会返回部分报告。

## 5. 测试与验收结果

`tests/test_diagnostics.py` 覆盖分类、15 条 Stage 3A 规则映射、BDL 与未解决状态、共现过滤及非因果说明、未知规则/版本、稳定诊断 ID 与独立 run ID、JSON 往返、Golden Sample A/B、只读性和正式门禁隔离。`tests/test_baseline_stage3b.py` 校验 Stage 3B 文件哈希、上游基线引用和 Stage 3A 六个冻结文件。

本轮实际测试结果：诊断专项 33 passed；Stage 3B 与历史专项 244 passed；历史冻结/未登记守卫 34 passed。无 `xlrd` 全量为 654 passed、0 failed、2 skipped；临时离线依赖加载后全量为 656 passed、0 failed、0 skipped。无依赖时仅两项既有 `.xls` 测试按原规则跳过；依赖环境下两项均实际执行。环境、样例工作簿 SHA256、冻结核对和门禁隔离断言详见 `BASELINE_STAGE3B.json` 与 `STAGE3B_IMPLEMENTATION_2026-11-25.md`。

## 6. 历史基线和冻结状态

Stage 3B 引用 Stage 1、Stage 2A、Stage 2B-1、Stage 2B-2 当前获批修订及 Stage 3A 正式验收后的基线身份。Stage 2B-2 原始基线 SHA256 为 `50EDF6D3F8795CF6D2E42D9116AEB9F50E393CB91B6FFB168BF431708217C32A`；经用户批准的工作簿元数据稳定化修订基线 SHA256 为 `13CBC8072D085EBE348810C98739A3B164F51BB489550391A7F7F30BB0F0B1DA`。修订原因是稳定 `docProps/core.xml` 的 `dcterms:modified` 时间戳；修订登记见 `BASELINE_STAGE2B2.json` 的 `revision_history[revision=2026-11-25-workbook-metadata-determinism]`。历史值未覆盖。

Stage 1 至 Stage 3A 的冻结代码、测试及历史基线不属于本轮修改范围。Stage 3B 修复仅登记到独立 `BASELINE_STAGE3B.json`。本记录与项目上下文属于维护文档，不加入生产代码哈希清单。Stage 3B 有效验收状态为 `accepted_and_frozen`，登记于 `BASELINE_STAGE3B.json` 的 `formal_acceptance_addendum.status`，正式验收记录见 `STAGE3B_ACCEPTANCE_2026-11-25.md`；基线 `acceptance_status` 保留实现期历史状态。Stage 3 整体仍为 `in_progress`；本轮不启动 Stage 3C、阶段4或阶段5。

## 7. 已知限制

1. 诊断只解释 QualityReport 已有 findings，不读取原始工作簿或独立重算 QC。
2. 共现以相同 `sample_id` 为关联依据；它不证明共同原因或样品无效。
3. Stage 3A 的 finding identity 未把 sheet 作为独立字段；Stage 3B 保留现有 finding/trace 标识，不在本轮扩展身份规则。
4. 报告只驻留内存，不提供持久化或审计日志；持久化属于尚未启动的 Stage 3C 范围。
