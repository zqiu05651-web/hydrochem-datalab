# Stage 4 真实接口盘点

日期：2026-11-26。性质：设计输入，不是实现或验收记录。范围：Stage 4 候选调用的公开入口、承载对象及例外路径。所有 UI 调用均须经过未来新增的 `application/`，表内“可直接调用”仅指该层可以调用。

## 1. 证据与判读方式

2026-11-25 已对 17 个模块运行 `inspect.signature`，读取数据类字段、公开方法和源码显式异常；本次再次检查核心 12 个入口的运行时签名，并阅读相关返回路径和委托调用。原始输出保存在项目外 [runtime_interfaces.txt](C:/Users/86186/Documents/Codex/2026-11-24/c-users-86186-documents-codex-2026-2/outputs/stage4_review_2026-11-25/runtime_interfaces.txt)。未对每一异常分支单独故障注入。

下面省略部分类型注解以便阅读，但保留参数顺序、`*`、默认值及可变关键字参数。`MISSING` 代表源码 `_MISSING_CONTEXT` 单例，不是可传入的字符串；`UNSET` 代表适配器上下文哨兵；`factory` 代表数据类默认工厂。没有返回注解的方法，返回类型按源码确认并明确注明。“无显式异常”不表示不会出现 Python、依赖库或文件系统异常。

## 2. 读取、版面、映射

| 模块 / 真实签名 | 返回 / 异常 | 适用判定 |
|---|---|---|
| `io_excel.sha256_of_file(path, chunk_size=1048576)` | `str`；文件系统 `OSError` 等可传播 | 可直接调用；文件身份使用完整 SHA256。 |
| `io_excel.read_workbook(path, *, engine=None)` | `WorkbookRecord`；`MissingExcelFileError`、`UnsupportedExcelFormatError`、`CorruptExcelError`、`EngineUnavailableError`，均属 `ExcelReadError` | 需适配导入复制、项目路径和审计；源函数只读。支持 xlsx/xlsm/xls，不执行公式。 |
| `WorkbookRecord.sheet(self, name)` / `find_sheet(self, name)` | `SheetRecord`；`ExcelReadError` | 可直接调用；前者精确匹配，后者对规范化匹配歧义拒绝猜测。 |
| `WorkbookRecord.to_dict(self)` | `dict` | 仅概要；不包含完整单元格网格，不能直接作为可恢复项目。 |
| `SheetRecord.cell(self, row, column)` | `CellRecord` 或 `None` | 可直接调用；坐标从 1 起，越界返回 None。 |
| `SheetRecord.row_texts(self, row, *, column_from=1, column_to=None)` / `row_values(...)` | `list[str]` / `list[Any]` | 可直接调用；预览须同时保留真实行列号。 |
| `SheetRecord.expanded_grid(self)` | 单元格网格，按源码 | 展示/识别用；不得用合并扩展结果覆盖原始坐标。 |
| `layout_detect.detect_layout(sheet, *, max_header_scan=60)` | `LayoutReport`；`TypeError` | 需人工复核适配；现有识别包括横向/纵向候选，首批服务只接横向。 |
| `layout_detect.apply_manual_layout(sheet, *, header_row, data_start_row, data_end_row=None, ion_columns=None, sample_id_column=None, unit_row=None)` | `LayoutReport`；`TypeError`、`ValueError` | 可供 service 构造横向人工版面；校验范围、标准字段、样品列和汇总行仍由 service 补充。 |
| `column_mapper.map_headers(headers, *, units=None)` | `ColumnMappingReport`；无显式 raise | 需适配人工覆盖及冲突展示；不接收“人工覆盖配置”参数。 |
| `identify_header(text)` / `extract_unit(text)` | `HeaderMatch` / `UnitMatch` 或 None | 辅助展示可直接调用，不能凭匹配结果自动确认。 |

返回对象关键事实：`CellRecord` 保存 sheet、row、column、address、raw_text、value、data_type、is_formula、formula、cached_value、number_format、is_merged、merged_anchor；`raw_text` 不是 Excel 自定义格式渲染出的显示文本。xls 的 `formulas_available=False`，不能承诺从中读取公式文本。

