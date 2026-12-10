# Stage 3C 操作审计与全流程追溯实现报告

日期：2026-11-25

**状态：implementation_complete_pending_review。未正式验收冻结；Stage 3 整体 in_progress。**

## 1. 本轮范围与文件

生产文件新增4个、测试新增4个；未修改任何既有业务代码、测试、历史基线或验收记录。仅在批准的设计文档末尾追加第12节实施记录。

| 新增文件 | SHA256（新增前不存在） |
|---|---|
| `audit_trail/__init__.py` | `A27B720815D0DD13F5D97F99C7F69C5D1B21AF5D5F97B2D82F8B61DDFBF72F1E` |
| `audit_trail/model.py` | `AA7EC7777B13599557356508D18AA6EE18B3F7B958888D41E36C344482B709B6` |
| `audit_trail/store.py` | `95ED94F1574D1777446CBE0DE40C3D8DE8905FCC0FF62619C8BC3314AF3AC8FB` |
| `audit_trail/adapter.py` | `135875AE6E83573F34164DF1739C26DF3751E82064DDD80E4515D7C8498A9AB5` |
| `tests/test_audit_model.py` | `3C16133E6BC185BA2A2011731D67241BF0402C5F401D61E69108C23B1D623AF0` |
| `tests/test_audit_store.py` | `A46846F23DD1D7025547FBD6400A7D2A9E9C921EB6F835D373A16D29C06C660E` |
| `tests/test_audit_integration.py` | `6D28790FD975CCCA617CDCD06D3A0E520CFFA871A7388C59A2E130AC51631C63` |
| `tests/test_baseline_stage3c.py` | `5DD7036E80D0F6DBDED363688737D72B333A0956B120A9B00A5A0C1172BE9E34` |

其他新增交付记录：`BASELINE_STAGE3C.json`、本报告和 `STAGE3C_VERIFICATION_2026-11-25.json`。设计文档修改前 SHA256：`0DCE9FD18A5F357DEC2092BF8647506C198176CFF10E5525147C16AD19B5A5D3`；追加记录后 SHA256：`B8455BE195784084FAD3F63FD40D3B6780BD57A4A0F9BDCB1AD50E8CFBAE5D8C`。

## 2. 模块、数据结构与接口

- model.py：不可变 AuditEvent 输入；StoredAuditEvent 存储层结果；UTC 时间、UUID、JSON 上限、敏感字段拒绝和专用异常。调用方不得提供 sequence、previous_event_hash、event_hash。规范化 JSON 为 UTF-8、ensure_ascii=False、键排序、紧凑分隔符、拒绝 NaN/Infinity。
- store.py：SQLite WAL、synchronous=FULL、外键、索引、busy timeout；BEGIN IMMEDIATE 串行化追加/结束。事件表 payload 是唯一哈希依据，检索列及 sample 索引读取时核对。筛选前检查全链，防止被改索引隐藏记录。
- store API：start_run、end_run、append_event、get_event、query_events、verify_audit_chain、export_full_audit、export_audit_excerpt、create_checkpoint、read_checkpoint、verify_checkpoint、get_audit_summary；另有 SQLite 在线 backup 方法及独立 verify_full_export 函数。
- 全局 sequence 从1连续；parent_event_id 仅引用同一 run 已存在的事件；一个 run 最多一条最终结束事件；结束后拒绝追加。run_completed 的 status 分别表达 success/failed/blocked。
- adapter.py：显式包装现有接口，只记录元信息、文件身份、派生处理状态及追溯编号；不写入原始 Excel、不修改上游对象、不调用 mark_resolved。不把完整报告/DataFrame/单元格原文写入 details。
- QualityReport.run_id、DiagnosticReport.run_id 保持原值，与 audit_run_id 并列关联。

## 3. checkpoint、故障语义与备份

写事务覆盖完整链验证→同快照链尾/计数→同目录临时文件→复读验证→原子替换→SQLite 提交。全部成功才返回成功。提交失败时在释放写锁前恢复旧文件（原先不存在则恢复为不存在）；恢复失败通过 AuditCheckpointError.state_uncertain、original_error、recovery_error 保留双异常。事件链从不参与补偿修改。

checkpoint_receipts 是独立元数据提交凭据，不属于审计事件。纯只读事件链事务在崩溃前后 tip hash 可能一致，需同事务凭据检测“替换完成、事务未提交”。模拟子进程 os._exit(73) 后重开库返回 uncommitted_checkpoint。跨文件系统/SQLite 无绝对原子性。调用方重启须显式提供外部 checkpoint 路径并执行 verify_checkpoint；不隐式猜测路径。

