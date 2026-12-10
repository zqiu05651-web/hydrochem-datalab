# Stage 3C P1 sample_ids 隔离修复复核记录

日期：2026-11-25。基线 v1.0.2；状态：implementation_complete_pending_review。

## 根因与修复

record() 曾将 adapter 的运行累计 sample_ids 合并入每个新事件，又将新事件样品回填累计集合。BDL 和单位确认路径也更新该集合，导致后续事件、批次及无样品操作错误关联先前样品。哈希链可忠实记录错误业务关联，因此单靠哈希验证无法发现这种语义错误。

本轮只修改生产文件 audit_trail/adapter.py：删除累计集合及所有写入点；保留 AuditEvent 对事件级样品的校验、去重及排序。operation() 增加本次调用的 sample_ids 作用域，使已知输入样品能够关联本次开始及失败事件。所有包装路径均已检查。model/store、schema、正式 CBE 门禁及 Stage 1–3B 冻结代码、测试、基线和验收记录未修改。未改写既有 SQLite 历史。

修复前：依次记录 S1、S2、批次 b1(S3)、批次 b2(S4)、无样品导出时，样品集合依次为 [S1]、[S1,S2]、[S1,S2,S3]、[S1,S2,S3,S4]、[S1,S2,S3,S4]。
修复后：依次为 [S1]、[S2]、[S3]、[S4]、[]。每个单样品查询仅命中其实际事件，原始复现 JSON 作为交付证据保留。

## 样品关联路径核查

| 方法 | 当前样品来源 |
|---|---|
| record | Only caller event samples; AuditEvent validates, sorts and deduplicates. No cumulative state. |
| operation | Current-call sample_ids default empty; current start/failure/completion context only. |
| register_batch | Only samples explicitly supplied for this batch; later batch context does not carry samples. |
| import_workbook | No sample source; start/success/failure samples empty. |
| layout_and_mapping | No inferred sample membership; events empty. |
| build_traces | Completion samples from newly built trace records; no previous event samples. |
| clean | Start/failure from input traces, completion from current CleaningResult. |
| record_bdl | Summary from current BDL records; each child from its own detail records; no adapter state update. |
| resolve_duplicates | Only samples in current resolutions; never all records in the trace table. |
| pair | Current explicit samples and current pairing results; no run history. |
| confirm_pairing_issue | Only the selected current issue sample. |
| record_external_confirmation | Only the actual externally confirmed item sample. |
| record_cleaning_confirmations | Each event links only its confirmed current row. |
| compute_cbe | Start/failure from current source index; completion from current verified result index. |
| quality_checks | Current explicit/input/report samples only. |
| diagnostics | Current explicit/QualityReport/DiagnosticReport samples only. |
| export_result | No sample source; events empty. |
| AuditStore.start_run/end_run | Lifecycle events remain sample-free; lifecycle constraints unchanged. |

## 本轮真实测试

| 范围 | passed | failed | skipped | 秒 |
|---|---:|---:|---:|---:|
| 新增 sample_ids 隔离专项 | 20 | 0 | 0 | 5.59 |
| 原 adapter/integration 专项 | 19 | 0 | 0 | 6.23 |
| Stage 3C 全部模块专项 | 104 | 0 | 0 | 14.864 |
| Stage 3C 基线与未登记文件守卫 | 7 | 0 | 0 | 0.496 |
| Stage 3A/3B 回归 | 116 | 0 | 0 | 3.367 |
| Stage 1–3B 历史回归 | 654 | 0 | 2 | 10.916 |
| 默认环境全量 | 762 | 0 | 2 | 24.599 |
| 离线 xlrd/xlwt 全量 | 764 | 0 | 0 | 25.055 |
| 最终全部基线与文件登记守卫 | 38 | 0 | 0 | 1.037 |

新增 20 项隔离专项；Stage 3C 模块加独立守卫合计 111 passed。默认环境无 xlrd/xlwt，两个既有 .xls 用例按原规则跳过；离线环境 xlrd 2.0.2 / xlwt 1.3.0 下两项均实际执行通过，依赖保留在项目外，未加入仓库。

Python 3.14.6、pytest 9.0.3、pandas 3.0.3、numpy 2.4.6、openpyxl 3.1.5、SQLite 3.53.2。

新增测试的初次运行有 18 passed / 1 failed（单离子夹具未达到现有横向布局识别要求）；第二次有 19 passed / 1 failed（应断言项目专用 MissingExcelFileError）。补全合成夹具并使用实际异常类型后，20 passed / 0 failed / 0 skipped；完整专项和两种全量测试随后全部通过。没有删除测试、降低断言或跳过失败，所有原始 JUnit 记录均保留。

## 查询、数据库与导出结果

- 同一 adapter 连续 b1/S1、b2/S2：各事件、各 batch 查询与 sample 查询均精确匹配，未发生串样。
- 批次多样品 S1/S2/S3：三个查询均找到同一事件，未携带此前样品。
- S1 清洗、S2 配对、S3 CBE、S4 QC、S5 诊断：开始/完成事件均只关联当前样品；黄金样品 A 输入和 CBE 期望值未改。
- 未确认 BDL 的 CBE 阻断事件只关联本次样品；原 DetectionReport 状态保持不变。
- BDL 分批汇总与明细、重复确认、配对确认和单位确认均只关联各自参与者。
- 正式 payload、event_samples、query_events 与完整 JSONL 逐条一致；完整导出独立验证和数据库哈希链验证均通过，tip hash 相同。
- event_samples 增加、删除及改绑三种篡改均被一致性检查发现；即使查询不存在的样品也明确拒绝，完整导出同样拒绝；事件 payload 和 tip hash 未被修改。