`LayoutReport` 保存 header_rows、unit_row、data_start_row/end_row、sample_positions、ion_positions、field_positions、summary_rows、unrecognized_areas、needs_confirmation、manual 等。`ColumnMappingReport` 保存 items、conflicts、unknown_columns、missing_units、ion_columns、needs_confirmation。两者存在 `to_dict()`，未提供完整统一的项目恢复入口。

## 3. 追溯、清洗与明确确认

```python
trace_id_for(file_sha256, sheet, address) -> str
parse_trace_id(trace_id) -> ParsedTraceId
build_traces(sheet, *, file_sha256, ion_columns, header_texts,
             mapping_methods, sample_ids, unit_by_column=None,
             detection_report=None) -> TraceTable

clean_records(traces, *, bdl_method=0, batch_id=None,
              unit_status=None, unit_confirmed_values=None,
              unit_confirmed_by=None, unit_confirmed_at=None,
              mapping_report=None, detection_report=None) -> CleaningResult
detect_bdl(raw_text) -> BdlDetection
bdl_replacement_value(detection, method=0) -> tuple[Optional[float], str]

duplicate_event_id(sheet, sample_id, ion, conflicting_trace_ids=(), *,
                   file_sha256=None) -> str
resolve_duplicate_events(trace_table, resolutions, detection_report=None)
```

| 入口 / 对象方法 | 返回与异常 | service 约束 |
|---|---|---|
| `build_traces` / trace ID 函数 | `TraceIdFormatError`；追溯 ID 为完整文件摘要前 12 位＋sheet＋单元格 | 必须传真实完整文件 SHA；service 另外保存完整 SHA、batch、sheet 防止来源歧义。`ion_columns` 为列号→字段，`sample_ids` 为行号→样品。 |
| `TraceTable.query_all(self, sample_id, ion)` / `query(self, sample_id, ion)` | tuple / `CellTrace` 或 None；`query` 多重来源抛 `DuplicateSampleError` | 不静默取首条；`by_sample(self, sample_id)` 返回 tuple。 |
| `TraceTable.resolve_duplicates(self, resolutions, *, detection_report=None)` | 新 `TraceTable`；`ValueError`、`TraceIdFormatError` | 用户逐事件选择；跨表重复优先使用下述事件级函数。 |
| `resolve_duplicate_events` | 输入单表→单表；mapping→dict；表序列→tuple，均按源码；`ValueError` | `DuplicateEventResolution` 明确绑定 event_id；可更新候选 DetectionReport，不能更新权威旧版本。 |
| `clean_records` | `TypeError`、`ValueError`、`UnitError` | 清洗 issues 必须纳入同一候选 DetectionReport；不把替代值、原值、人工值混在一起。 |
| `detect_bdl` / `bdl_replacement_value` | 后者方法非法抛 `ValueError` | 未知限值 `<检出限` 无具体数值，方法 0/1/2 都不能补 0；沿用冻结语义。 |
| `CleaningResult.to_dataframe(self)` / `query_all(self, sample_id, ion)` / `query(self, sample_id, ion)` | DataFrame / tuple / `CleaningRecord` 或 None；多匹配抛 `MultipleMatchError` | 只读展示；`blocking_reasons` 是清洗提示，不能代替正式入口放行。 |
| `DetectionReport.add(self, issue)` / `extend(self, issues)` | `ConfirmationItem` / None | 候选版本登记真实问题；按既有 key/event_id 去重，不制造空报告绕门禁。 |
| `DetectionReport.mark_resolved(self, *, sheet, sample_id, ion, error_type='DUPLICATE_SAMPLE_ION', confirmed_by, note='', event_id=None)` | bool；确认人空抛 `ValueError`；无匹配或不唯一返回 False | 仅明确用户操作可以调用；必须检查 bool。QC/诊断不得调用。 |
| `DetectionReport.to_dict(self)` | dict | 展示与序列化输入；无通用 from_dict，须新建严格版本化编解码。 |

候选构造对象的真实参数：

