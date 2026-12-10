# 饱和指数扩展（PHREEQC）· phreeqc_si

用 USGS 官方 **PHREEQC 3.8.6-17100** 批处理版，为当前批次已核验的样品数据
计算四种矿物的**饱和指数 SI**：方解石（Calcite）、白云石（Dolomite）、
石膏（Gypsum）、岩盐（Halite）。

SI 是**参考结果**：在结果页展示、可下载 CSV、可附入图文分析报告
（标注「PHREEQC 扩展计算，参考结果」），**不进入主程序的审计链**，
不替代 CBE / QC 等正式计算。

## 不需要安装

本扩展自带运行所需的全部文件，HydroChem 检测到本文件夹即显示“已就绪”：

| 文件 | 说明 |
|---|---|
| `bin/phreeqc.exe` | PHREEQC 3.8.6-17100 Windows 64 位批处理版（Release，无绘图版） |
| `database/phreeqc.dat` | 随官方安装包发布的热力学数据库 |
| `run_si.py` | 桥接脚本（纯 Python 标准库）：生成输入、调用计算、解析结果 |
| `extension.json` | 扩展元信息 |

**卸载 = 删除本文件夹**，主程序不受影响（结果页该区块回到“未检测到扩展”）。

## 二进制来源与完整性（可复核）

- 来源：USGS 官方 PHREEQC 页面发布的 Windows 64 位批处理版安装包
  `phreeqc-3.8.6-17100-x64.msi`，SHA256：
  `6e5f6697fa727f919eb4e7c1c2bc20e8c2717378aaf77731efd831ef66578243`
  （与 USGS 发布一致；该哈希已在本机真机安装时独立核对过一次）。
- 从上述安装包中原样提取，未做任何修改：
  - `bin/phreeqc.exe`：3,550,208 字节，SHA256
    `d1cc2ad3ae66af8a95c3fbb605affc4d22149c8d5aab4239919792c524635006`
  - `database/phreeqc.dat`：55,183 字节，SHA256
    `3be63aa92ab61fffd70e4bdf39e488bc32c1c1eaa71e1b41a4bf2fd33c1f5624`
- PHREEQC 为 USGS 公开软件（Public Domain，见安装包内 NOTICE）。

## 计算口径（与论文方法部分可直接对应）

- 输入取当前批次**已核验**的 mg/L 剖面，与学术图件扩展同一数据契约；
- 每样品一个 SOLUTION：温度为页面设定值（默认 25 °C；批次无实测水温时
  属假设值，界面与报告中均会注明）、pH 用实测值、pe = 4、
  碱度以 HCO3 实测值计（Alkalinity … as HCO3）；
- 元素映射：NO3→N(5)、SO4→S(6)；缺失离子整行省略（不填 0 冒充实测），
  实测 0（如 K=0）照抄 0；
- CO3 不单独纳入（碱度已由 HCO3 计），如数据含 CO3 会在结果中给出提示；
- 数据库固定 phreeqc.dat，版本固定 3.8.6-17100，结果可复现。

## 实现要点

phreeqc.exe 在命令行参数路径含中文字符时会报 `Cannot open file`，
因此桥接脚本把 exe、数据库与输入文件复制到系统临时目录（ASCII 路径）
内以相对路径运行，算完再把产物带回。单个样品失败只记录在案，
不拖垮整批。

## 手动运行

```bat
python run_si.py --input samples.csv --out 输出目录 --temp 25
```

输入 CSV 列（mg/L）：`Sample, Na, K, Ca, Mg, Cl, SO4, HCO3, CO3, NO3, F, TDS, EC, pH`。
输出：`phreeqc_input.pqi`（实际送算的输入）、`si_results.csv`、`manifest.json`
（含版本、数据库哈希、逐样品结果与失败清单）。
