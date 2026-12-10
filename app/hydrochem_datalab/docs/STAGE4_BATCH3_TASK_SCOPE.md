# 批次3获准写范围

2026-11-27，用户批准T007及两份补充的五项方案，允许隔离副本正式实施。候选版本stage4-batch3-calculation-0.1.0；不得自行冻结。

隔离副本位于工作区work/stage4_batch3/hydrochem_datalab。原源码、批次1的0.2.1候选ZIP、批次2原候选、原基线及用户/DSH项目均只读保留。新项目重导入，不修改项目身份或旧审计。新的独立测试项目仅有测试效力。

本批新增：application/calculation_models.py、calculation_inputs.py、calculation_codecs.py、calculation_workflow.py、repository_calculation.py、calculation_service.py；app_stage4_batch3.py、pages/3_配对与CBE.py、run_stage4_batch3.bat；6份test_stage4_calculation_*.py；BASELINE_STAGE4_BATCH3.json、requirements-stage4-batch3.lock.txt及本目录3份STAGE4_BATCH3_*.md。

唯一获准修改的复制既有文件：BASELINE_STAGE4_BATCH2.json，登记页面和UI测试既有修复后的摘要，保留旧测试历史、旧基线摘要及未正式验收状态。其余历史生产/测试/文档和Stage1–3C基线不改字节。

本批范围：正式输入适配、单位换算、受限同工作簿配对、精确问题关联和逐项确认、compute_cbe_verified双上下文门禁、结果/解释、成功/阻断审计、发布与失效、新入口。无QC/诊断、统计/Piper、完整导出、AI、人工数值覆盖/撤销、旧项目迁移、跨文件配对或冻结模块重构。

测试、环境、独立运行项目、日志、保护清单和构建脚本位于源码之外的outputs/stage4_batch3_2026-11-27；均不进入源码ZIP。已有147份临时材料不清理。
