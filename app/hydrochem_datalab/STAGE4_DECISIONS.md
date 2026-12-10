# Stage 4 决策摘要

日期：2026-11-25。仅供设计审查；交付本文后暂停，等待“批准展开”。本文所有新增能力均为方案，尚未实现。

## 1. 核实结果

已读取项目上下文、七份基线、阶段说明及验收记录；对 17 个候选业务模块执行运行时签名检查，并核对返回注解、源码返回路径和异常。以下为本轮实际重跑，非引用历史数字：

| 检查 | passed | failed | skipped |
|---|---:|---:|---:|
| 默认环境全量 pytest | 762 | 0 | 2 |
| 项目外离线 xlrd/xlwt 环境全量 pytest | 764 | 0 | 0 |
| Stage 1–3C 全部冻结及文件登记守卫 | 38 | 0 | 0 |

默认环境未安装 xlrd/xlwt，两项 `.xls` 测试按既有规则跳过；离线加载 xlrd 2.0.2、xlwt 1.3.0 后均实际执行通过，未安装或复制依赖到项目。环境：Python 3.14.6、pytest 9.0.3、pandas 3.0.3、numpy 2.4.6、openpyxl 3.1.5、SQLite 3.53.2、Streamlit 1.58.0。

Stage 3C **已正式验收冻结**：`BASELINE_STAGE3C.json` v1.0.3 的 `formal_acceptance_record.status=accepted_and_frozen`，日期 2026-11-25；对应验收文档摘要匹配。原 `acceptance_status=implementation_complete_pending_review` 是保留的历史状态。Stage 3A 读取 `formal_acceptance_record`，3B 读取 `formal_acceptance_addendum`，均已冻结。部分旧交接文档仍写“3C 未开始”，属历史说明，不能据此否定正式登记。

3C 登记 10 个文件，哈希全部匹配：`audit_trail/` 下 `__init__.py、model.py、store.py、adapter.py`；`tests/` 下 `test_audit_incremental.py、test_audit_integration.py、test_audit_model.py、test_audit_store.py、test_baseline_stage3c.py、test_audit_sample_isolation.py`。全阶段当前基线文件哈希引用合并后 53 项匹配。检查前快照中的 90 个既有文件均未变化，包含样例 Excel。

## 2. 建议采用的架构与技术路线

| 选择 | 理由与约束 |
|---|---|
| 保留根目录与 `core/`，新增 `application/` | UI 只调用新 service；由其校验参数、传递真实上下文、管理确认和审计。冻结文件不移动，哈希不变；未来新文件用独立 Stage 4 基线登记，现有守卫可读取新基线。 |
| 磁盘版本为权威，界面只保存 ID/版本/选中项 | 项目目录保存元数据 JSON、原文件只读副本与 SHA256、版本化快照、审计库。重开时校验文件、快照和审计；运行数据库及 checkpoint 不进入源码 ZIP。 |
| 显式命令、输入指纹、项目写锁 | 指纹含文件 SHA、sheet、映射、参数、规则版本和确认修订；相同命令重试复用已提交结果，防重复处理/审计。上游改变令下游失效；失败与恢复中的命令不得直接当作已完成。 |
| 正式门禁保持原样 | 仅通过 `compute_cbe_verified`，必须提供真实 `trace_table`、`detection_report`；QC/诊断并列展示，不解除阻断。原始、派生/BDL、人工值分开保存并标记。 |

Streamlit 本地方案可行，无须更换。重跑只负责渲染，业务写操作须显式提交；不在全局缓存共享可变报告。已安装版本的 `st.dataframe` 支持 `single-cell` 选择；建议分页预览＋右侧追溯面板，用稳定行/字段标识绑定快照，避免排序或换页后指错单元格。真正抽屉交互仍需原型验证。

Windows 建议独立虚拟环境、经验证的版本锁定和离线 wheel 安装方案，`run.bat` 使用带引号的绝对路径调用该环境，失败显示原因并退出；不依赖当前 Anaconda 环境能导入就认定交付安装可靠。现有 `streamlit>=1.30` 不保证具备本机单元格选择能力，新部署约束须单独登记。

