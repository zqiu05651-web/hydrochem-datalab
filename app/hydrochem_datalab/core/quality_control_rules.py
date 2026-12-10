"""Stage 3A quality-control constants and rule definitions."""

RULE_VERSION = "1.1.0"
HCO3_TDS_COEFFICIENT = 0.4917  # HCO3 coefficient in the theoretical TDS estimate.
MAD_ROBUST_Z_COEFFICIENT = 0.6745  # Normal-consistent scaling for the MAD robust z score.

RULE_DEFINITIONS = {
    "sample_id_integrity": {
        "rule_name": "样品编号完整性",
        "severity": "error / not_assessable",
        "expected_condition": "样品编号非空且在当前输入批次中唯一。",
        "basis": "样品编号是连接同一样品观测与追溯记录的键。",
        "applicability_limitations": "仅检查本次传入的数据表；跨文件身份冲突需结合来源追溯核查。",
    },
    "required_ion_presence": {
        "rule_name": "必需离子数据完整性",
        "severity": "not_assessable",
        "expected_condition": "TDS 估算公式列出的九种离子均有唯一、有限、非负输入。",
        "basis": "按项目指定的 TDS 估算公式及必需离子字段检查。",
        "applicability_limitations": "本检查不把缺失值当作零；缺列、缺值或负值时相关结果无法评估。",
    },
    "concentration_value": {
        "rule_name": "浓度值有效性",
        "severity": "error / not_assessable",
        "expected_condition": "浓度为有限数值且不小于零。",
        "basis": "浓度参与后续水化学计算时应为可解释的有限非负值。",
        "applicability_limitations": "只报告非数值或负值，不自动修正；合理性仍需专业复核。",
    },
    "unit_assessment": {
        "rule_name": "单位可评估性",
        "severity": "not_assessable",
        "expected_condition": "参与比较的浓度单位能够明确并转换为 mg/L。",
        "basis": "浓度比较前统一到 mg/L，并调用阶段1单位换算接口。",
        "applicability_limitations": "未识别或缺失单位时不猜测单位；EC 仅接受明确支持的写法。",
    },
    "ph_range": {
        "rule_name": "pH 范围",
        "severity": "error / warning / not_assessable",
        "expected_condition": "0 ≤ pH ≤ 14；5 ≤ pH ≤ 10 为筛查范围内。",
        "basis": "阶段3A批准规则给定的 pH 数值边界 0、5、10、14。",
        "applicability_limitations": "范围筛查不代表水样真实性判断或地质成因解释。",
    },
    "tds_ion_sum": {
        "rule_name": "TDS 与理论离子总量一致性",
        "severity": "warning / not_assessable",
        "expected_condition": "TDS_measured / TDS_calc 位于配置的参考区间。",
        "basis": "阶段3A批准公式；HCO3 项使用 HCO3_TDS_COEFFICIENT。",
        "applicability_limitations": "区间外不直接认定 TDS 错误；漏测离子、方法、烘干温度、分析误差和组成差异仅为核查方向。",
    },
    "tds_ec_ratio": {
        "rule_name": "TDS 与电导率比值",
        "severity": "warning / info / not_assessable",
        "expected_condition": "TDS(mg/L)/EC(µS/cm) 位于配置参考区间；仅越过外侧提示边界时警告。",
        "basis": "阶段3A批准的 TDS/EC 参考区间和外侧警告边界。",
        "applicability_limitations": "该比值受水样组成与测量方法影响；区间外提示不作因果判断。",
    },
    "ec_cation_ratio": {
        "rule_name": "电导率与阳离子当量关系",
        "severity": "warning / info / not_assessable",
        "expected_condition": "100 × 现有验证 CBE 阳离子当量总和 / EC 位于配置参考区间。",
        "basis": "阶段3A批准公式；阳离子总和直接读取 VerifiedCBEResult。",
        "applicability_limitations": "不在 QC 中重算阳离子当量；EC 高于配置阈值时超界仅提示 info。",
    },
    "cbe_status": {
        "rule_name": "既有 CBE 状态提示",
        "severity": "warning / error / not_assessable",
        "expected_condition": "引用已有正式验证 CBE 状态，不在 QC 内重算。",
        "basis": "core.consistency.compute_cbe_verified() 已生成的状态、百分比和当量总和。",
        "applicability_limitations": "QC 仅转述既有结果，不生成或改变正式门禁状态。",
    },
    "mad_outlier": {
        "rule_name": "分组 MAD 统计离群提示",
        "severity": "info / not_assessable",
        "expected_condition": "同水体类型、同离子组内样本数达到阈值且 |z| 不超过配置阈值。",
        "basis": f"阶段3A批准稳健 z = {MAD_ROBUST_Z_COEFFICIENT:g} × (x - median) / MAD；系数为 MAD 稳健 z 的正态一致性缩放系数。",
        "applicability_limitations": "统计离群提示不代表错误；不得据此自动删除或修正样品。",
    },
    "bdl_handling": {
        "rule_name": "BDL 处理状态",
        "severity": "error / info / not_assessable",
        "expected_condition": "未知检出限不得推断或自动替代；需确认事项保持待处理。",
        "basis": "读取 CleaningResult 的原始 BDL 文本、解析限值、替代值与确认状态。",
        "applicability_limitations": "未提供 CleaningResult 时无法检查清洗后的 BDL 状态；QC 不自动填补或确认。",
    },
    "duplicate_resolution": {
        "rule_name": "重复样品处理状态",
        "severity": "error / info / not_assessable",
        "expected_condition": "每个已发现的重复组均有可关联的追溯记录和明确处理状态。",
        "basis": "读取 DetectionReport 的重复事件状态，并与 TraceTable 重复组和解决记录核对。",
        "applicability_limitations": "不从 DataFrame 索引推断重复事件；缺少事件报告或追溯表时检查不完整。",
    },
    "trace_completeness": {
        "rule_name": "原始追溯完整性",
        "severity": "error / not_assessable",
        "expected_condition": "TraceTable 负责追溯的离子字段可关联到文件标识、工作表、原始行列/单元格、样品、字段和值。",
        "basis": "TraceTable.build_traces 按 ion_columns 为每个样品-离子单元格生成 CellTrace；CellTrace.ion 定义当前追溯字段。",
        "applicability_limitations": "当前 CellTrace 仅追溯离子字段，不含 pH、TDS、EC 等非离子测量；当前输入未提供的来源元数据或清洗处理记录无法补造；当前 DataFrame 行号不作为 Excel 行号。",
    },
    "formula_pairing_integrity": {
        "rule_name": "公式与配对异常",
        "severity": "error / not_assessable",
        "expected_condition": "公式引用、缓存值、样品及原始/修正配对均可核对。",
        "basis": "读取现有 PairingReport 的 FormulaFlag、PairingIssue 和 trace_ids。",
        "applicability_limitations": "不重新解析公式、不执行公式、不修改或确认配对结果。",
    },
    "raw_corrected_difference": {
        "rule_name": "原始与修正数据差异",
        "severity": "info / warning / not_assessable",
        "expected_condition": "只对唯一且可比较的配对报告原值、修正值、差值、相对变化和确认状态。",
        "basis": "读取现有 PairingReport DifferenceRow 的配对值、公式信息和来源标识。",
        "applicability_limitations": "配对缺失或不唯一时不计算差异；不覆盖原始值、不自动采纳修正值或送入正式 CBE。",
    },
}

