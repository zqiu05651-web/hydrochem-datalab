# 学术图件扩展（论文用）· academic_charts

基于 [WQChartPy](https://pypi.org/project/wqchartpy/)（Yang et al., *Groundwater*, 2022）
的期刊级水化学图件导出：**Piper 三线图 / Gibbs 图 / Durov 图 / Schoeller 图 / Stiff 图**，
每种图输出 **PDF + SVG + 300 dpi PNG**。

主程序内的手绘 SVG Piper/Gibbs 仍用于屏幕浏览；本扩展只负责论文图件导出。
因 wqchartpy + matplotlib 约增加 104 MB、且不在主程序锁定依赖内，按约定做成
**可插拔扩展**：独立 `.venv`、独立依赖，删除本文件夹即等于卸载，不影响主程序。

## 安装（一次性）

双击本目录的 `setup.bat`（Windows）：

1. 在本目录内创建 `.venv`；
2. 按 `requirements.txt` 安装 wqchartpy==0.1.10 / matplotlib==3.11.2 /
   pandas==3.0.3 / numpy==2.4.6；
3. 自检导入是否成功。

需要 Python 3.10+ 已在 PATH 中。安装完成后，HydroChem 结果页的
「学术图件（论文用）」区块会显示“已就绪”。

## 在 HydroChem 里用

结果页 →「学术图件（论文用）」→ 勾选图种 → 点「导出学术图件」，
页面会把当前批次已核验的样品数据交给本扩展渲染，并逐个提供下载按钮。
扩展未就绪时，该区块仍可下载「图件数据包 (CSV)」供手动运行。

## 手动运行

```bat
.venv\Scripts\python.exe charts.py --input samples.csv --out 输出目录 --charts piper,gibbs
```

`--charts` 可选 `piper,gibbs,durov,schoeller,stiff`（逗号分隔，默认 `piper,gibbs`）。

### 输入 CSV

浓度单位 mg/L。必需列：`Sample, Na, K, Ca, Mg, Cl, SO4, HCO3`；
可选列：`CO3, NO3, F, TDS, EC, pH`。

- CO3 缺失按 0；TDS 缺失按离子总和估算（HCO3 计 0.5，与主程序口径一致）；
  pH 缺失按 7.0 填充（仅 Durov 用）。所有替补都会写进 `manifest.json` 的 warnings。
- 缺失单元格按 0、负值截断为 0，均计数警告。
- Stiff 图逐样品各出一份（文件名 `stiff_<样品编号>.pdf/svg/png`）。

### 输出

输出目录内：各图种文件 + `meq_percent.csv`（各离子 meq/L 与 meq%，
由 charts.py 自行计算，供核查）+ `manifest.json`（产物清单、失败清单、
警告、版本信息）。单个图种失败会记录在 manifest 中并继续其余图种。

## 样式说明与已知限制

- charts.py 在导入 wqchartpy 前统一设置衬线字体栈
  （Times New Roman → Liberation Serif → STIXGeneral → DejaVu Serif）
  与放大字号；但 wqchartpy 个别图种会在绘图函数内部再改个别字号
  （如 Piper 的 font.size），无法从外部完全覆盖，图面细节以实际渲染为准。
- 实际可用字体取决于本机字体库：Windows 一般有 Times New Roman；
  缺失时回退到 DejaVu Serif，外观略有差异。
- 分组颜色按样品编号的字母前缀自动分配（Okabe-Ito 色板），
  如需按采样点/含水层自定义分组，请改样品编号前缀或改 charts.py 的 prepare()。
