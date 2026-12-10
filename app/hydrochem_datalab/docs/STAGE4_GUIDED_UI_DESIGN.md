# Stage4 G1＋G2 隔离增量实现说明（T010）

日期：2026-11-27。依据：已审G1整合设计、G2补充、T010正式授权。交付目标：Python 3.14.x（实际验证小版本3.14.6）。仅验证3.14，不宣称3.12/3.13兼容。

本实现仅在`work/stage4_batch3_guided/hydrochem_datalab`新增13项文件。基础版本为`stage4-batch3-calculation-0.1.0`，原ZIP SHA256为`A1C4D023E088ADFB24D5F69CD2EA8554AAB008CF2176263E5F29C5E79655D0AB`。原树、候选、旧基线、用户及DSH项目均不改写。本版是待独立复核增量，未正式验收、未冻结。

## 入口与业务链

`run_stage4_batch3_guided.bat` → `app_stage4_batch3_guided.py` → 两个新页面 → `ReferenceCalculationService` → 原`CalculationService/PreparationService/ProjectService` → 原`CalculationRepository`。新增服务只公开三个只读方法，不覆盖任何写方法。项目软件版本字段仍由原代码记录为批次3版本；增量标识及独立身份由新入口/基线/交付身份记录表达。

入口持有非控件会话上下文`hydro_guided_context`。操作者、项目、批次须明确采用；不自动选第一批。草稿按project_id＋batch_id＋revision隔离，保留于会话；导航不产生持久化、审计或正式确认。版本变化清除确认、标过期并切换读取版本；命令仍传原expected_revision，冲突不自动重试。新会话只恢复落盘数据。控件状态不作为授权凭证。

准备页三个任务依次为结构与字段、单位与来源、清洗。逐轴/逐目标提交，允许未知单位保存为草稿；不把provisional升级为正式确认。依据登记与精确核对共用原发布协议。计算页只保留配对、精确配对问题/公式来源问题确认、verified CBE及解释，不能反向覆盖准备状态。原完整页面保留字节但不注册到引导导航。

## 非离子只读投影

`get_reference_unit_options(metric)`：真实离子委托原单位选项；TDS/pH/EC/TEMP只返回原保存接口可接受的单位；None/未知指标拒绝。未选择不赋默认单位。

`get_non_ion_reference_view(batch_id, *, expected_revision)`：从已核验快照、映射、声明、review及准备命令投影。严格核对source SHA、sheet、parse指纹、行列范围、revision，读取前后查版本。无解析/映射明确返回未准备；不根据表头自动认定正式指标。

`get_non_ion_reference_details(batch_id, reference_id, *, expected_revision)`：按SHA＋sheet＋物理格生成reference_id，项目/批次/revision另限作用域；重复样品保持多条物理行，不按样品号覆盖。保留空白、ND、公式、缓存及公式能力、单位原证据、分轴状态、相关依据、排除行和样品编号格。无单位行时原单位证据为空正常。xlsx读取公式文本/已有缓存，不重算；xls不具备公式/合并结构可判定能力。

非离子不创建trace，不产生analysis_value/meq_value；明确不参与当量/CBE。详情只显示关联准备对象及样品范围的审计，文件事件单列为上下文，不称为逐格确认。仅准备页单位/来源步骤可编辑。TEMP确认只登记来源/单位，不证明温度合理性。本版没有QC；未来pH/TDS/EC可按适用契约供QC消费，不能误写成非离子禁止进入QC。

## ND完整策略与已知阻断

已保存policy、会话候选、本次明确核对分开。加载完整旧策略，编辑一项不清除其他项；列明保留、新增/更改、移除、不可用项。全部限值逐项核对后仅调用一次原run_cleaning。每个限值严格7字段：value、unit、limit_type、review_state、basis_type、reason、evidence_refs。无独立限值保存API；未提交内容刷新/关闭可能丢失。失败不显示保存成功。

发现原`application/cleaning_policy.py`在无数值BDL分支使用`value_type='measured'`。不能在仅新增文件且不覆盖写方法的授权内修复。新页在无界限ND、文字`<检出限`及无可发布值的定量不足分支调用清洗前明确阻断，保留原文，不制造数值。空白/破折号仍不填数；数值`<L`按原显式方法处理，检测状态保持独立。

**因此两个ND中只有A界限已知时，不能从新页单独发布A策略，须补齐B真实界限，或等待单独批准修复旧无数值类型问题。**“先保存A再补B”的目标未完整实现，不得以完整A+B测试替代。已有历史A-only策略可读取，候选可补B；它不代表本新流程允许产生同样的遗留误标。本次未修改旧清洗器，不宣称修复。该项为T010待决实施阻断，其余获准功能继续验证。

## 自动化差异门禁

原两页对应新两页。门禁固定两份原页完整字节SHA，原页将来任何变化均报错，要求重新评估对应修复是否需要同步。计算页允许差异明确为：共享上下文、专用导航/状态与只读非离子区；移除所有准备写操作。六项保留的科学服务调用比较完整AST实参，非允许新增/删除服务调用报错；以主动篡改原页、revision参数及加入清洗调用的负例证明门禁会失败。新页自身完整SHA受独立基线约束，未扩大忽略区域。

## 环境、身份及交付

本次独立venv使用Python3.14.6，无sitecustomize；依赖从既有离线wheelhouse按精确锁安装，无网络、不下载解释器。首次长路径安装失败日志保留；通过短盘符安装的最终venv路径、包清单、pip check及运行日志独立归档。xlrd/xlwt安装及XLS测试执行数以实际记录为准。

新增基线登记其余12文件及原文件SHA；自身摘要由外部清单记录，不产生自引用。依赖锁在交付输出目录，源码保留原精确锁。原software_identity含基线内容，因此最终软件身份、测试实际结果写到外部证据，基线引用该记录，不能将最终身份递归写回自身。最终身份稳定后再运行测试和生成独立演示项目。

新身份只用新项目重导入，旧项目用原匹配树；不修改project.json或迁移。源码ZIP排除项目/SQLite/Excel/venv/缓存；运行证据及失败日志另交付，原候选不覆盖。Python3.14和pandas3.x较新，换机/重装使用同一精确锁，已验证仅3.14。
