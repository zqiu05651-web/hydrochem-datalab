# Stage 3B 增量修复与最终验收准备记录

日期：2026-11-25  
状态：正式验收并冻结（2026-11-25）  
基线：`BASELINE_STAGE3B.json` v1.0.1  
设计：`STAGE3B_DESIGN_2026-11-25.md`

## 修改范围与结果

Stage 3A 已正式验收并冻结。其有效验收状态读取 `BASELINE_STAGE3A.json` 的 `formal_acceptance_record.status`，当前值为 `accepted_and_frozen`；原 `acceptance_status` 保留历史实现状态，不作为当前验收状态判断依据。Stage 3A 不包含正式 CBE 门禁适配器。

| 文件 | 修改 |
|---|---|
| `core/diagnostics.py` | 对已记录数值 BDL 替代 finding 准确分类为 `recorded_state`；提供固定人工核查提示，不生成“检出限信息不足”原因；共现分析排除不可评估 finding |
| `tests/test_diagnostics.py` | 新增已记录/未解决 BDL、可评估与不可评估共现组合、输入只读和非因果断言测试；既有 15 规则映射、未知版本、稳定 ID、Golden Sample、门禁隔离测试保留 |
| `BASELINE_STAGE3B.json` | 升至 1.0.1，追加式记录本次修订，保留旧基线 SHA256、旧代码/测试哈希和原测试记录；登记本轮测试及冻结核对 |
| `STAGE3B_DESIGN_2026-11-25.md` | 改为与实际接口及实现一致的设计记录 |
| `PROJECT_CONTEXT.md`、`STAGE3A_ACCEPTANCE_2026-11-25.md` | 明确 Stage 3A 已正式批准的只读验收边界及 Stage 2B-2 修订历史身份 |
| 最终交付 ZIP | 仅排除两份冗余 Stage 2B-2 ZIP 副本；项目中的历史归档文件保留 |

Stage 3B 生产和测试文件修改前/后 SHA256：

| 文件 | 修改前 SHA256 | 修改后 SHA256 |
|---|---|---|
| `core/diagnostics.py` | `81A76BB4417C325EBA79597B525A91FF1E9C78D605AAAB4D05E1C74958B40984` | `6AA958569B343F535C3DABA52B6EFEA7E7E8CA26A0ADAC90A89BDB67B9CF5B05` |
| `tests/test_diagnostics.py` | `4EBEBE5BD52FACA01EFCD5EC0D7D7CD335655DDD0C2473C6BF452E12576D9FE3` | `4227DF22A86C367AB27BD37E94B5281A4D164564911F2B1CF9A103160DB231D5` |
| `tests/test_baseline_stage3b.py` | `28C5C7E21D7C19955A09AD21721DE78D60C611DA263491EB14B716B151987FC2` | 未修改，哈希相同 |

## 测试与门禁隔离

实际运行环境：Python 3.14.6、pytest 9.0.3、pandas 3.0.3、numpy 2.4.6、openpyxl 3.1.5。默认环境没有 `xlrd`。用户提供的离线包 SHA256 `E33CBEAF8CDF7A2A143B3B646221C19C30F77436177C72AA193F306FD30DE528` 与登记值一致；包内 xlrd/xlwt wheel 哈希也与历史记录一致。`xlrd 2.0.2`、`xlwt 1.3.0` 通过临时目标目录加载，运行后移除。

| 测试组 | 实际结果 |
|---|---|
| Stage 3B `tests/test_diagnostics.py` | 33 passed，0 failed，0 skipped |
| Stage 3B + Stage 3A/历史专项（诊断、QC、CBE、Stage 1–3A/2B-2 基线与集成、未登记文件） | 244 passed，0 failed，0 skipped |
| Stage 1–3A/Stage 2B-2 基线与未登记生产文件守卫 | 34 passed，0 failed，0 skipped |
| 全量测试，无 xlrd | 654 passed，0 failed，2 skipped；仅两项既有 `.xls` 测试因缺 xlrd 按原规则跳过 |
| 全量测试，临时离线 xlrd/xlwt | 656 passed，0 failed，0 skipped；两项 `.xls` 测试实际执行 |

