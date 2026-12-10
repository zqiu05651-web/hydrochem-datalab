# Stage 3B 正式验收记录

验收日期：2026-11-25  
模块：只读数据诊断模块 Stage 3B  
基线版本：`BASELINE_STAGE3B.json` v1.0.1  
有效验收状态：`accepted_and_frozen`

## 验收范围与约束

Stage 3B 已通过功能验收并正式冻结。模块只读消费 Stage 3A 的 `QualityReport`，输出内存中的 `DiagnosticReport`。只读约束和正式 `compute_cbe_verified()` 门禁隔离测试通过；诊断不会改写 `QualityReport`、`DetectionReport` 或人工确认状态，也不会自动确认或解决任何问题。Stage 3A 不包含正式 CBE 门禁适配器。

本记录将验收决定与实现期测试结果汇总供追溯。`BASELINE_STAGE3B.json` 的 `formal_acceptance_addendum.status` 是当前正式验收状态，值为 `accepted_and_frozen`。原 `acceptance_status` 保留其实现登记时的原值 `implementation_complete_pending_review`；该字段不覆盖历史测试记录。Stage 3 整体仍为 `in_progress`，Stage 3C、阶段4和阶段5未启动。

## 已登记冻结文件哈希

Stage 3B 基线登记的三个文件与当前文件匹配：

| 文件 | SHA256 |
|---|---|
| `core/diagnostics.py` | `6AA958569B343F535C3DABA52B6EFEA7E7E8CA26A0ADAC90A89BDB67B9CF5B05` |
| `tests/test_diagnostics.py` | `4227DF22A86C367AB27BD37E94B5281A4D164564911F2B1CF9A103160DB231D5` |
| `tests/test_baseline_stage3b.py` | `28C5C7E21D7C19955A09AD21721DE78D60C611DA263491EB14B716B151987FC2` |

Stage 3A 六个冻结文件与 `BASELINE_STAGE3A.json` 登记哈希匹配；其正式状态由 `formal_acceptance_record.status` 确认，为 `accepted_and_frozen`。Stage 3A 基线及冻结文件在本轮均未修改。

## 已记录测试结果

以下是 Stage 3B 功能验收和上一轮复核中已经实际执行并登记的结果。本轮仅做交付 ZIP 清理与状态说明，未重跑测试；没有把历史结果表述为本轮新运行结果。

| 测试组 | 已登记结果 |
|---|---|
| Stage 3B 专项 | 33 passed / 0 failed / 0 skipped |
| Stage 3B + Stage 3A + 历史回归专项 | 244 passed / 0 failed / 0 skipped |
| Stage 1–3A/Stage 2B-2 基线与未登记文件守卫 | 34 passed / 0 failed / 0 skipped |
| 默认环境全量测试 | 654 passed / 0 failed / 2 skipped |
| 临时离线 xlrd/xlwt 环境全量测试 | 656 passed / 0 failed / 0 skipped |
| 只读约束及正式 CBE 门禁隔离 | 通过 |

默认环境的两个 skipped 是既有 `.xls` 测试在无 `xlrd` 时按原规则跳过；离线依赖环境下两项均实际执行并通过。完整环境和命令记录见 `BASELINE_STAGE3B.json`、`STAGE3B_IMPLEMENTATION_2026-11-25.md`。

## 交付包清理

本次只从最终交付 ZIP 中排除旧的 `hydrochem_datalab_阶段3A冻结_阶段3B实现复核版_2026-11-25.zip` 副本。项目目录及项目外的历史归档均未删除；缓存、临时文件和 `test_deps` 未纳入最终 ZIP。清理后的归档成员数、文件大小、完整性和 SHA256 记录在本轮交付报告中。