```python
TraceTable(records, duplicates=(), resolutions=(), file_sha256=None)
DuplicateResolution(sample_id, ion, selected_trace_id, confirmed_by,
                    note='', confirmed_at=factory)
DuplicateEventResolution(event_id, sample_id, ion, selected_trace_id,
                         confirmed_by, note='', confirmed_at='')
DetectionReport(items=factory)
ConfirmationItem(error_type, message, severity='error',
                 requires_manual_confirmation=True, sheet=None,
                 sample_id=None, ion=None, conflicting_cells=(),
                 conflicting_trace_ids=(), resolved=False,
                 resolution_note='', confirmed_by='', event_id=None)
CleaningResult(records, issues, units, bdl_method, batch_id, combined_columns=())
```

`DuplicateResolution` / `DuplicateEventResolution` 校验失败抛 ValueError。service 应使用冻结代码返回的 CellTrace/CleaningRecord，不自行编造正常记录。其完整字段已在原始 inspect 输出中列出；编解码字段集须在实现时作为独立契约验证。

## 4. 公式与配对

```python
parse_formula(formula, *, sheet, workbook, cell='') -> FormulaFlag
identify_formulas(workbook) -> tuple[FormulaFlag, ...]
classify_sheet(sheet) -> SheetClassification
pair_workbook_sheets(workbook, *, tolerance=0.01) -> PairingReport
PairingReport.confirm(self, issue_id, *, confirmed_by, rationale, trace_ids=())
    -> PairingConfirmation
PairingReport.register_unresolved(self, detection_report) -> None
PairingReport.to_dict(self) -> dict
```

配对入口 tolerance 非法抛 ValueError；公式不支持时主要记录 FormulaFlag 状态和原因，不执行公式。confirm 未知 issue 抛 KeyError、空确认人/理由或不属于该问题的 trace_ids 抛 ValueError；成功会 append 到原对象 confirmations，不是纯函数。`unresolved_issues` 和 `is_ready_for_computation` 为属性。

**需适配**：在候选副本上确认，再精确同步候选 DetectionReport。配对入口只有 workbook/tolerance，不接收人工 LayoutReport、映射或单表选择；其内部重新识别工作簿。首版仅在内部识别与用户确认的版面/来源一致时使用；不一致则报告“不支持当前映射的配对”，保留查看和原始分支，不宣称 corrected 分支已可计算。若真实数据要求进一步接入，提交独立的非冻结适配方案评审。

返回载体 `PairingReport(formula_flags, classifications, differences, issues, unrecognized_columns=(), tolerance=0.01, confirmations=factory)`；`PairingConfirmation(issue_id, confirmed_by, confirmed_at, rationale, trace_ids)`。现有确认不等于自动接受所有公式派生值。

## 5. 单位与正式 CBE

```python
canonical_unit(unit) -> str
convert_concentration(value, ion, from_unit, to_unit) -> float
convert_dataframe(df, units_map, to_unit) -> pd.DataFrame

verify_meq_consistency(source_df, units_map, df_meq, *,
                       trace_table=MISSING, detection_report=MISSING)
    -> ConsistencyReport
compute_cbe_verified(source_df, units_map, df_meq, thresholds=None, *,
                     trace_table=MISSING, detection_report=MISSING,
                     **cbe_kwargs) -> VerifiedCBEResult
VerifiedCBEResult(cbe, verification)
VerifiedCBEResult.explain(self, sample_id) -> dict
VerifiedCBEResult.explain_with_trace(self, sample_id, trace_table) -> dict
```

| 类别 | 已核实异常 / 行为 |
|---|---|
| `core.units` | `UnitError` 及子类 `UnknownUnitError、MissingIonError、NonFiniteValueError、MissingColumnError`；离子身份错误也可能传播常数模块异常。支持 mg/L、mmol/L、meq/L；不能把未知单位当 mg/L。 |
| 正式验证 / CBE | `MissingContextError、UnconfirmedIssueError、TraceCoverageError、VerificationInputError、MeqConsistencyError`，均属 `ConsistencyError`；底层 CBEInputError / UnitError / UnknownIonError 在计算阶段被包装为 ConsistencyError。 |
| explain | 样品不存在可有 pandas KeyError；重复来源可抛 DuplicateSampleError；不凭显示页补造追溯。 |

可直接调用正式入口，但需 service 组装同一来源的浓度/单位/meq/追溯/问题报告。禁止 UI/service 引用 `unsafe_` 入口或直接调用 `core.cbe.compute_cbe`；后者现存是历史计算内核，只允许冻结受控入口内部使用。浓度为缺失时不填零；CBE 数值“不合格”与调用被门禁阻断是不同结果。