## 3. 已确认的接口缺口与处理方向

| 现有事实 | 非冻结适配方向 |
|---|---|
| 没有项目恢复、工作流失效和幂等服务；`WorkbookRecord.to_dict()` 不含完整网格，多种对象无反序列化入口 | 新增带版本的快照格式，结合原文件重建及摘要校验；不能直接把现有 `to_dict()` 当完整存档，不用 pickle。 |
| `AuditAdapter.layout_and_mapping(sheet)` 只接受横向版面；列映射修改没有现成审计化流程 | 首批建议横向＋显式人工布局/映射；其他布局标“需人工确认/暂不支持”，不假称已有全布局接入。 |
| `AuditStore.query_events(**filters)` 不支持 `object_id`；部分开始/失败及运行事件不含完整对象上下文 | 外层显式适配 `AuditAdapter.record()` 等公开入口；按对象筛选先查询已验证事件再过滤，分页须避免先截断漏结果。不得伪造样品参与关系。 |
| 配对确认先修改内存，再写完成事件；审计失败不会撤销该修改 | service 在隔离候选快照上操作，审计成功后才发布新版本；需命令日志及重启恢复，不能宣称现有 Adapter 已提供回滚。 |
| `AuditAdapter.clean()` 拒绝传入 DetectionReport；配对确认不自动同步该报告，`mark_resolved()` 可能返回 False | service 用现有公开接口登记真实问题，并仅在用户明确操作后精确同步确认；检查返回结果。未知限值 BDL 不推测数值、不绕门禁。通用人工数值修订/撤销入口尚缺，需独立版本覆盖层。 |
| `export_result(exporter, path)` 仅包装调用方导出器 | Stage 4 只设计最小结果保存/导出；完整导出归 Stage 5。CBE 追溯可用现有 `explain()` / `explain_with_trace()`。 |

## 4. 请决定的事项

1. 是否采用“冻结目录保持原样＋新 application/service 层”，首批限项目持久化、导入及横向/人工映射；不申请修改冻结文件。
2. 是否采用确认/修正审计失败即不发布候选版本的保守方案：开始审计失败不执行，完成审计失败明确报错；恢复未完成时阻止后续写入。SQLite 与项目文件无共同事务，需恢复协议，不承诺绝对跨文件原子性。只读查看可以提示后继续展示既有数据，但审计完整性失败不得显示为已验证。
3. 是否允许项目/运行级事件以 `batch_id=null、sample_ids=[]` 表达尚无批次/样品，对象指向真实项目或命令；业务事件要求明确当前批次/对象及实际样品。既有生命周期入口不能直接填写全部关联字段，不能把该能力说成已具备。
4. 是否接受 Streamlit 原生单元格选择＋右侧详情面板作为首版交互；大表规模与性能门槛待结合皇甫川真实 Excel 确定。

本轮未启动浏览器界面、未验证干净虚拟环境安装或 `run.bat`、未做大表交互压测，也未收到皇甫川真实 Excel；所有异常分支未逐项故障注入。上述均不宣称已通过。目前未发现必须修改冻结文件的理由；后续若发现，先提交复现与替代方案等待批准。

## 5. 本轮证据与停止边界

实际日志：[默认全量](C:/Users/86186/Documents/Codex/2026-11-24/c-users-86186-documents-codex-2026-2/outputs/stage4_review_2026-11-25/full_default.txt)、[离线全量](C:/Users/86186/Documents/Codex/2026-11-24/c-users-86186-documents-codex-2026-2/outputs/stage4_review_2026-11-25/full_offline.txt)、[全部守卫](C:/Users/86186/Documents/Codex/2026-11-24/c-users-86186-documents-codex-2026-2/outputs/stage4_review_2026-11-25/all_frozen_guards.txt)；同目录保留 JUnit XML、接口检查原始输出和检查前 SHA256 快照。

仅新增本文，未修改既有项目文件、代码、测试、基线或验收记录；未开始 Stage 4 实现、Stage 5 或任何 AI 接入。批准展开后再交完整接口清单、设计、工作流、测试及分批实施方案。