旧 checkpoint 不自动更新；追加后返回 stale。只接受已完整提交且全链验证通过的 snapshot。哈希链/外部 checkpoint 无法抵抗同时具备改写数据库与外部备份权限的操作者，不提供签名或可信时间戳。

在线备份使用 SQLite backup API；不只复制运行中主数据库。恢复到新位置后应运行 SQLite integrity_check、verify_audit_chain 和 verify_checkpoint 再切换。运行数据库/WAL/SHM/checkpoint 不随源码包交付。

## 4. 实际批次与顺序测试结果

| 测试 | passed | failed | skipped |
|---|---:|---:|---:|
| 批次A模型重跑 | 30 | 0 | 0 |
| 批次A存储/哈希重跑 | 14 | 0 | 0 |
| 批次A checkpoint重跑 | 15 | 0 | 0 |
| 批次B适配器/集成 | 11 | 0 | 0 |
| 批次B历史专项 | 236 | 0 | 0 |
| final_01_model | 30 | 0 | 0 |
| final_02_store | 16 | 0 | 0 |
| final_03_checkpoint | 19 | 0 | 0 |
| final_04_exceptions | 5 | 0 | 0 |
| final_05_integration | 11 | 0 | 0 |
| final_06_baseline | 7 | 0 | 0 |
| final_07_stage3ab | 116 | 0 | 0 |
| final_08_history | 654 | 0 | 2 |
| final_09_full_default | 734 | 0 | 2 |
| final_10_full_offline | 736 | 0 | 0 |

新增最终测试合计80项：模型30、存储/哈希及checkpoint35、适配器/集成11、基线4。列表中的专项、集成和全量有交叉，不能把各行相加作为独立测试总量。默认全量736项收集，其中734通过、2项按既有规则因缺少xlrd跳过；离线环境全部736项通过。

### 首轮失败与实际修复（未隐藏）

- A model first collection：0 passed / 0 failed / 0 skipped / 1 collection errors。Unbalanced braces in newly added deep-JSON test fixture; fixture rewritten as constructed nested mapping; model rerun 30 passed.
- A store first run：13 passed / 1 failed / 0 skipped / 0 collection errors。New test expected two project/batch events but start/import/end are three; replaced with exact three-event assertion; rerun 14 passed.
- A checkpoint first run：14 passed / 1 failed / 0 skipped / 0 collection errors。Opening existing DB attempted unnecessary INSERT OR IGNORE while checkpoint held writer lock. Fixed new store to read metadata before writing; rerun 15 passed.
- B integration first subset：5 passed / 1 failed / 0 skipped / 0 collection errors。New test used cbe_percent instead of existing cbe_pct; corrected field name; integration rerun 11 passed.

额外执行工具问题：历史测试选择辅助脚本第一次路径拼接错误，未执行pytest，已修正项目外脚本；历史/默认全量pytest返回0后，终端GBK打印发生编码异常，原始结果日志/XML已保存，离线测试输出改为UTF-8。未把这些工具错误计为pytest失败，也未把未执行结果计为通过。

## 5. checkpoint 故障注入实际结果

| 场景 | 实际结果 |
|---|---|
| 正常创建、读取及matched验证 | 实际执行通过 |
| 追加后旧checkpoint过期且不更新 | 实际执行通过 |
| checkpoint文件损坏 | 实际执行通过 |
| checkpoint内容摘要被修改 | 实际执行通过 |
| 修改后重算摘要但提交凭据不匹配 | 实际执行通过 |
| 数据库链尾截断与checkpoint对比 | 实际执行通过 |
| 临时文件写入失败：已有/不存在目标 | 实际执行通过 |
| 临时文件复读验证失败：已有/不存在目标 | 实际执行通过 |
| 原子替换失败：已有/不存在目标 | 实际执行通过 |
| 替换成功后SQLite提交失败、旧文件恢复 | 实际执行通过 |
| 原先无checkpoint，提交失败恢复为不存在 | 实际执行通过 |
| 旧文件恢复再次失败、双异常与状态不确定 | 实际执行通过 |
| 替换后提交前子进程实际退出、重启检测未提交凭据 | 实际执行通过 |
| checkpoint验证期间并发追加等待 | 实际执行通过 |
| checkpoint生成期间追加busy timeout明确失败 | 实际执行通过 |
| 事务开始失败、旧checkpoint及事件不变 | 实际执行通过 |