## 6. 只读 QC 与诊断

```python
run_quality_checks(data, *, input_file_sha256, units_map, water_types,
                   cbe_result=None, cleaning_result=None, trace_table=None,
                   detection_report=None, pairing_report=None, config=None,
                   report_cleaning_record_details=False) -> QualityReport
run_diagnostics(quality_report) -> DiagnosticReport
QualityReport.to_dict(self) -> dict
QualityReport.from_dict(payload) -> QualityReport
DiagnosticReport.to_dict(self) -> dict
DiagnosticReport.from_dict(payload) -> DiagnosticReport
```

QC 入口数据类型不合要求抛 TypeError、文件 SHA 不合法抛 ValueError；config 阈值非法抛 ValueError。诊断只收 QualityReport，无 config；输入类型/字段不符抛 TypeError 或 ValueError。from_dict 字段不完整等可能有 KeyError/TypeError/ValueError，service 须转换为“快照格式不兼容”，不得吞错。

```python
QualityControlConfig(ph_error_low=0.0, ph_warning_low=5.0,
                     ph_warning_high=10.0, ph_error_high=14.0,
                     tds_ratio_low=1.0, tds_ratio_high=1.2,
                     tds_ec_reference_low=0.55, tds_ec_reference_high=0.75,
                     tds_ec_warning_low=0.5, tds_ec_warning_high=0.8,
                     ec_cation_ratio_low=0.9, ec_cation_ratio_high=1.1,
                     ec_high_info_threshold=5000.0,
                     mad_z_threshold=3.5, mad_min_samples=8)
QualityReport(run_id, input_file_sha256, findings, thresholds, rule_catalog,
              generated_at, known_limitations=KNOWN_LIMITATIONS)
DiagnosticReport(run_id, source_quality_run_id, input_file_sha256,
                 diagnostic_rule_version, findings, generated_at)
```

这里 KNOWN_LIMITATIONS 是源码默认元组的简称，完整文字在原始 inspect 输出中，非新参数。报告 run_id 保留原值，不用 audit_run_id 覆盖。QC finding 身份未独立纳入 sheet，service 必须附 report/batch/sheet/object 上下文引用；不改原 ID。

## 7. Stage 3C 审计公开接口

```python
AuditStore(path, *, busy_timeout_ms=5000)
AuditAdapter(store, audit_run_id, *, actor, project_id=None, batch_id=None)
```

AuditStore 方法均无返回注解；以下类型按源码 return 确认：

| 真实方法签名（省略 self） | 返回 | 重要约束 / 异常 |
|---|---|---|
| `start_run(*, actor, project_id=None, batch_id=None)` | str audit_run_id | 自动 UUID；没有 object_id/sample_ids 参数。 |
| `end_run(audit_run_id, *, status, details=None)` | StoredAuditEvent | 最终 success/failed/blocked；重复结束拒绝。 |
| `append_event(event)` / `append_events(events)` | StoredAuditEvent / tuple | 原子事件组；AuditValidationError、DuplicateAuditEventError、AuditWriteError、AuditIntegrityError。 |
| `get_event(event_id)` | StoredAuditEvent | AuditEventNotFound、AuditQueryError、AuditIntegrityError。 |
| `query_events(**filters)` | tuple[StoredAuditEvent, ...] | 实际 filters 仅 project_id、batch_id、sample_id、event_type、start_time、end_time、audit_run_id、actor、limit；object_id 会 TypeError。查询前全链校验。 |
| `verify_audit_chain()` | AuditVerificationResult | valid=False 是验证失败结果；SQLite 失败为 AuditQueryError。 |
| `create_checkpoint(path, *, full_export_path=None)` | AuditCheckpoint | AuditIntegrityError、AuditCheckpointError；后者保留 original_error/recovery_error/state_uncertain。 |
| `read_checkpoint(path)` / `verify_checkpoint(path, *, full_export_path=None)` | AuditCheckpoint / CheckpointVerificationResult | AuditQueryError、AuditIntegrityError、AuditValidationError；验证还返回 matched/stale/tail_truncated/uncommitted_checkpoint 等状态。 |
| `export_full_audit(path)` / `export_audit_excerpt(path, *, filters)` | FullAuditExportResult / AuditExcerptResult | AuditWriteError、AuditIntegrityError、AuditValidationError，以及未包装的文件/参数错误；摘录不是完整链。 |
| `get_audit_summary(*, filters=None, checkpoint_path=None)` | dict | 同 filters 限制和完整性校验。 |
| `backup(path)` | Path | 目标须不存在；AuditValidationError、AuditIntegrityError，未包装的 sqlite/OSError 可能传播。 |
| `verify_full_export(path)`（模块函数） | AuditVerificationResult | AuditIntegrityError；不接受 partial 摘录当完整链。 |

