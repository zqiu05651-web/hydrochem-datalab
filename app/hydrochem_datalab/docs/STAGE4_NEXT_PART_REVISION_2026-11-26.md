# T003 · Stage 4 下一部分设计 R2 修订与交接

R2修订日期：2026-11-27（原任务/文件名日期2026-11-26）。状态：`design_revised_pending_user_approval`。基于候选 `stage4-batch1-import-0.2.1`，仅获设计修订授权；批次1未正式冻结，批次2编码未启动。

## 1. 本次范围和新增内容

M4–M6是本次唯一新增政策；M1–M3和S1–S5保留。主设计仍为“批次2：追溯、清洗、BDL、单位与重复确认”，没有重写架构、修改底层契约或扩展业务功能。

- §4.4增加表注/实验室说明/数据字典证据，§4.2明确Review引用；证据来源、SHA、作用范围、原文和记录人可追溯，不能自动构成正式确认。
- §7首行拆为确认缺失与dash_unresolved；无定义dash为空、不进BDL明细，显示“请核实原表注”。表注明确且真实正式核对后，未检出走ND分支、未测/缺失归missing。原始文本和冻结token不变。
- §7.3独立列八类检测状态，dash_unresolved映射第8类而非增加第9类；检出率分母为有效检出+ND，缺失另报，不按替代数值>0判检出。仅规定未来口径，不新增统计服务或Stage5功能。
- 同步§6/8/9/10的指纹、快照、审计、门禁和展示，§11/12只补测试设计和Windows验收预期，不创建实际测试代码。交接说明头部标为R2，R1原文和既有证据保留。

## 2. M1–M6 / S1–S5逐条闭环

下列L为当前R2主设计的一基行号，配合章节定位；不是源码行号。主文件见[设计](STAGE4_NEXT_PART_DESIGN.md)，复核要求见[交接说明](STAGE4_NEXT_PART_REVIEW_HANDOFF.md)。

| 编号 | 处置 | 对应章节/主定位 | 改了什么或保留什么 |
|---|---|---|---|
| M1 | 保留 | §4.3 / §7.1第0步 / U04–U05、U07；设计L159 | 服务/政策入口先于基础扫描、意图与审计拒绝ND+0，直接调用抛ValidationError且审计增量0；正式表注ND同样适用。 |
| M2 | 保留 | §10 / F06 / §12 / D01；设计L462 | 旧项目文件保留，新身份下inspect.state=None、只显示blocker；查看须原完整0.2.1代码及锁定环境。 |
| M3 | 保留 | §2.2 C04 / §13 D02；设计L463 | 两种基线组织都因新application模块改变身份；指定现有依赖锁亦被哈希，不能靠换登记方式避免旧项目锁写。 |
| M4 | R2新增/修正 | §7 / §7.0 / §7.1 / U03、U08；设计L235 | missing与dash_unresolved拆分；无定义不生成数值/不进BDL明细并提示核实；正式表注ND/缺失分别分流。 |
| M5 | R2新增 | §4.2 / §4.4 / §6 / §8 / U11；设计L166 | 新增来源文件、完整SHA、适用sheet/列、原文片段、记录人与定位，明确ReviewRecord.evidence_refs的引用、核验和版本失效。 |
| M6 | R2新增 | §7.3 / U12；设计L289 | 独立列出八类检测状态；检出率按有效检测状态计数，ND替代不改计数、缺失另报，不实现统计页面。 |
| S1 | 保留 | §7.0 / U10；设计L245 | 冻结白名单不扩展；ND.、未测、<DL、<LOD仍non_numeric，表注解释不伪称冻结解析能力。 |
| S2 | 保留并按M4收敛 | §7.1第5步 / U08；设计L273 | 按trace_id+D_non_bdl+UNPARSEABLE_BDL精确剔除；纯未定义dash无BDL记录，正式表注ND不误剔除。 |
| S3 | 保留 | §7.1第4步 / U07 / §12；设计L271 | 含ND的混合批次选0整次拒绝；无逐trace方法/自动拆批，不改变方法或剔除ND。 |
| S4 | 保留 | §7.1第1–4步 / U09；设计L268 | BaseScanMaterial与最终新建对象隔离，显式运行时校验；数值BDL方法0不能泄漏内部0.025。 |
| S5 | 保留并按M4更新 | 目录 / §7.0 / U10；设计L260 | 保留目录及未知变体边界；/、／无定义改为dash_unresolved，不能猜为不适用或ND。 |

M1–M6均已体现在设计；S1–S5五项全部保留/采纳，没有未采纳项。这里的“落实”仅指设计契约，不是代码实现或测试通过。

## 3. 测试设计增量（全部未执行）

