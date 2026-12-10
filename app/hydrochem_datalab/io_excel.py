"""Excel 原始数据读取（阶段2a）。

设计原则
--------
* **只读**：以只读方式打开文件，绝不写回；文件内容与 mtime 不变。
* **原样保留**：每个单元格同时保留原始值、字符串形式、数据类型、公式与缓存值；
  不做任何清洗（不去空格、不解析 BDL、不做单位换算、不把空值填 0）。
* **位置可追溯**：行号 1 起、列号 1 起、列字母与单元格地址（如 ``F7``）全部保留。
* 读取结果与后续解析结果分离：本模块只产出 :class:`WorkbookRecord`。

支持格式
--------
* ``.xlsx`` / ``.xlsm``：openpyxl，可读公式与缓存值（两组工作簿分别加载）。
* ``.xls``：xlrd（可选依赖）。xlrd 2.x 只读 .xls，不提供公式，故
  ``formulas_available`` 为 False，公式字段为 None。
* 其它扩展名、缺文件、坏文件、引擎缺失 → 明确异常，不伪装成功。

已知限制
--------
openpyxl 不保留单元格的显示格式文本（如自定义数字格式），``raw_text`` 是原始值的
字符串形式（文本单元格保留其前后空格），不是 Excel 的显示文本。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional, Sequence

__all__ = [
    "SUPPORTED_EXTENSIONS",
    "ExcelReadError",
    "MissingExcelFileError",
    "UnsupportedExcelFormatError",
    "CorruptExcelError",
    "EngineUnavailableError",
    "CellRecord",
    "SheetRecord",
    "WorkbookRecord",
    "sha256_of_file",
    "read_workbook",
    "column_letter",
    "cell_address",
]

SUPPORTED_EXTENSIONS = (".xlsx", ".xlsm", ".xls")


class ExcelReadError(Exception):
    """Excel 读取相关错误的基类。"""


class MissingExcelFileError(ExcelReadError):
    """文件不存在或不是文件。"""


class UnsupportedExcelFormatError(ExcelReadError):
    """扩展名不在支持列表。"""


class CorruptExcelError(ExcelReadError):
    """文件存在但无法解析（损坏 / 伪装扩展名 / 加密等）。"""


class EngineUnavailableError(ExcelReadError):
    """缺少读取该格式所需的第三方库（例如 .xls 需要 xlrd）。"""


# =====================================================================
# 工具
# =====================================================================
def sha256_of_file(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    """流式计算文件 SHA256（用于确认原始文件身份，不读入内存）。"""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def column_letter(column: int) -> str:
    """1 → A，27 → AA。"""
    if column < 1:
        raise ValueError(f"列号从 1 开始，收到 {column}")
    letters = []
    value = column
    while value:
        value, remainder = divmod(value - 1, 26)
        letters.append(chr(ord("A") + remainder))
    return "".join(reversed(letters))


def cell_address(row: int, column: int) -> str:
    """(7, 6) → ``"F7"``。"""
    return f"{column_letter(column)}{row}"


@dataclass(frozen=True)
class CellRecord:
    """一个原始单元格（只读快照）。"""

    sheet: str
    row: int
    column: int
    letter: str
    address: str
    raw_text: str
    value: Any
    data_type: str
    is_formula: bool
    formula: Optional[str]
    cached_value: Any
    number_format: Optional[str] = None
    is_merged: bool = False
    merged_anchor: Optional[str] = None

    @property
    def is_blank(self) -> bool:
        return self.data_type == "blank" or (self.value is None and not self.raw_text)

    def numeric_value(self) -> Optional[float]:
        """仅当单元格本身是数值时返回 float；不做字符串解析（解析在 trace/清洗层）。"""
        if self.data_type == "n" and isinstance(self.value, (int, float)):
            return float(self.value)
        return None


@dataclass
class SheetRecord:
    """一张工作表的原始网格（1 起索引）。"""

    name: str
    index: int
    max_row: int
    max_column: int
    grid: list[list[Optional[CellRecord]]]
    merged_ranges: tuple[dict, ...] = ()
    formulas: dict = field(default_factory=dict)
    engine: str = ""
    formulas_available: bool = True

    # ---- 基础访问 ----
    @property
    def is_empty(self) -> bool:
        return self.max_row == 0 or self.max_column == 0

    def cell(self, row: int, column: int) -> Optional[CellRecord]:
        if row < 1 or column < 1 or row > self.max_row or column > self.max_column:
            return None
        return self.grid[row - 1][column - 1]

    def row_texts(self, row: int, *, column_from: int = 1, column_to: Optional[int] = None) -> list[str]:
        """该行从 column_from 到 column_to 的原始文本（空单元格为 ""）。"""
        if row < 1 or row > self.max_row:
            return []
        stop = self.max_column if column_to is None else min(column_to, self.max_column)
        texts = []
        for column in range(column_from, stop + 1):
            record = self.cell(row, column)
            texts.append("" if record is None else record.raw_text)
        return texts

    def row_values(self, row: int, *, column_from: int = 1, column_to: Optional[int] = None) -> list[Any]:
        if row < 1 or row > self.max_row:
            return []
        stop = self.max_column if column_to is None else min(column_to, self.max_column)
        values = []
        for column in range(column_from, stop + 1):
            record = self.cell(row, column)
            values.append(None if record is None else record.value)
        return values

    def is_row_blank(self, row: int) -> bool:
        return all(
            record is None or record.is_blank
            for record in (self.grid[row - 1] if 1 <= row <= self.max_row else [])
        )

    def iter_rows(self) -> Iterator[list[Optional[CellRecord]]]:
        yield from self.grid

    def expanded_grid(self) -> list[list[Optional[CellRecord]]]:
        """把合并单元格按"左上角值填充"后的派生网格（不修改原始 grid）。

        跨列合并的表头（如"阳离子"横跨 4 列）在识别时按每列都可读到该值处理。
        """
        if not self.merged_ranges:
            return self.grid
        expanded = [list(row) for row in self.grid]
        for merged in self.merged_ranges:
            min_row, max_row = merged["min_row"], merged["max_row"]
            min_col, max_col = merged["min_col"], merged["max_col"]
            anchor = self.cell(min_row, min_col)
            if anchor is None:
                continue
            for row in range(min_row, min(max_row, self.max_row) + 1):
                for column in range(min_col, min(max_col, self.max_column) + 1):
                    if row == min_row and column == min_col:
                        continue
                    expanded[row - 1][column - 1] = CellRecord(
                        sheet=anchor.sheet,
                        row=row,
                        column=column,
                        letter=column_letter(column),
                        address=cell_address(row, column),
                        raw_text=anchor.raw_text,
                        value=anchor.value,
                        data_type=anchor.data_type,
                        is_formula=False,
                        formula=None,
                        cached_value=anchor.cached_value,
                        number_format=anchor.number_format,
                        is_merged=True,
                        merged_anchor=anchor.address,
                    )
        return expanded


@dataclass(frozen=True)
class WorkbookRecord:
    """一个工作簿的只读快照 + 文件身份信息。"""

    path: Path
    filename: str
    extension: str
    file_size: int
    sha256: str
    engine: str
    read_at: str
    sheets: tuple[SheetRecord, ...]
    file_mtime_ns: int

    @property
    def sheet_names(self) -> tuple[str, ...]:
        return tuple(sheet.name for sheet in self.sheets)

    @property
    def is_empty(self) -> bool:
        return len(self.sheets) == 0 or all(sheet.is_empty for sheet in self.sheets)

    def sheet(self, name: str) -> SheetRecord:
        """按名称精确查找；找不到抛 :class:`ExcelReadError`（不做模糊匹配）。"""
        for sheet in self.sheets:
            if sheet.name == name:
                return sheet
        raise ExcelReadError(
            f"工作簿中没有名为 {name!r} 的工作表；现有：{list(self.sheet_names)}"
        )

    def find_sheet(self, name: str) -> SheetRecord:
        """大小写不敏感查找；若出现多个同义名，报错而不是随便选一个。"""
        matches = [sheet for sheet in self.sheets if sheet.name.strip().lower() == name.strip().lower()]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise ExcelReadError(f"工作簿中没有名称为 {name!r} 的工作表")
        raise ExcelReadError(
            f"工作簿中存在多个仅大小写/空格不同的同名工作表 {[s.name for s in matches]}，"
            "无法确定使用哪一个"
        )

    def to_dict(self) -> dict:
        """不含逐单元格网格的元信息（供报告/日志使用）。"""
        return {
            "path": str(self.path),
            "filename": self.filename,
            "extension": self.extension,
            "file_size": self.file_size,
            "sha256": self.sha256,
            "engine": self.engine,
            "read_at": self.read_at,
            "file_mtime_ns": self.file_mtime_ns,
            "sheets": [
                {
                    "name": sheet.name,
                    "index": sheet.index,
                    "max_row": sheet.max_row,
                    "max_column": sheet.max_column,
                    "merged_ranges": list(sheet.merged_ranges),
                    "formulas": dict(sheet.formulas),
                    "formulas_available": sheet.formulas_available,
                }
                for sheet in self.sheets
            ],
        }


# =====================================================================
# 读取实现
# =====================================================================
def read_workbook(path: str | Path, *, engine: Optional[str] = None) -> WorkbookRecord:
    """读取 Excel 为 :class:`WorkbookRecord`（只读，不修改文件）。

    Parameters
    ----------
    path : str | Path
    engine : str | None
        强制指定引擎（``"openpyxl"`` / ``"xlrd"``）；默认按扩展名选择。

    Raises
    ------
    MissingExcelFileError, UnsupportedExcelFormatError, CorruptExcelError,
    EngineUnavailableError
    """
    file_path = Path(path)
    if not file_path.exists():
        raise MissingExcelFileError(f"文件不存在：{file_path}")
    if not file_path.is_file():
        raise MissingExcelFileError(f"不是文件：{file_path}")

    extension = file_path.suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise UnsupportedExcelFormatError(
            f"不支持的扩展名 {extension!r}；只支持 {list(SUPPORTED_EXTENSIONS)}"
        )

    chosen = engine or ("xlrd" if extension == ".xls" else "openpyxl")
    if extension == ".xls" and chosen != "xlrd":
        raise UnsupportedExcelFormatError(
            f".xls 只能用 xlrd 读取（收到 engine={chosen!r}）；请安装 xlrd 或另存为 .xlsx"
        )
    if extension in (".xlsx", ".xlsm") and chosen != "openpyxl":
        raise UnsupportedExcelFormatError(
            f"{extension} 只能用 openpyxl 读取（收到 engine={chosen!r}）"
        )

    stat = file_path.stat()
    digest = sha256_of_file(file_path)
    read_at = datetime.now().astimezone().isoformat(timespec="seconds")

    if chosen == "openpyxl":
        sheets = _read_with_openpyxl(file_path)
    else:
        sheets = _read_with_xlrd(file_path)

    return WorkbookRecord(
        path=file_path.resolve(),
        filename=file_path.name,
        extension=extension,
        file_size=stat.st_size,
        sha256=digest,
        engine=chosen,
        read_at=read_at,
        sheets=tuple(sheets),
        file_mtime_ns=stat.st_mtime_ns,
    )


def _read_with_openpyxl(path: Path) -> list[SheetRecord]:
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover - 依赖缺失时
        raise EngineUnavailableError("读取 .xlsx 需要 openpyxl，请先安装") from exc

    try:
        wb_formula = openpyxl.load_workbook(filename=str(path), data_only=False, read_only=False)
        wb_cached = openpyxl.load_workbook(filename=str(path), data_only=True, read_only=False)
    except Exception as exc:  # openpyxl 的异常类型较多，统一转成明确错误
        raise CorruptExcelError(
            f"无法读取工作簿 {path.name}：{exc}。"
            "如果是旧版 .xls 伪装成 .xlsx，或文件加密/损坏，请先另存为 .xlsx"
        ) from exc

    sheets: list[SheetRecord] = []
    for index, name in enumerate(wb_formula.sheetnames):
        ws = wb_formula[name]
        ws_cached = wb_cached[name] if name in wb_cached.sheetnames else None
        grid, max_row, max_col, formulas = _build_openpyxl_grid(ws, ws_cached, name)
        merged = tuple(
            {
                "min_row": rng.min_row,
                "max_row": rng.max_row,
                "min_col": rng.min_col,
                "max_col": rng.max_col,
                "address": str(rng),
            }
            for rng in ws.merged_cells.ranges
        )
        sheets.append(
            SheetRecord(
                name=name,
                index=index,
                max_row=max_row,
                max_column=max_col,
                grid=grid,
                merged_ranges=merged,
                formulas=formulas,
                engine="openpyxl",
                formulas_available=True,
            )
        )
    wb_formula.close()
    wb_cached.close()
    return sheets


def _build_openpyxl_grid(ws, ws_cached, sheet_name: str):
    max_row = ws.max_row or 0
    max_col = ws.max_column or 0
    if max_row == 0 or max_col == 0:
        return [], 0, 0, {}

    grid: list[list[Optional[CellRecord]]] = [
        [None] * max_col for _ in range(max_row)
    ]
    formulas: dict = {}
    last_non_empty_row = 0
    last_non_empty_col = 0

    for row in ws.iter_rows(min_row=1, max_row=max_row, min_col=1, max_col=max_col):
        for cell in row:
            cached_value = None
            if ws_cached is not None:
                cached_value = ws_cached.cell(row=cell.row, column=cell.column).value
            is_formula = cell.data_type == "f"
            raw_text = "" if cell.value is None else str(cell.value)
            record = CellRecord(
                sheet=sheet_name,
                row=cell.row,
                column=cell.column,
                letter=column_letter(cell.column),
                address=cell.coordinate,
                raw_text=raw_text,
                value=cell.value,
                data_type=cell.data_type if cell.value is not None else "blank",
                is_formula=is_formula,
                formula=cell.value if is_formula else None,
                cached_value=cached_value,
                number_format=cell.number_format,
            )
            if is_formula:
                formulas[cell.coordinate] = str(cell.value)
            grid[cell.row - 1][cell.column - 1] = record
            if not record.is_blank:
                last_non_empty_row = max(last_non_empty_row, cell.row)
                last_non_empty_col = max(last_non_empty_col, cell.column)

    # 裁掉纯空白的尾部行列（保留原始坐标，不重排）
    grid = [row[:last_non_empty_col] for row in grid[:last_non_empty_row]]
    return grid, last_non_empty_row, last_non_empty_col, formulas


def _read_with_xlrd(path: Path) -> list[SheetRecord]:
    try:
        import xlrd
    except ImportError as exc:
        raise EngineUnavailableError(
            "读取 .xls 需要 xlrd（pip install xlrd）；"
            "也可以先在 Excel/WPS 中另存为 .xlsx 再读取"
        ) from exc

    try:
        book = xlrd.open_workbook(filename=str(path), on_demand=True)
    except Exception as exc:
        raise CorruptExcelError(f"无法读取 .xls 文件 {path.name}：{exc}") from exc

    sheets: list[SheetRecord] = []
    try:
        for index, name in enumerate(book.sheet_names()):
            ws = book.sheet_by_name(name)
            n_rows, n_cols = ws.nrows, ws.ncols
            grid: list[list[Optional[CellRecord]]] = [[None] * n_cols for _ in range(n_rows)]
            for r in range(n_rows):
                for c in range(n_cols):
                    ctype = ws.cell_type(r, c)
                    value = ws.cell_value(r, c)
                    data_type = "blank"
                    if ctype == xlrd.XL_CELL_NUMBER:
                        data_type = "n"
                    elif ctype == xlrd.XL_CELL_TEXT:
                        data_type = "s"
                    elif ctype == xlrd.XL_CELL_BOOLEAN:
                        data_type = "b"
                    elif ctype == xlrd.XL_CELL_DATE:
                        data_type = "d"
                        try:
                            value = xlrd.xldate_as_datetime(value, book.datemode)
                        except Exception:
                            pass
                    elif ctype == xlrd.XL_CELL_EMPTY:
                        data_type = "blank"
                    raw_text = "" if value in ("", None) and data_type == "blank" else str(value)
                    grid[r][c] = CellRecord(
                        sheet=name,
                        row=r + 1,
                        column=c + 1,
                        letter=column_letter(c + 1),
                        address=cell_address(r + 1, c + 1),
                        raw_text=raw_text,
                        value=None if data_type == "blank" else value,
                        data_type=data_type,
                        is_formula=False,  # xlrd 2.x 不提供公式
                        formula=None,
                        cached_value=None,
                        number_format=None,
                    )
            sheets.append(
                SheetRecord(
                    name=name,
                    index=index,
                    max_row=n_rows,
                    max_column=n_cols,
                    grid=grid,
                    merged_ranges=(),
                    formulas={},
                    engine="xlrd",
                    formulas_available=False,
                )
            )
    finally:
        book.release_resources()
    return sheets