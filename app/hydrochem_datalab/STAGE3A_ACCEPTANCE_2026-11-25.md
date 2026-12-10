# Stage 3A 正式验收与冻结记录

验收日期：2026-11-25  
状态：正式验收并冻结  
基线：`BASELINE_STAGE3A.json` v0.3.0

## 验收范围

Stage 3A 是只读质量控制模块，生成独立 `QualityReport`。它可以读取清洗、追溯、DetectionReport、PairingReport 和已验证的 CBE 结果，但不得修改这些对象、自动确认 BDL、调用 `mark_resolved()` 或改变正式计算门禁。`QualityFinding.blocking` 只表示 QC 层面的复核提示。

```text
gate_adapter_implemented = false
qc_blocking_is_not_connected_to_formal_gate = true
```

正式 CBE 放行仍完全由原有 `compute_cbe_verified()` 门禁决定。QC 通过不代表数据真实可靠，也不代表数据满足正式计算条件。

## 冻结文件与 SHA256

以下六个 Stage 3A 文件已逐项复核，与 `BASELINE_STAGE3A.json` 登记值一致：

| 文件 | SHA256 |
|---|---|
| `core/quality_control.py` | `6D83640670897200130E2AF6E6A188C5F90D3156102A02C73DEBB681B9BEA626` |
| `core/quality_control_rules.py` | `9B5DB9C1B646B14B72264B86A4EEF149AF8F18F07B2B640AFF6DAF83133211A9` |
| `tests/test_quality_control.py` | `4A5C93555E6F07B7B301FF3F6D6AD648D620881EEDAAF67F214B922BC3AA2590` |
| `tests/test_quality_control_b_rules.py` | `F49A048D667B42FC5615A9666C2FDA99EA181B51FD5172635F2ACDB83DEA824D` |
| `tests/test_stage3a_gate_isolation.py` | `0B45FC1F60FE38C41BA55C95E12AB09C85A74E574323886D6DF478C2ED376DE8` |
| `tests/test_baseline_stage3a.py` | `3B0A293CB14ED8AF94D75D67AC74D385E1974414F3D6E9C1A06C2F6A5B7B3F83` |

Stage 1、Stage 2A、Stage 2B-1 的登记冻结文件均通过哈希检查。Stage 2B-2 的原始基线 SHA256 为 `50EDF6D3F8795CF6D2E42D9116AEB9F50E393CB91B6FFB168BF431708217C32A`，该历史身份保留；现行获批修订基线 SHA256 为 `13CBC8072D085EBE348810C98739A3B164F51BB489550391A7F7F30BB0F0B1DA`。修订仅稳定 `docProps/core.xml` 中 `dcterms:modified` 时间戳，原因是消除相同生成输入下非必要的元数据时间差异；正式修订记录位于 `BASELINE_STAGE2B2.json` 的 `revision_history[revision=2026-11-25-workbook-metadata-determinism]`。修订生成器哈希和验证记录也登记在该记录中。没有重写历史身份。

Stage 3A manifest 在正式验收记录追加前的文件 SHA256 为 `46E1DD1A8DB23C8B8DA30832F0A94BD753FAF58B6912ACAB7D08392C5B6F56B4`；追加 `formal_acceptance_record` 后当前文件 SHA256 为 `74B1F690B227D96EF1FA9BEBCDB1B67A915E7B7669890F9E4ACD98CA005D007B`。原始 Stage 3A manifest 身份可由前值辨认，当前值由 Stage 3B 基线的上游引用固定；六个冻结生产/测试文件的 SHA256 未变。

本次保留 `BASELINE_STAGE3A.json` 中原有 `acceptance_status` 字段及六个冻结文件哈希。原 Stage 3A 基线守卫把该字段作为基线创建时的状态契约，修改它会要求改变已冻结测试逻辑。因此本次以追加的 `formal_acceptance_record` 登记后续正式验收状态；当前有效状态为 `accepted_and_frozen`。

## 实际测试结果

本轮在 Python 3.14.6、pytest 9.0.3、pandas 3.0.3、numpy 2.4.6、openpyxl 3.1.5 环境运行完整测试：

```text
619 passed, 0 failed, 0 skipped
```

离线包 SHA256 为 `E33CBEAF8CDF7A2A143B3B646221C19C30F77436177C72AA193F306FD30DE528`，与用户提供的值一致。wheel 在项目目录外临时安装；`xlrd 2.0.2` 与 `xlwt 1.3.0` 两项 `.xls` 依赖均从离线包加载，因此两项原有 `.xls` 测试实际执行，没有跳过。

此前无 `xlrd` 的完整测试记录为 `617 passed, 0 failed, 2 skipped`，这是既有验收证据，本轮没有再次模拟无依赖环境。Stage 3A 规则与门禁隔离专项此前记录为 74 passed；Stage 3A 及历史冻结守卫此前记录为 105 passed；Stage 2B-2 专项此前记录为 42 passed。本轮重跑的全量测试包含这些测试文件。

样例工作簿 `tests/fixtures/sample_hydrochem.xlsx` 检查前后 SHA256 均为：

```text
F5241B28D338D7F765694097D761903CC5ACB24662F213116DF0F382A5D8E30E
```

冻结守卫检查通过，未发现冻结文件变化。归档时须排除缓存和临时依赖目录；项目 ZIP 应包含当前正式冻结记录，并对归档内容做逐文件校验。

## 遗留事项

以下事项不影响本次验收，Stage 3A 冻结后不得以此为由改动其生产代码或已冻结测试：

1. `finding_id` 目前未包含工作表；未来支持多工作表诊断时可评估把 sheet 纳入稳定身份。
2. `QualityReport` 目前未记录 `units_map`、水体类型映射和规则配置的指纹。
3. 空 `TraceTable` 时仍逐离子报告追溯缺失；缺少 `CleaningResult` 默认生成汇总提示。

## 冻结清单

- Stage 3A 生产文件与测试逻辑不再修改。
- Stage 1、Stage 2A、Stage 2B-1、Stage 2B-2 历史冻结文件不修改。
- QC 不写入 DetectionReport，不调用 `mark_resolved()`，不修改人工确认状态。
- QC finding 不接入 `compute_cbe_verified()` 门禁。
- 本记录与上下文文档属于维护文档，不进入生产文件哈希范围。

## Stage 3A 正式批准决定引用

用户已正式批准 Stage 3A 验收并冻结。批准范围为只读质量控制报告：不实现门禁适配器、不修改正式计算门禁；QC blocking 仅表示质量控制层面的复核提示。`BASELINE_STAGE3A.json` 原有 `acceptance_status` 与六个冻结文件哈希保持原样，正式状态由本记录前述 `formal_acceptance_record.status=accepted_and_frozen` 登记。后续 Stage 3B 只消费 `QualityReport`，不得重新打开 Stage 3A 生产代码或测试。
