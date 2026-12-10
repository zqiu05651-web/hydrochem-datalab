# Batch4 QC与诊断候选 · T016

状态：候选，待DSH独立复核及用户验收；未正式冻结、未发布。

使用Python 3.14.x与 `hydrochem_datalab/requirements-stage4-batch3.lock.txt` 所列依赖。
在PowerShell中先把 `HYDROCHEM_PYTHON` 指向已安装依赖的Python解释器，
再运行同目录 `run_stage4_batch4.bat`。地址为 http://127.0.0.1:8546 。
关闭启动终端结束服务；不要同时用新旧版本写同一个项目。

本版新增只读QC与诊断，复用冻结的Stage3A/3B算法。没有有效CBE也能运行其他可评估规则。
没有正式确认的水体类型时，MAD显示“不可评估：缺少已确认的水体类型。”
诊断只给排查线索，不等于确定因果。TEMP仅作来源参考，不新增QC规则。
外部处理数据的“修正依据未独立核实”限制贯穿上下文与结果。

从发行根运行 `python -m pytest -q interface/tests` 可复核Batch4。
`HYDROCHEM_BATCH4_TEST_ROOT` 可选；默认使用系统临时目录的独立子目录，
不能指定Documents或Desktop。`HYDROCHEM_BATCH4_REAL_XLSX` 必须由复核人指定
独立保管的对应格式实表，测试只读原件并在隔离项目中登记测试人确认；
没提供实表时该用例标为SKIP，不能宣称99项全通过。
从 `hydrochem_datalab` 运行 `python -m pytest -q tests` 可复核后端全量。

本包只带既有模拟测试工作簿，不含用户原始Excel、运行项目、SQLite/WAL/SHM、
旧候选包、缓存或密钥。个人路径仅限用户明确批准的三份原字节历史基线记录；
其他文件不得新增个人绝对路径。依赖安装包不在此ZIP；离线重装尚未验证。
历史文档与基线中的“当时未实施/未批准”是历史快照，不覆盖本候选的当前外层基线。

正式外层基线、完整逐文件清单和测试报告随ZIP并列交付；外层基线记录最终ZIP SHA256，
不放入ZIP以避免摘要自引用，也不放入后端目录以免改变既有软件身份。
本版没有自动迁移功能。验证新旧版本兼容和回退时请使用完整独立项目副本，
不得修改project.json绕过身份校验。真实用户项目和真实浏览器仍待统一验收。


## 历史基线路径有限例外

以下三份基线按用户批准保留原始字节，不替换、脱敏或重写。历史路径字段不用于当前运行时定位；基线文件本身仍须保留以通过身份与守卫核验。除此之外没有路径豁免。

| 相对路径 | 原始SHA256 |
|---|---|
| `hydrochem_datalab/BASELINE_STAGE3C.json` | `fc3ddcee6a99d32dedf8ad7cf15c6ac2132e27d0b0722ac0843d233505b44af2` |
| `hydrochem_datalab/BASELINE_STAGE4.json` | `dec00b4c77d080b3c9b3ee974b24854a7ab31f7ead14881fadccc1e4d320d4ce` |
| `hydrochem_datalab/BASELINE_STAGE4_BATCH2.json` | `462d8663dfb39bb5d06a11979752283e1ed880b282f274e79c820204ccce4103` |