诊断门禁隔离测试实际比较了诊断前后的正式 `compute_cbe_verified()` 结果，确认未确认 BDL 仍以 `UnconfirmedIssueError` 阻断；同时断言输入 `QualityReport`、数据表、追溯表、`DetectionReport` 均未变化。诊断没有自动确认或解决事件。Stage 3A 原有只读 QC 门禁隔离测试也在 244 项专项中通过。

## 冻结基线和原始文件核对

Stage 3A 六个冻结文件 SHA256 与 `BASELINE_STAGE3A.json` 完全一致：

| 文件 | SHA256 |
|---|---|
| `core/quality_control.py` | `6D83640670897200130E2AF6E6A188C5F90D3156102A02C73DEBB681B9BEA626` |
| `core/quality_control_rules.py` | `9B5DB9C1B646B14B72264B86A4EEF149AF8F18F07B2B640AFF6DAF83133211A9` |
| `tests/test_quality_control.py` | `4A5C93555E6F07B7B301FF3F6D6AD648D620881EEDAAF67F214B922BC3AA2590` |
| `tests/test_quality_control_b_rules.py` | `F49A048D667B42FC5615A9666C2FDA99EA181B51FD5172635F2ACDB83DEA824D` |
| `tests/test_stage3a_gate_isolation.py` | `0B45FC1F60FE38C41BA55C95E12AB09C85A74E574323886D6DF478C2ED376DE8` |
| `tests/test_baseline_stage3a.py` | `3B0A293CB14ED8AF94D75D67AC74D385E1974414F3D6E9C1A06C2F6A5B7B3F83` |

Stage 1、Stage 2A、Stage 2B-1 冻结基线 SHA256 分别为 `93D9981B2136CC95FF8CB5A47697906494845AA9A823A8EA437E80636810CDE6`、`B12AE47FA73F446ABCFDFDB6DBB57AF1E8302FA93C294480455C418B4B73F9E9`、`71B0A33F0F94C178C2A87C4E31D3EE4BD079DACD84E9ACA4D88DCC05607F9856`。Stage 2B-2 原始基线身份保留为 `50EDF6D3F8795CF6D2E42D9116AEB9F50E393CB91B6FFB168BF431708217C32A`；当前获批修订为 `13CBC8072D085EBE348810C98739A3B164F51BB489550391A7F7F30BB0F0B1DA`。修订仅稳定 `docProps/core.xml` 的 `dcterms:modified` 时间戳，正式记录见 `BASELINE_STAGE2B2.json` 的 `2026-11-25-workbook-metadata-determinism` 修订项。Stage 3A 正式验收基线身份为 `74B1F690B227D96EF1FA9BEBCDB1B67A915E7B7669890F9E4ACD98CA005D007B`。历史冻结守卫全部通过；没有修改 Stage 1–3A 冻结基线或门禁代码。

样例 Excel `tests/fixtures/sample_hydrochem.xlsx` 处理前后 SHA256 均为 `F5241B28D338D7F765694097D761903CC5ACB24662F213116DF0F382A5D8E30E`。

## 2B-2 冗余 ZIP 清理和交付

最终交付 ZIP 文件清单排除 `hydrochem_datalab_阶段2b-2b_最终版_2026-11-24.zip` 与 `hydrochem_datalab_阶段2b-2b_修复复核版_2026-11-24.zip` 两个冗余副本。项目目录中的历史归档文件未删除，Stage 2B-2 生产代码和冻结基线未修改。清理后的归档成员数量、内容完整性和 ZIP SHA256 在最终交付报告中记录。

## 已知限制

1. 诊断只整理 Stage 3A 已提供的 finding，不重新计算 QC，也不读取原始 Excel。
2. 共现只依据相同 `sample_id`；关联不证明共同原因。
3. Stage 3A finding identity 不单独纳入 sheet，Stage 3B 保留现有来源 ID，不扩展其身份。
4. 诊断只驻留内存；审计日志属于尚未启动的 Stage 3C。
5. Stage 3B 有效验收状态为 `accepted_and_frozen`，记录于 `BASELINE_STAGE3B.json` 的 `formal_acceptance_addendum`，详情见 `STAGE3B_ACCEPTANCE_2026-11-25.md`；实现期基线状态值保留作历史记录，不覆盖旧测试结果。本轮不启动 Stage 3C、阶段4或阶段5。