故障注入分支及测试名、耗时在独立验证JSON中逐项登记；checkpoint专项19 passed / 0 failed / 0 skipped。全部失败场景均核对逻辑事件清单与tip hash未改变。另有多进程18次追加、并发结束只有一次成功、未提交事件事务进程退出后恢复等测试。

## 6. 真实Excel端到端与门禁隔离

实际夹具：tests/fixtures/sample_hydrochem.xlsx，四个真实工作表为地下水、修正后地下水、地表水、修正后地表水。三条参数化流程都执行读取→真实SHA/引擎/sheet记录→真实批次登记→布局/映射→追溯→清洗→BDL状态→公式配对→正式CBE→QC→诊断→结束→完整JSONL/partial→独立链验证→checkpoint创建/读取/验证。

- 原始地下水D01：正式CBE通过，cbe_pct约-1.1786%，审计结果与直接正式入口结果一致。
- 原始地下水D001：真实未知检出限BDL问题阻断；不补造数值，不自动确认。
- 修正后地下水D01：真实待确认公式/配对问题阻断；不制造成功。
- 原始Excel、WorkbookRecord、TraceTable、CleaningResult、DetectionReport、PairingReport、QualityReport、DiagnosticReport均做前后对比；报告run_id保持原值。

原始Excel处理前 SHA256：`F5241B28D338D7F765694097D761903CC5ACB24662F213116DF0F382A5D8E30E`；处理后：`F5241B28D338D7F765694097D761903CC5ACB24662F213116DF0F382A5D8E30E`。

## 7. 历史冻结核对（全部匹配）

| 基线 | 基线前后SHA256 | 当前登记文件数（含交叉项） |
|---|---|---:|
| BASELINE_STAGE1.json | `93D9981B2136CC95FF8CB5A47697906494845AA9A823A8EA437E80636810CDE6` | 3 |
| BASELINE_STAGE2A.json | `B12AE47FA73F446ABCFDFDB6DBB57AF1E8302FA93C294480455C418B4B73F9E9` | 6 |
| BASELINE_STAGE2B1.json | `71B0A33F0F94C178C2A87C4E31D3EE4BD079DACD84E9ACA4D88DCC05607F9856` | 21 |
| BASELINE_STAGE2B2.json | `13CBC8072D085EBE348810C98739A3B164F51BB489550391A7F7F30BB0F0B1DA` | 9 |
| BASELINE_STAGE3A.json | `74B1F690B227D96EF1FA9BEBCDB1B67A915E7B7669890F9E4ACD98CA005D007B` | 6 |
| BASELINE_STAGE3B.json | `5B1EFEE155A0A1721D1B76811CEEDC784C93913086487DB52E80DC9634635311` | 3 |

禁止修改的具体文件（去除交叉重复）：

- `column_mapper.py`
- `core/cbe.py`
- `core/cleaning.py`
- `core/consistency.py`
- `core/constants.py`
- `core/diagnostics.py`
- `core/duplicate_utils.py`
- `core/quality_control.py`
- `core/quality_control_rules.py`
- `core/units.py`
- `detection_report.py`
- `formula_pairing.py`
- `io_excel.py`
- `layout_detect.py`
- `scripts/make_sample_xlsx.py`
- `tests/_trace_fixtures.py`
- `tests/fixtures/sample_hydrochem.xlsx`
- `tests/test_baseline_stage2a_frozen.py`
- `tests/test_baseline_stage2b1.py`
- `tests/test_baseline_stage2b2.py`
- `tests/test_baseline_stage3a.py`
- `tests/test_baseline_stage3b.py`
- `tests/test_cleaning.py`
- `tests/test_consistency.py`
- `tests/test_detection_report_contracts.py`
- `tests/test_diagnostics.py`
- `tests/test_duplicate_event_resolution.py`
- `tests/test_duplicate_trace.py`
- `tests/test_formula_pairing.py`
- `tests/test_gate_context.py`
- `tests/test_quality_control.py`
- `tests/test_quality_control_b_rules.py`
- `tests/test_stage2b2_integration.py`
- `tests/test_stage3a_gate_isolation.py`
- `tests/test_trace_coverage.py`
- `tests/test_unregistered_files.py`
- `trace.py`

以上文件逐项expected/before/after完整SHA256，以及6份基线身份，均在STAGE3C_VERIFICATION_2026-11-25.json中。Stage3A正式状态仍读取formal_acceptance_record；Stage3B读取formal_acceptance_addendum；没有新增effective_acceptance_status。历史Stage2B2原始50ED…与现行13CB…身份及修订记录不变。