| 项目 | 输入/动作 | 预期与失败判据 |
|---|---|---|
| U03/U08 | 无定义dash集合、空白，方法0/1/2；有正式/临时/冲突表注 | 空白为missing、未定义dash为dash_unresolved，均无数值但状态不同；未定义dash无BDL summary/detail。任何猜填0、直接missing或误删其他issue即失败。 |
| U08/ND前置拒绝 | 正式表注=ND，分别无DL/有正式DL、方法0/1/2 | 进入ND分支；0直接ValidationError且基础扫描/意图/审计增量0，1/2受真实DL约束；不能因为原token=dash漏检。 |
| U11 | 来源文件/SHA/sheet/列/原文/记录人合法或篡改/缺失/跨域 | 仅正确引用且正式Review能改变语义；provisional/冲突不生效。往返保留，依据变化使下游失效，原件/历史事件不改。 |
| U12 | 八态，ND保留空值或合法替代，缺失/无效/不适用/待核实/临时记录 | 状态无损往返；有效检测口径稳定、ND替代不改变检出计数，缺失另报，零分母不可计算；数值>0判检出即失败。只是契约测试规划。 |
| A02 / Windows | 查询原文、依据、处理状态及BDL事件 | 未定义dash不混入BDL，正式ND能回链到表注/Review；界面“请核实原表注”，对真正问题仍阻断。 |

保留U04/U05/U07、U09/U10、旧项目身份与基线组织的R1测试判据；没有删除或放宽已有断言（实际测试文件未修改）。

## 4. 本轮实际执行与核验边界

实际执行：读取T003、DSH首轮/R1报告、调研与两份设计；回查cleaning/errors/repository/detection_report相关实现；使用现有Python3.14.6运行文档差异、15项目录锚点/八态表/逐条定位检查、只读SHA与ZIP CRC核对。不是pytest或冻结守卫运行。

项目快照覆盖377个可读文件，按预设范围核验只允许两份文档修改及本说明新增；其余375个原有可读文件应全部字节一致，实际发布后结果写入项目外verification_after.json。不可读取的路径：C:\Users\86186\Documents\Codex\2026-11-23\hydrochem-datalab-python-python-hydrochem-datalab\work\audit_project\hydrochem_datalab\.pytest_cache（PermissionError）。该缓存未做哈希断言；所有基线登记目标均可读并核对，不能把不可读目录说成已完整核验。

本轮已只读复核8份基线的84条登记引用、70个不同路径，全部匹配；8份BASELINE JSON保持原字节。没有新增基线。原0.2.1候选ZIP和原始XLS当前SHA与R1记录一致，发布后再核对。没有重包ZIP或打开工作簿解析数据。

**未执行：**pytest/冻结守卫pytest、AppTest、BDL纯函数探查、浏览器/服务、故障注入、联网/安装、标准原文独立核实、业务SQLite操作。本轮passed/failed/skipped为“未运行”，不是0/0/0；历史839/23、42×3和DSH35/35不冒充R2结果。

输入研究《BDL处理规则调研与政策建议.md》SHA256 `D29829762B280FDD5AD96C6BA88B2051E6686A15618CB83F620DB229B4E398CB`；引用其§1及§4第2/8条作为项目政策来源。调研含标准条文的二手记录，不能写成Codex/DSH本轮已核实标准原文。

## 5. R1 → R2差异及哈希

| 文件 | 字节数（前 → 后） | 修订前SHA256 | 修订后SHA256 |
|---|---|---|---|
| STAGE4_NEXT_PART_DESIGN.md | 63948 → 76651 | `1DF9E7251E52E4E7366CB9D3ADF7CA8731398AF9BCB75A8C0EA4CBEA2B2BC842` | `BD81E802EED42C2285A274902632BCBA84F35ED5BC33B69C2067FA1AF8A01D1C` |
| STAGE4_NEXT_PART_REVIEW_HANDOFF.md | 9873 → 12856 | `217F27EAD8A07E700510E3D20EF920775484079346AB3A8767643B049C6D74A0` | `E5EB49A9B999F81AF9EAACACDC05B4EA614EF5DD93548C415F72EBA08BC062CC` |

新增本说明与协作区T003_回复.md的修订前SHA/字节为null（此前不存在），发布前后完整值见R2 CHANGE_MANIFEST.json，避免在文件内部嵌入自身哈希。清单含路径、完整SHA、字节数、changed/added/removed和本轮检查边界；不发送整个项目ZIP。

项目外证据目录：`C:/Users/86186/Documents/Codex/2026-11-24/c-users-86186-documents-codex-2026-2/outputs/stage4_next_part_design_R2_T003_2026-11-26/`。保存before_原字节、project_before.json、R2_DOCUMENTS.diff、review_item_locations.json、baseline_reference_checks.json、verification_after.json及CHANGE_MANIFEST.json。R1证据目录保持原样，不覆盖旧报告或候选。

## 6. 独立复核及停止条件

DSH优先复核M4–M6及同步语义，按行回查M1–M3/S1–S5未回退；检验纯未定义dash与正式表注ND的BDL边界、证据范围/正式状态、八态与检出率的分离。只写独立报告，不改被审对象、不重跑无关历史任务。复核材料由用户转交，本次不自动唤醒DSH或轮询。

D01旧项目接续、D02基线/守卫组织、D03后续写范围仍待用户决定；本轮不替用户选。没有修改生产代码、测试、冻结文件、历史基线、验收记录、原始Excel或历史SQLite；不建立批次2基线、不实施、不合并、不冻结。交付后立即停止，等DSH复核与用户批准。
