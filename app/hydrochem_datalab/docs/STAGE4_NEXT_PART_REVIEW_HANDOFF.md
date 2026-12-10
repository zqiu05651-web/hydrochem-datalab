task_id: T003_R2
owner: DSH
status: pending
depends_on: T003（Codex设计修订）
write_scope: 仅新建02_回复/T003_R2_独立复核.md；不得修改被审文档、源码或基线
base: stage4-batch1-import-0.2.1；BASELINE_STAGE4.json SHA256 DEC00B4C77D080B3C9B3EE974B24854A7AB31F7EAD14881FADCCC1E4D320D4CE

# Stage 4 下一部分设计 R2：当前交接说明

R2修订日期：2026-11-27（原任务日期2026-11-26）。状态：design_revised_pending_user_approval。只交用户转交，不自动派发或轮询；没有编码授权。用户唯一批准，Codex设计/开发，DSH唯一独立验证者，Claude不参与。

## R2本次复核范围

只审T003的M4–M6及必要的关联措辞：§4.4表注证据与Review引用，§7/7.0/7.1的missing、dash_unresolved和正式表注ND分流，§7.3八类检测状态及检出率契约，以及§11/12的测试/Windows动作设计。M1–M3、S1–S5保留；下方R1交接为历史，关于“所有破折号归缺失”的旧表述已被R2替代，不能继续作当前规则。

先核对R2 CHANGE_MANIFEST.json的字节/SHA，再读 [逐条修订与定位](STAGE4_NEXT_PART_REVISION_2026-11-26.md) 和增量差异，按需回查 [当前设计](STAGE4_NEXT_PART_DESIGN.md)。证据目录：`C:/Users/86186/Documents/Codex/2026-11-24/c-users-86186-documents-codex-2026-2/outputs/stage4_next_part_design_R2_T003_2026-11-26/`。不重传ZIP、不重读全部历史，不要求全量测试。

请重点检查：

1. 未定义dash（含/、／、－）为dash_unresolved，空值且非BDL；正式表注=缺失或ND才正确转分支，provisional/冲突证据不生效。正式ND+0也由服务前置拒绝；不得为消除旧BDL提示误删ND或其他真实问题。
2. 来源文件、完整SHA、适用sheet/列、原文片段、记录人和定位是否在证据对象/Review引用/持久化/指纹/审计中一致；证据存在不自动构成用户确认，不改变历史记录。
3. 八类检测语义与token、数值政策、Review是否分离；dash_unresolved不是第9类；检出但定量不足不能自动当ND。检出率按有效检测状态计数，ND替代不改变计数、缺失另报；该口径不表示已实现统计服务或Stage5功能。
4. M1–M3和S1–S5是否出现回退；D01–D03仍由用户决定。冻结接口与现有发布协议不改。

R2未执行pytest、AppTest、服务/浏览器、安装、纯函数探查或业务数据库操作；只做文档/只读哈希核验。调研标准原文未由本轮独立核实，引用不写“已核实标准要求”。请在独立报告注明自己实际读/执行的项目及未验证项，不把设计文字当实现通过，不改被审对象。

复核完仅交独立报告并停止，由用户将意见交回Codex并最终批准；不得批准编码、验收或冻结。没有新任务时不重复读取旧文档。

---

## R1交接原文（历史保留；M4–M6以以上R2和当前设计为准）

task_id: S4_NEXT_DESIGN_R1_20261126
owner: DSH
status: pending
depends_on: S4_NEXT_DESIGN_20261126（DSH首轮已完成）
write_scope: 仅独立复核报告；若用户派发，另存02_回复/S4_NEXT_PART_R1_修订复核_2026-11-26.md，不覆盖首轮报告
base: stage4-batch1-import-0.2.1；BASELINE_STAGE4.json SHA256 DEC00B4C77D080B3C9B3EE974B24854A7AB31F7EAD14881FADCCC1E4D320D4CE

# Stage 4 下一部分设计R1：修订闭环与审批交接说明

日期：2026-11-26。本文是给用户转交的独立复核材料，**未自动派发任务，不启动轮询或编码**。状态：design_revised_pending_user_approval。本次按用户授权回应DSH首轮复核，三条必修及其余P2/P3均在设计中处理，未声称已实现/验证；本轮Codex只修订设计；DSH只独立复核/验证；用户唯一批准。Claude不参与。

## 1. 这次要审什么

修订两份原非冻结文档：`docs/STAGE4_NEXT_PART_DESIGN.md`与本交接说明，按现有实施计划命名为“批次2：追溯、清洗、BDL、单位与重复确认”。不是批准批次2实施，更不是整个Stage4完成。

