# Stage4批次3实现契约

版本stage4-batch3-calculation-0.1.0。设计依据为已审T007和2026-11-27两份补充。本文件说明本批最终结构；测试结果另见项目外实际执行报告，不将未验证内容列为通过。

## 数据与正式门禁

CalculationService继承准备层公共方法，显式构造CalculationRepository并使用新软件版本创建项目；旧confirm_mapping入口明确拒绝。UI只调服务，不直接依赖冻结内核、审计或Excel模块。每个写命令用锁、command_id和expected_revision；相同有效语义复用，读/预览无自动审计。

正式输入要求当前结构确认和各指标、单位、来源轴的真实有效review；provisional/temporary_inference不产生正式权限。两条用户项目provisional不自动升级；DSH实表项目不复制为用户数据。来源语言不能决定指标/单位/实测性质，符号列同样可能为公式。证据的文件摘要在使用时复核。

从真实TraceTable、CleaningResult、selected_source_index按样品与离子精确选源，禁止静默取首条、平均或求和。原单位矩阵与独立meq/L转换矩阵保持相同唯一索引及离子列，TDS/EC/pH不混入离子当量。缺失不补零，BDL替代、公式缓存、原文及来源分别保留。只有core.consistency.compute_cbe_verified接受完整真实trace_table与detection_report后生成正式结果。

BDL承接既有应用政策：ND禁止方法0，无DL的1/2保持None；有正式匹配单位的DL才1/2。数值<0.05按显式方法0/1/2为0/0.025/0.05；文字<检出限在三种方法下都无替代值。未解释dash保持独立待核实，无BDL替代；空白保持missing。检测状态与替代数值分别存储；无表注的数值BDL不得凭替代值判断检出。每批单一方法的限制不变，不新增检出率统计或重解释历史。

## 配对、确认和报告

复用冻结pair_workbook_sheets，不执行Excel公式。只支持同一原件工作簿的现有工作表，逐一关联已准备的批次；先核对自动识别的布局/离子列/样品列/实际行范围与应用映射一致。对范围不一致或未表示的工作表明确拒绝，不合成工作簿、不改表头骗过识别；原始分支不需要虚构配对报告。

每个需确认PairingIssue到一个Detection项为1:1关系。键含project、batch、完整源SHA、固定generation、输入指纹、原issue_id与完整问题载荷摘要；Detection event_id为pair:摘要，跨sheet坐标带来源限定。代次不因逐项确认改变。只有精确唯一、内容一致的非空event才允许mark_resolved；禁止其匿名回退。缺失、多重或错源关联阻断，不批量清问题。

确认先建立候选深副本，PairingReport及投影Detection同步，核对后作为新对象审计并发布。双方sheet必须各有真实有效作用范围证据。来源汇总和配对问题分开；FORMULA_DERIVED和FORMULA_SOURCE_PENDING仅可在全部trace和依据覆盖后分别单目标确认，SOURCE_UNVERIFIED回到来源轴/重清洗，不通用放行。XLS公式不可见时保持来源阻断；本批不新增COM或公式引擎。

## 持久化、审计和恢复

新对象保存于batch.analysis，旧preparation对象类型不扩展；新codec逐字段恢复PairingReport与VerifiedCBEResult、矩阵dtype/attrs及特殊数值，不用pickle、动态类或重新执行计算恢复结果。

仍为意图→候选→必要审计/终结→原子指针替换。正式CBE意图事先声明成功终结及允许的cbe_computation_blocked终结；候选执行一次后选实际合法终结。blocked对象无成功value，必须有原因，重开严格匹配该对象、意图及审计。审计层已有blocked白名单不改；新仓储独立实现等强身份、父链、manifest、原件、必要事件及对象校验，不能忽略旧父inspect的success限制。

审计失败不发布，保存/指针失败明确报错并锁写，保留全部意图和候选，不自动补偿或清理。文件占用沿既有4次短间隔重试，耗尽不先删除旧指针。不宣称跨JSON与SQLite绝对原子性。

## 失效及不可拦截路径

新仓储包住所有继承的真实publish入口，在候选形成后比较准备/配对/来源确认依赖，保存前将受影响分析结果标失效并保留历史；新分支/阈值提交使旧参数结果失效。跨批次配对登记双方依赖。读取和正式执行再次核对依赖；读取发现失效只投影不写盘。

直接旧PreparationService/Batch2Repository在新树写入无法被本批即时阻止；新服务读取时发现依赖改变会拒绝旧结果，不能承诺外部写瞬间已持久化失效。冻结业务对象的直接调用不保证自动审计；正式服务不接受外来报告替代落盘对象。磁盘/SQLite篡改无法事前拦截，完整性检查拒绝后续写入。全面禁止旧入口须另审接口改动，本批不暗改。

## 身份、环境和旧项目

沿用software_identity的现有算法：application模块、batch1锁、除BASELINE_STAGE4外的BASELINE_*.json自身及其登记文件的真实SHA，规范JSON再SHA。新模块/基线及其元数据改变身份；无自引用。发布内容确定后才创建项目；旧项目用匹配的原版本树，禁止改project.json绕过校验。本批新快照138项按实际路径逐一核对；早期149项原路径证据和4条损坏路径证据保持原结论，不回溯声称4条已闭合。

交付目标Python 3.14.x，本机实际3.14.6，仅验证此版本；pandas3.x较新，换电脑/重装需同一精确锁。独立干净venv从本地53个wheel按==锁离线安装，不复制DSH的sitecustomize补丁。实际命令、包闭包、日志与验收限制保存在源码外证据目录。
