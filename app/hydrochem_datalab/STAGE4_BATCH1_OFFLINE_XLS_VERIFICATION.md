# Stage 4 批次1离线 .xls 复核

日期：2026-11-26。仍为预表头基础部分；批次1未完成、未冻结。

用户提醒的离线包为 C:\Users\86186\Desktop\xlrd_xlwt_offline_wheels_2026-11-25.zip。
ZIP SHA256：E33CBEAF8CDF7A2A143B3B646221C19C30F77436177C72AA193F306FD30DE528，大小195625字节。

| wheel | SHA256 |
|---|---|
| xlrd-2.0.2-py2.py3-none-any.whl | EA762C3D29F4CCA48D82DF517B6D89FBCE4DB3107F9D78713E48CD321D5C9AA9 |
| xlwt-1.3.0-py2.py3-none-any.whl | A082260524678BA48A297D922CC385F58278B8AA68741596A87DE01A9C628B2E |

以上全部匹配用户原先提供的完整哈希。仅提取两个经过核验的wheel至项目外，再用 --no-index 安装，未联网。

交付目标 Python 3.14.x，实际仍为3.14.6。相同干净 venv 内新增 xlrd==2.0.2、xlwt==1.3.0；其余包版本不变，全部实际包与精确锁一致；不声明3.12/3.13兼容。

| 实际执行 | passed | failed | skipped | errors |
|---|---:|---:|---:|---:|
| 两项 .xls | 2 | 0 | 0 | 0 |
| 基础专项 | 26 | 0 | 0 | 0 |
| 联合冻结/登记守卫 | 48 | 0 | 0 | 0 |
| 全量 pytest | 800 | 0 | 0 | 0 |

证据：verification/stage4_batch1_offline_xls/ 中的独立日志、JUnit XML、命令 JSON、pip check、完整freeze及wheel核验记录。旧798 passed / 2 skipped记录、原始进展ZIP保留；旧基线完整副本见该目录下prior_without_xls/。

仅修改Stage 4锁文件、独立基线、实施报告、验收清单并新增本复核说明；生产代码和测试文件字节均不变。全部7份旧基线和47个登记冻结文件重新核对，原始Excel摘要不变，详见哈希对照。

依赖和运行库不放入源码ZIP。完整离线重装、真实表头/导入页、人工映射和浏览器原型尚未验证。仍等待皇甫川脱敏表头，未启动批次2–6。