请首先核对R1变更清单中的路径、字节与SHA；优先只读本说明、设计§2.4和R1差异文件，再按引用回查必要的未改源码/文档。不要重新解压/复制整项目，不要求重复读取之前全部报告，不执行历史验收脚本中的清理动作。

输入：

- 项目根：`C:/Users/86186/Documents/Codex/2026-11-23/hydrochem-datalab-python-python-hydrochem-datalab/work/audit_project/hydrochem_datalab`。
- 两份修订文档：该项目 `docs/` 下；相对链接 [完整设计](STAGE4_NEXT_PART_DESIGN.md)。
- R1项目外证据：`C:/Users/86186/Documents/Codex/2026-11-24/c-users-86186-documents-codex-2026-2/outputs/stage4_next_part_design_revision_2026-11-26/`，包括CHANGE_MANIFEST.json、DESIGN_REVISION.diff、verification_after.json、policy_boundary_probe.json；以R1新SHA为准，原轮证据不覆盖。
- 首轮DSH报告：协作区`02_回复/S4_NEXT_PART_设计复核_2026-11-26.md`，保留原样。
- 原设计轮项目外证据：`C:/Users/86186/Documents/Codex/2026-11-24/c-users-86186-documents-codex-2026-2/outputs/stage4_next_part_design_2026-11-26/`：`CHANGE_MANIFEST.json`、`interface_and_hash_evidence.json`、`READ_INVENTORY.json`、`verification_after.json`。
- 必要历史证据：相邻 `stage4_batch1_acceptance_handoff_2026-11-26/` 的A/B报告、遗留问题与B_results.json；已有原证据不覆盖。

## 2. R1修订闭环：给用户审批及DSH的反馈

三条必修已落实在设计：

| 问题 | 修改位置与可复核判据 |
|---|---|
| P1-1 服务拒绝ND+0 | 设计§4.3、§7.1第0步；UI之外的PreparationService和共享政策入口也前置拒绝。§11 U04/U05/U07要求直接调服务抛ValidationError，基础扫描/候选调用0次、审计/意图增量0。 |
| P1-2 旧项目可读性 | §10、F06、§12及D01：新身份下state=None，无业务内容；文件保留，必须原完整0.2.1环境查看。没有为此改读取代码。 |
| P2-4 D02等价结果 | D02明确两种基线方案都因新增application模块使旧项目身份不匹配，均不可读/锁写；这不是用户可选的兼容性开关。 |

其余建议同批写入设计：P2-1/P3-3的冻结白名单及未知变体测试，P2-2按trace_id+UNPARSEABLE_BDL精确重组及U08，P2-3整批单一方法的实际限制，P2-5内部扫描类型隔离/最终逐trace凭据校验及U09，P3-1斜线语义保留，P3-2目录锚点。均为未来实现契约，实际测试文件未改。

给DSH的一点校正：源码直接哈希的是**指定的**requirements-stage4-batch1.lock.txt；另一个名称的新锁不会仅因是锁文件就自动纳入identity，需被新基线等引用。你对“两个方案最终都锁旧项目”的核心结论成立；新application模块足以触发。未以变量命名代替护栏，也未按消息字符串粗删BDL问题。混合ND批次方法0整次拒绝，不新增自动拆批功能。

如果用户要求复核，请只核对上述闭环与差异，不重复首轮全部阅读/78种探查。仍需用户决定D01旧项目处理、D02登记组织、D03未来写范围。修订完成不等于实施获批。

### 沿用的九项审查边界


