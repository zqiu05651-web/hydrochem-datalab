# 批次2实施授权与写范围

日期：2026-11-27。用户已批准D01新项目重导入、D02独立批次2基线、D03非冻结发布层最小钩子及独立启动入口，并批准按T003 R2和T004 D1.1实施。状态：implementation_in_progress，非验收/冻结。

批次名：追溯、清洗、BDL、单位与重复确认，含输入声明三轴（指标/单位/来源性质）。允许先导入、保存待确认单位及临时草稿；不能作为正式确认或计算许可。不含配对、CBE、QC/诊断业务、数值修正/撤销、Stage5。

具体项目写范围（均新增，不修改任何既有项目文件）：

- application/preparation_models.py
- application/confirmation_policy.py
- application/cleaning_policy.py
- application/preparation_codecs.py
- application/preparation_workflow.py
- application/preparation_service.py
- application/repository_batch2.py
- app_stage4_batch2.py
- pages/2_清洗与确认.py
- run_stage4_batch2.bat
- requirements-stage4-batch2.lock.txt
- tests/test_stage4_preparation_policy.py
- tests/test_stage4_preparation_codecs.py
- tests/test_stage4_preparation_integration.py
- tests/test_stage4_preparation_ui.py
- tests/test_stage4_preparation_recovery.py
- tests/test_baseline_stage4_batch2.py
- BASELINE_STAGE4_BATCH2.json
- docs/STAGE4_BATCH2_TASK_SCOPE.md
- docs/STAGE4_BATCH2_IMPLEMENTATION_REPORT.md
- docs/STAGE4_BATCH2_WINDOWS_ACCEPTANCE_CHECKLIST.md

发布扩展采用新增ProjectRepository子类，避免改动旧基线登记的repository.py；仍为意图→候选→必要完成审计→原子指针，不新增迁移、恢复引擎或审计schema。新服务复用旧导入/解析公开方法，并在新发布层使上游解析变动失效preparation。

先在项目外隔离副本实施/测试；验证后仅发布此清单的新文件。所有旧文件、旧BASELINE、原始Excel/旧raw、SQLite历史、0.2.1候选包保持不动。项目外证据/测试项目单独保存，不进入源码包。源码清单与文档清单分两组交接，每组不超过20项。

交付目标Python3.14.x，记录实际小版本与精确依赖。不得推定3.12/3.13兼容。真实业务三项旧判断继续待确认，不把测试操作升格为用户确认。DSH只独立复核，由用户决定验收。