AuditAdapter 方法均无返回注解；类型与副作用按源码核对：

| 真实方法签名（省略 self） | 返回 / 用途 | 适配要求 |
|---|---|---|
| `record(event_type, *, status='success', parent_event_id=None, details=None, **fields)` | StoredAuditEvent | 可显式填当前对象/样品；不累积历史样品。用于 service 外层完整上下文事件。 |
| `operation(function, *, started_type, completed_type, metadata=None, blocked_exceptions=(), failed_type='operation_failed', started_details=None, failure_metadata=None, project_id=UNSET, batch_id=UNSET, sample_ids=())` | function 的实际返回 | 开始事件未提供 object_id 参数；失败/结束审计不回滚业务副作用，不能直接满足应用发布事务。 |
| `import_workbook(path)` | WorkbookRecord | 导入审计，不负责项目副本/文件发布。 |
| `register_batch(*, batch_id, file_sha256, sample_ids=())` | StoredAuditEvent | 将 adapter.batch_id 改为当前 batch；不跨批继承样品。 |
| `layout_and_mapping(sheet)` / `build_traces(workbook, sheet, layout)` | (LayoutReport, ColumnMappingReport) / TraceTable | 横向组合且不接受人工 mapping 参数；service 应用公开原语另作显式包装。 |
| `clean(traces, **kwargs)` | CleaningResult | detection_report 非 None 即 AuditValidationError；结果后还记录实际单位确认。 |
| `record_bdl(cleaning_result)` | tuple[StoredAuditEvent, ...]，按源码 | 无 BDL 时仍记录 record_count=0 的 summary，不生成 detail；summary/detail 同组原子追加，批次查询语义保留。 |
| `record_external_confirmation(confirmation)` | StoredAuditEvent | 只接受真实已确认状态，不能借记录伪造确认。 |
| `resolve_duplicates(trace_table, resolutions, *, detection_report=None)` | TraceTable | 拒绝写 DetectionReport；不能替代跨来源候选同步。 |
| `confirm_pairing_issue(pairing_report, issue_id, *, confirmed_by, rationale, trace_ids=())` | PairingConfirmation | AuditValidationError 或业务 KeyError/ValueError；会修改传入配对对象。 |
| `record_cleaning_confirmations(cleaning_result)` | list[StoredAuditEvent] | 仅观察实际单位确认，不操作门禁。 |
| `pair(workbook, *, sample_ids=None)` | PairingReport | 开始事件只用显式样品；完成从报告取实际样品。 |
| `compute_cbe(source, units, meq, *, trace_table, detection_report, **kwargs)` | VerifiedCBEResult | 内部调用 compute_cbe_verified；门禁异常继续阻断。 |
| `quality_checks(data, *, sample_ids=None, **kwargs)` / `diagnostics(quality_report, *, sample_ids=None)` | QualityReport / DiagnosticReport | 只读；不改上游对象或门禁。 |
| `export_result(exporter, path)` | exporter 的返回值，按源码 | 没有内置结果导出器；文件已生成而结束审计失败时必须由 service 隔离。 |

所有 adapter 业务包装可能抛 `AuditCommitAfterSuccessError(audit_error)` 或 `AuditCommitAfterFailureError(business_error, audit_error)`；不允许转换成普通成功。record/构造还可有 AuditValidationError、AuditWriteError 等存储异常。

模型候选构造签名：