1. **范围沿用原批次2。** 公式/配对/CBE属批次3；QC/诊断属后批；人工数值修正与撤销最后一批。请找是否有范围渗漏。
2. **临时推断必须结构化隔离。** Review状态与依据类型、数值来源分别建模。旧0.2.1 completed不是新正式确认，不能靠reason文本升级。请检验草稿审计不冒充manual_confirmation_recorded、外部确认必须真实发生、历史不回填。
3. **用户新增政策具有最高优先级。** 空白/破折号作为缺失、所有方法永不生成数值；ND无具体DL不得方法0，有DL只1/2。两类独立分支。不得把冻结ND/dash方法0返回0当作应用必须照搬的政策。本设计规划非冻结policy适配，冻结代码和测试原样保持。
4. **特别审政策适配的可行性。** 内部基础扫描显式method1（其数值BDL可临时为0.025，不可直接发布）→新候选记录/真实issues精确重组→同一方法的最终CleaningResult。请检查会否漏单位/重复/公式问题、误用原字段、误将外部DL伪称原格解析值、把缺失写入BDL明细。当前无逐trace检出限参数，不能声称冻结接口已有。
5. **人工映射必须传递到底。** AuditAdapter.build_traces不能表达全部人工排除范围；用record+冻结build_traces原语。重复选择后CleaningResult.query仍可能多匹配，必须按selected_trace_id定位；不静默第一条。
6. **发布协议不扩张。** 只意图→候选→必要审计/终结→原子指针；最小候选审计钩子仍需未来批准。审计失败不发布、有限重试失败锁写、重开不自动补救，不声称跨文件绝对原子性。
7. **旧项目兼容和登记不能假装已解决。** software_identity覆盖新application文件、指定现有锁及新增基线，旧项目不仅锁写，还因state=None不显示内容；原完整0.2.1环境才可查看；批次1测试固定清单。D01/D02给出选项和建议但尚待用户决定，不能删检查或悄改旧守卫。
8. **邮箱方案只是设计。** 已安装1.58.0有server.showEmailPrompt开关；建议新入口显式false、原BAT/用户配置不变；无新启动证据，不称改进已通过。
9. **验证矩阵是否能真正验收。** 缺失/ND/数值BDL/混合表、确认往返、样品隔离、必要审计故障、真进程中断、F5、完整离线安装、真实XLS和Windows动作均要具体预期，不能将mock/AppTest写成浏览器或崩溃验收。

## 3. 当前核验事实与严格限制

- 原设计轮Codex运行了接口inspect、12种BDL纯函数探查及只读SHA核对；没有pytest、AppTest、浏览器/服务启动、依赖安装、离线重装或业务数据库操作。
- 原设计轮8份当前基线中84条当前文件引用、70个不同路径全部匹配；这是只读核对，不是“冻结守卫测试84 passed”。
- 0.2.1原ZIP保持SHA256 `0682CE337EE0540D55EA0CE5900A0AA57C342B83AE5B9E3DB961FF04E60100F3`；不覆盖或重新打包。
- 历史839 pytest、DSH 23项AppTest与A轮启动仅作历史来源，不当本轮运行结果。DSH验收环境曾有sitecustomize补丁，不宣称未经修改的干净环境。
- 交付目标仍Python3.14.x，实际接口核对为3.14.6；不能要求改到3.12以迁就验证方环境，也不声明3.12/3.13兼容。
- 不改任何生产代码、测试、旧设计、基线、验收记录、原Excel、历史SQLite或候选包。不得清理edgeprofile或其他历史证据。

R1本次只重新阅读报告/相关源码、BDL纯函数边界探查及前后哈希核对；精确探查数量见policy_boundary_probe.json，不混算首轮或DSH数据。未运行pytest、守卫pytest、AppTest、服务、浏览器、安装或业务数据库；没有测试passed/failed/skipped数字。

设计复核优先静态检查。若执行只读探查，请记录解释器绝对路径及版本、是否有环境补丁、实际命令与覆盖；不要安装依赖或修改被审对象来促成运行。无需为本次设计重复跑整个839项套件。

## 4. 完成标准与报告格式

请只提交独立报告，至少包含：

- 实际模型、阅读文件、版本/SHA与本轮有无执行；执行过什么、未执行什么。
- 按章节列出P0–P3问题及证据；P0数据破坏/严重安全问题，P1错误业务行为或确认/门禁失真，P2边界/恢复/性能风险，P3文案/体验。设计缺口须给触发场景、受影响契约、最小建议，不替用户选政策。
- 对9个复核重点逐项给结论；需要补证据处明确“未确认”，不因有设计文字就标实现通过。
- 重点判断D01–D03是否完整、是否还有必须修改冻结接口的情况。若发现必须改冻结文件，报告现象、复现、涉及函数、最小改法、不改替代方案与影响面，不修改。
- 结论为“设计可进入用户审批/需增量修订/存在阻断”；不能宣布批次2已实施、批次1已冻结或项目已验收。

不要修改这两份设计；回复由用户转交Codex，Codex结合用户和DSH意见再做获准修订。复核完停止，告知用户可以暂停DSH；无任务时不读取旧文件反复消耗token。

## 5. 等待用户决定

本轮用户授权的是设计增量修订，已经决定的业务政策是缺失/ND分支。仍需决定：D01旧项目重导入还是单独迁移设计；D02独立批次2登记还是获准修订Stage4自身登记/守卫；D03下一批是否允许发布器最小扩展及独立启动入口。设计内容不替代这些决定，也不构成编码授权。