## 8. 环境与性能

Windows 11；Python 3.14.6；pytest 9.0.3；pandas 3.0.3；numpy 2.4.6；openpyxl 3.1.5；SQLite 3.53.2。默认无xlrd/xlwt；离线环境在项目外使用xlrd2.0.2/xlwt1.3.0。离线ZIP及两个wheel均通过用户提供SHA256核对，未改requirements或将依赖塞入项目。

| 实测项目 | 秒 |
|---|---:|
| initial_1000_events_seconds | 12.2015 |
| verify_1000_seconds | 0.3185 |
| query_10000_with_full_integrity_check_seconds | 3.0199 |
| verify_10000_seconds | 2.9553 |
| export_10000_seconds | 6.8590 |

10000条事件中sample筛选返回100条；查询包含完整性检查，耗时包含全链核验。1000条统计包含run_started及999次追加。性能为本机实测观测值，不构成跨平台SLA。

## 9. 交付包与限制

独立源码ZIP：hydrochem_datalab_Stage3C_实现复核版_2026-11-25.zip。ZIP最终大小、完整SHA256、条目数与逐文件哈希见ZIP外的STAGE3C_DELIVERY_2026-11-25.json，避免在ZIP内嵌入ZIP自身哈希的循环依赖；该清单与本实现报告共同构成交付报告。

包内只含源码、测试、基线、设计/验收历史、配置和验证证据；排除全部旧ZIP、运行数据库/WAL/SHM/checkpoint、缓存、临时文件和依赖目录。历史归档在源目录原样保留。

未解决实现失败：无。已知限制：显式适配器只组合横向版面；不自动拦截所有未来调用；operator/路径/外部备份权限由调用方配置；checkpoint需要启动恢复流程显式验证；哈希链/checkpoint不是绝对防篡改；WAL不面向多主机共享网络盘；审计写失败不能撤回已经生成的只读内存结果，调用方必须处理专用异常。

未遇到必须修改冻结模块的情况。Stage3C待用户独立验收；不启动Stage4/5、不接入DeepSeek。

## 10. 增量修订（2026-11-25）

依据《Stage 3C 增量修复与最终验收准备指令》，本轮完成适配器运行上下文传播、对象/样品关联及可查询索引、SQLite schema version 2 旧库迁移、真实重复样品/配对/清洗确认观察、BDL 汇总和按 UTF-8 JSON 字节动态分批的原子事件组写入、checkpoint 导出哈希核验及完整链父子关系检查。未修改 Stage 1–3B 代码、测试、基线或验收记录；未调用 `mark_resolved()`，正式 CBE 门禁保持隔离。设计批准日仍为 2026-11-25，原始批准设计 SHA256 仍为 `0DCE9FD18A5F357DEC2092BF8647506C198176CFF10E5525147C16AD19B5A5D3`。

本轮真实测试结果：Stage 3C 四个测试模块 84 passed / 0 failed / 0 skipped；加 Stage 3C 基线与未登记文件守卫 91 passed / 0 failed / 0 skipped；默认全项目 742 passed / 0 failed / 2 skipped（仅既有 `.xls` 测试因默认环境未安装 xlrd 而跳过）；离线环境 xlrd 2.0.2 / xlwt 1.3.0 全项目 744 passed / 0 failed / 0 skipped，两项 `.xls` 测试实际执行。全部 Stage 1–3B 冻结守卫通过。完整测试日志和逐文件前后哈希见 `STAGE3C_INCREMENTAL_VERIFICATION_2026-11-25.json`。

真实工作簿 `tests/fixtures/sample_hydrochem.xlsx` 仍为处理前后相同 SHA256：`F5241B28D338D7F765694097D761903CC5ACB24662F213116DF0F382A5D8E30E`。本轮 10,000 条事件性能基准：追加至 1,000 条 12.3218 秒，验证 1,000 条 0.3092 秒；带完整性校验的样品查询 2.9689 秒（返回 100 条）；验证 10,000 条 3.1421 秒；导出 10,000 条 6.9725 秒。具体环境和原始数据见独立验证记录。

Stage 3C 仍为 `implementation_complete_pending_review`，Stage 3 整体仍为 `in_progress`。候选交付包已在本轮全量测试后重建；本地数据库、WAL/SHM、checkpoint 运行数据、缓存和依赖目录不纳入 ZIP。Stage 4/5 未启动。