## 修改与新增文件

修改：audit_trail/adapter.py、BASELINE_STAGE3C.json、PROJECT_CONTEXT.md、STAGE3C_DESIGN_2026-11-25.md。
新增：tests/test_audit_sample_isolation.py、本修复记录、STAGE3C_P1_SAMPLE_ISOLATION_VERIFICATION_2026-11-25.json。
原有测试文件均未修改。对照以修改前快照为依据；当前目录不是 Git 工作树。

| 修改文件 | 修改前 SHA256 | 修改后 SHA256 |
|---|---|---|
| BASELINE_STAGE3C.json | 3CA3DBE2C727839D3E30FCE0E728B9806820F91FE466FAD15E4E7E339A34923D | 0346DA920F30AEAA4C7DE5247325EC9B7DC8E5D0241F366F3FD898C1701E8816 |
| PROJECT_CONTEXT.md | 89F8EE0FD5C8D2430CD70A7FB97A48E4EA298C4785283D46CDF86FED3CE25D35 | E607DF07701DED30314D27EA8D77259F22085B49939C8F84FCF16AE3474DAEA8 |
| STAGE3C_DESIGN_2026-11-25.md | E51EA976AC957C9F3145F16240E8D54EA19DA8F66A37C3E54032FE0DCFA4F710 | 5A50C60AE4678A285964653573E3503B3F0E9CC11B449C5D654BAA252D5628DE |
| audit_trail/adapter.py | D4AF4343978DDD624A0DB63F6E470F65D85F34FBE05B66775C05992B80D797A9 | 9D3DA6A828062BD65A54A6FA4A6B5C2856B3C546E3832EFE8ADD744F65ACECB6 |

新增测试 SHA256：B676946CDE669DD6954FD4738CA4BD9B904622E63514F127881258FD6312AE30。
本报告及验证 JSON 的完整 SHA256 见 ZIP 外部文件清单，避免文档自引用摘要。

## 历史冻结核查

共 37 个不重复的历史登记文件、51 条文件哈希引用及 6 份上游基线身份逐条匹配；Stage 3A 六个文件和 Stage 3B 三个文件全部保持原哈希。全部修改前已存在文件仅四个获准文件发生变化；未登记生产 Python 文件为 0。

| 基线 | 修改前 SHA256 | 修改后 SHA256 | 结果 |
|---|---|---|---|
| BASELINE_STAGE1.json | 93D9981B2136CC95FF8CB5A47697906494845AA9A823A8EA437E80636810CDE6 | 93D9981B2136CC95FF8CB5A47697906494845AA9A823A8EA437E80636810CDE6 | 匹配 |
| BASELINE_STAGE2A.json | B12AE47FA73F446ABCFDFDB6DBB57AF1E8302FA93C294480455C418B4B73F9E9 | B12AE47FA73F446ABCFDFDB6DBB57AF1E8302FA93C294480455C418B4B73F9E9 | 匹配 |
| BASELINE_STAGE2B1.json | 71B0A33F0F94C178C2A87C4E31D3EE4BD079DACD84E9ACA4D88DCC05607F9856 | 71B0A33F0F94C178C2A87C4E31D3EE4BD079DACD84E9ACA4D88DCC05607F9856 | 匹配 |
| BASELINE_STAGE2B2.json | 13CBC8072D085EBE348810C98739A3B164F51BB489550391A7F7F30BB0F0B1DA | 13CBC8072D085EBE348810C98739A3B164F51BB489550391A7F7F30BB0F0B1DA | 匹配 |
| BASELINE_STAGE3A.json | 74B1F690B227D96EF1FA9BEBCDB1B67A915E7B7669890F9E4ACD98CA005D007B | 74B1F690B227D96EF1FA9BEBCDB1B67A915E7B7669890F9E4ACD98CA005D007B | 匹配 |
| BASELINE_STAGE3B.json | 5B1EFEE155A0A1721D1B76811CEEDC784C93913086487DB52E80DC9634635311 | 5B1EFEE155A0A1721D1B76811CEEDC784C93913086487DB52E80DC9634635311 | 匹配 |

原始样例 Excel SHA256 前后均为：F5241B28D338D7F765694097D761903CC5ACB24662F213116DF0F382A5D8E30E。

## 基线纪律与遗留事项

BASELINE_STAGE3C.json 追加 P1 修订记录，保留修改前完整文件哈希、上一版基线身份及历史测试结果；本轮实际结果登记为 sample_isolation_validation。原设计批准哈希 0DCE9FD18A5F357DEC2092BF8647506C198176CFF10E5525147C16AD19B5A5D3 保持不变。Stage 3C 状态只能是 implementation_complete_pending_review，尚未正式验收冻结。

未发现本轮范围内尚未修复的代码缺陷。若既有数据库已记录被污染的关联，本修复不改写这些历史事件；历史业务语义需要独立核查，哈希链有效不等于样品关系真实。泛型 record() 的调用方仍须如实提供当前参与者；缺少可靠来源时为空，不推测样品。未启动 Stage 4/5 或接入外部 API。

交付 ZIP 仅排除嵌套历史 ZIP、缓存、临时文件、test_deps 及数据库/WAL/SHM/checkpoint 运行数据；不删除原工作树或外部历史归档。ZIP 本身 SHA256、大小、条目和逐文件清单由独立交付清单登记。