```python
AuditEvent(*, audit_run_id, event_type, actor, action, status,
           event_id=factory, timestamp=factory, project_id=None, batch_id=None,
           sample_ids=(), object_type=None, object_id=None, parent_event_id=None,
           input_hashes=factory, output_hashes=factory, software_version=None,
           rule_versions=factory, quality_report_run_id=None,
           diagnostic_report_run_id=None, details=factory, error=None)
StoredAuditEvent(event, sequence, previous_event_hash, event_hash)
```

service 不直接构造 StoredAuditEvent，也不提供 sequence/previous_event_hash/event_hash。事件类型是冻结白名单，不能新增 `confirmation_revoked` 等名称：未来撤销用已有 manual_confirmation_started/recorded＋details 子类型明确表达，不篡改旧确认。事件字段有深度、字节和敏感内容约束，不能写整个 DataFrame 或完整单元格原文到 details。

## 8. 缺失能力及待验证事项

| 能力 | 当前事实 | 非冻结设计方向 |
|---|---|---|
| 项目持久化、流程状态、命令幂等、失效传播 | 缺失 | application 新模块；最简四步发布协议。 |
| 全流程统一完整事件上下文 | 专用包装不全面 | application 的审计外观通过 AuditAdapter.record 显式写入；不改 3C。 |
| 人工列映射、异常行排除的全链传递 | 部分原语存在，无统一契约；配对不接映射 | 明确 effective mapping/row set；限制不兼容的 corrected 配对，不伪称可用。 |
| 人工数值修正/撤销、所有确认类型撤销 | 无统一公开接口 | 最后一批独立覆盖层＋重建候选报告；若正式门禁无法接受合法覆盖则停止评审，不直接改 trace 冒充原值。 |
| 对象筛选、UI 分页、最小结果导出 | 无完整现成入口 | 经验证事件内过滤、只读 DTO 和最小导出；大型导出归 Stage 5。 |
| Python 3.14.x Windows 交付环境 | 当前批次目标；实际小版本以 Stage 4 基线为准 | 只报告真实测试过的 3.14.x，不推定其他小版本或 3.12/3.13 兼容。 |
| Streamlit 单元格选择 | 本机 1.58.0 签名/文档存在 single-cell；浏览器尚未验证 | 先做原型；退路为选中行＋下拉选列。 |
| 皇甫川真实表头和样例行 | 尚未收到 | 按测试计划逐项核对，不用合成夹具代替真实验收。 |

以上是设计轮次对冻结上游的盘点；本轮新增 ProjectService 项目创建/打开、原件副本登记、只读视图、审计查询和独立基线。实际签名/限制见批次实施报告，Excel解析/导入页/人工映射尚未接入。
## 本轮批次1实际实施登记（2026-11-26）

实际公开服务（源码 inspect，运行目标3.14.6）：

- `check_mapping(self, batch_id, settings, column_fields, decisions)`
- `confirm_mapping(self, batch_id, settings, column_fields, decisions, *, command_id, expected_revision)`
- `create_project(path, *, actor, command_id)`
- `get_cell_details(self, batch_id, row, column)`
- `get_import_options()`
- `get_import_view(self, batch_id)`
- `get_project_view(self)`
- `list_source_sheets(self, batch_id)`
- `open_project(path, *, actor)`
- `parse_source(self, batch_id, sheet_name, *, command_id, expected_revision)`
- `preview_mapping(self, batch_id, settings, *, column_fields=None)`
- `query_audit(self, *, batch_id=None, sample_id=None, object_id=None)`
- `register_source(self, source_path, *, command_id, expected_revision, batch_id=None)`

新增 `application/importing.py` 只读组合冻结 read_workbook/detect_layout/map_headers/IONS。`parse_source`、`confirm_mapping` 返回 CommandResult；只读预览返回分离的dict/tuple，ProjectView为分离状态。候选参数错误为ValidationError，版本过期为StaleRevisionError；审计/切换失败为PublicationError并锁写。不存在清洗/配对/CBE/QC/诊断服务入口。

`.xls` 的公式与合并为未知，不伪称没有。坐标引用不是正式TraceTable；正式追溯/门禁属于后续批次。审计事件使用显式AuditAdapter.record白名单，不改Stage3C。原始数据、参考列和被排除行完整保留。
