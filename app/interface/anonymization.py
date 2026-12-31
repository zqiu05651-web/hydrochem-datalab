"""R10 匿名分享的共享判定规则（报告替换 / 预检 / 学术图件检查共用）。

短编号 = 1–3 位 ASCII 字母/数字（I/II/III/IV/V 罗马数字亦在此列）：
自由文本中仅整字段恰等于编号、或前面有样品/样点/编号/sample/
Sample ID 指代时才替换/判残留（指代后连串如样品A与B、编号1、2
一并处理）；计数、数值、分类与程序生成内容（III类、所测N项、
共2个样品）不参与。已生成的匿名名样品N不二次替换：单遍扫描，
且预检把规范匿名名样品N（无分隔符、无前导零）视为合法形态。
长编号（其余）保持全文子串替换/检查；项目名/批次名/操作人/地区/
对象ID/修订ID/路径即使很短也按长标识处理（long_map/long_ids），但
1–3 位 ASCII 短角色标识（如操作人 Li、项目名 a）只按词边界匹配，
不误伤 addEventListener/YaHei/Math/Ca 等模板词，预检亦排除
style/script 模板区；四位以上纯数字长编号在自由文本/元数据按数字
边界匹配，日期/坐标小数中的同串数字不误报，但 PDF 内容流拼接
文本按子串拦截（图例编号与相邻离子标签字形拼接、前接数字亦然；
日期只应出现在元数据/XMP，画进内容流的日期串 fail-closed 拦截，
刻度值恰含编号子串亦会误拒，属匿名 fail-closed 取舍）。
短纯数字角色标识（如操作人「1」）与图轴刻度/计数冲突：按数字
边界且排除纯刻度上下文（样品N 匿名名、量词计数、小数/百分数/
日期/序数不误伤，预检另豁免 SVG 纯数值文本节点即刻度标签），
语境残留（操作人 1）与非图区孤立数字单元格仍拦截。
已知限制（2026-12-29 Grok 六审实测，负责人裁决记录、不再改代码）：
(1) 操作人/项目名为「1」时真实匿名报告预检仍误报「标识残留: 1」，
来自两处固定模板——Gibbs 图刻度 10^1（hydrochem_insights.py，
豁免只覆盖纯数字 SVG 文本节点，带 ^ 的刻度不在其中）与报告头
meta viewport 的 initial-scale=1（report_generator.py）；去掉两处
后预检不再报 1。其他短数字同类：2 命中样品数、3 命中 10^3、
10 命中 10^1。此为误拦（fail-closed），不漏检；操作人取短纯数字
时匿名分享会被预检挡下，改用非纯数字操作人名即可绕开。
(2) 量词排除范围更宽：「操作人 1 处理完成」「项目1 样品正常」
「操作人-1」等自由文本中额外写出的残留既不替换也不拦截；
生成侧操作人字段本身直接替换为「—」，不依赖预检兜底，此项
只涉及自由文本残留。操作人残留若只以 SVG 纯数值节点形态出现
与刻度不可区分，预检同样不报。
(3) PDF 内容流子串拦截的误拒面：相邻小刻度拼接亦可凑成四位串
（如 Stiff 横轴刻度拼成 52025 命中编号 2025，两张 Stiff PDF 被拒、
整次 partial）；该组匿名图实测 9000 个四位数编号中 29 个（如
2020、5001）会触发此类误拒。属 fail-closed 取舍，宁可误拒不漏检
（此前「Stiff 轴刻度为 meq 小数字」的说法不完整，小刻度拼接后
同样形成四位串）。
(4) 短角色标识在非完整 HTML 片段上的预检范围收窄：如
<a href="Li">x</a> 上一版拦截、现版不拦截；应用下载入口传入的
是完整报告，完整报告的原有行为不受影响。
指代连串遇量词（样品1，2个样品）即停止，计数不被吞。图表脚注/
质量说明的裸编号列表（未绘制：C、D、最大偏差样品为 C）由预检
兜底拦截。
"""
from __future__ import annotations

import html as _html
import re
import urllib.parse as _url
import zlib
from html.parser import HTMLParser

_SHORT_RE = re.compile(r"[A-Za-z0-9]{1,3}\Z")
_PATH_RE = re.compile(
    r"(?:\\\\[^\s\"'<>]+|[A-Za-z]:\\[^\s\"'<>]+"
    r"|file://[^\s\"'<>]+"
    r"|/(?:home|Users|tmp|var|opt|mnt|root|private|etc)/[^\s\"'<>]*)")
_NUMERIC_RE = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?%?\Z")


def is_short_id(ident) -> bool:
    return bool(_SHORT_RE.fullmatch(str(ident or "")))


def anon_map(sample_ids) -> dict[str, str]:
    out: dict[str, str] = {}
    for i, sid in enumerate(sample_ids, start=1):
        sid = str(sid or "")
        if sid and sid not in out:
            out[sid] = f"样品{i}"
    return out


def _id_alternation(ids) -> str:
    return "|".join(re.escape(i) for i in
                    sorted((str(i) for i in ids if str(i)),
                           key=len, reverse=True))


#: 连串编号后接量词即计数（样品1，2个样品），连串在此停止。
_QUANTIFIERS = "个项类种份组批次名位处条例只瓶管套台样"
_CHAIN_STOP = r"(?![A-Za-z0-9]|\.[0-9]|\s*[" + _QUANTIFIERS + r"])"


def _short_digit_role_pattern(ids) -> str:
    """短纯数字角色标识（操作人「1」）匹配形态：数字边界 + 排除
    纯刻度/计数上下文——样品N 匿名名、编号/样点指代、量词计数
    （1个样品）、小数刻度（1.0）、百分数（+1%）、日期、序数
    （第1批）不误伤；语境独立出现（操作人 1）仍匹配。"""
    return (r"(?<![0-9A-Za-z.])(?<!\d[-/])(?<!样品)(?<!编号)"
            r"(?<!样点)(?<![-+第])(?:"
            + _id_alternation(ids)
            + r")(?![0-9A-Za-z]|\.[0-9]|[-/][0-9]|\s*[%％]"
            + r"|\s*[" + _QUANTIFIERS + r"])")


def _long_pattern(id_map, long_map) -> str | None:
    """长标识匹配形态：普通长标识子串；四位以上纯数字按数字边界
    （日期 2026-01-01、坐标 2026.5 中的同串不算）；1–3 位 ASCII
    短角色标识按词边界（Li 不中 Listener、a 不中 Ca），其中短纯
    数字角色标识另排除刻度/计数上下文（见上）。"""
    long_map = long_map or {}
    plain, digit, short_role, short_digit_role = [], [], [], []
    for ident in [i for i in id_map if not is_short_id(i)] \
            + list(long_map):
        ident = str(ident)
        if not ident or ident in plain + digit + short_role \
                + short_digit_role:
            continue
        if ident in long_map and is_short_id(ident):
            (short_digit_role if ident.isdigit()
             else short_role).append(ident)
        elif ident.isdigit():
            digit.append(ident)
        else:
            plain.append(ident)
    parts = []
    if plain:
        parts.append(r"(?:" + _id_alternation(plain) + r")")
    if digit:
        parts.append(r"(?<![0-9A-Za-z.])(?<!\d[-/])(?:"
                     + _id_alternation(digit)
                     + r")(?![0-9A-Za-z]|\.[0-9]|[-/][0-9])")
    if short_role:
        parts.append(r"(?<![A-Za-z0-9])(?:"
                     + _id_alternation(short_role)
                     + r")(?![A-Za-z0-9])")
    if short_digit_role:
        parts.append(_short_digit_role_pattern(short_digit_role))
    return "|".join(parts) if parts else None


def _combined_re(id_map, long_map):
    """单遍扫描正则：指代式（含连串） | 长标识 | 绝对路径。"""
    ids = list(id_map)
    parts = []
    if ids:
        id_alt = _id_alternation(ids)
        parts.append(
            r"(?P<ref>样品编号|样品|样点|编号"
            r"|(?i:sample[\s_]*id|sample))"
            r"(?P<sep>[\s:：#\"']*)"
            r"(?P<first>" + id_alt + r")"
            r"(?![A-Za-z0-9]|\.[0-9])"
            r"(?P<chain>(?:\s*(?:与|和|及|、|,|，|/|／|;|；)\s*(?:"
            + id_alt + r")" + _CHAIN_STOP + r")*)")
    long_pat = _long_pattern(id_map, long_map)
    if long_pat:
        parts.append(r"(?P<long>" + long_pat + r")")
    parts.append(r"(?P<path>" + _PATH_RE.pattern + r")")
    return re.compile("|".join(parts))


def replace_free_text(text, id_map, long_map=None) -> str:
    """自由文本匿名替换：短编号指代式/整字段，长标识与路径子串。"""
    text = str(text or "")
    long_map = dict(long_map or {})
    stripped = text.strip()
    if stripped in id_map:
        return text.replace(stripped, id_map[stripped], 1)
    if stripped in long_map:
        return text.replace(stripped, long_map[stripped], 1)
    if not id_map and not long_map:
        return _PATH_RE.sub("(路径已脱敏)", text)
    pattern = _combined_re(id_map, long_map)
    chain_re = re.compile(
        r"(\s*(?:与|和|及|、|,|，|/|／|;|；)\s*)("
        + _id_alternation(id_map) + r")" + _CHAIN_STOP) \
        if id_map else None

    def _repl(m: re.Match) -> str:
        groups = m.groupdict()
        if groups.get("path"):
            return "(路径已脱敏)"
        if groups.get("long"):
            ident = groups["long"]
            return id_map.get(ident, long_map.get(ident, ident))
        out = id_map[m.group("first")]
        if m.group("chain") and chain_re is not None:
            out += chain_re.sub(
                lambda c: c.group(1) + id_map[c.group(2)],
                m.group("chain"))
        return out

    return pattern.sub(_repl, text)


def replace_long_only(text, id_map, long_map=None) -> str:
    """程序生成/分类/数值字段：只替换长标识（短角色词边界、四位
    数字边界、其余子串），短样品编号原样保留。整字段恰为短纯数字
    角色标识（如操作人「1」）时按数值/分类值保留，不改成替换名
    （自由文本整字段走 replace_free_text，仍替换）。"""
    text = str(text or "")
    long_map = dict(long_map or {})
    stripped = text.strip()
    if stripped in long_map and is_short_id(stripped) \
            and stripped.isdigit():
        return text
    pat = _long_pattern(id_map, long_map)
    if not pat:
        return text
    return re.compile(pat).sub(
        lambda m: id_map.get(m.group(0),
                             long_map.get(m.group(0), m.group(0))), text)


def free_text_leaks(text, sample_ids, long_ids=()) -> list[str]:
    """处理后自由文本的残留判定（与 replace_free_text 共用规则）。

    规范匿名名样品N（样品紧贴无前导零数字）是合法形态，不报残留；
    其余指代式原编号、整字段原编号、长标识子串与绝对路径均报。
    """
    text = _url.unquote(_html.unescape(str(text or "")))
    id_map = anon_map(sample_ids)
    long_map = {str(i): "" for i in long_ids if str(i)}
    leaks: list[str] = []
    stripped = text.strip()
    if stripped in id_map and stripped != id_map[stripped]:
        leaks.append(stripped)
    if stripped in long_map:
        leaks.append(stripped)
    if not id_map and not long_map:
        return leaks + [m.group(0) for m in _PATH_RE.finditer(text)]
    pattern = _combined_re(id_map, long_map)
    chain_re = re.compile(
        r"\s*(?:与|和|及|、|,|，|/|／|;|；)\s*("
        + _id_alternation(id_map) + r")" + _CHAIN_STOP) \
        if id_map else None
    for m in pattern.finditer(text):
        groups = m.groupdict()
        if groups.get("path"):
            leaks.append(groups["path"])
        elif groups.get("long"):
            ident = groups["long"]
            if ident != id_map.get(ident):
                leaks.append(ident)
        else:
            first = m.group("first")
            # 规范匿名名样品N（N 为短数字）合法；长编号样品2026
            # 不是匿名名形态，是原编号残留。
            canonical = (
                m.group("ref") == "样品" and m.group("sep") == ""
                and first.isdigit() and first == str(int(first))
                and is_short_id(first))
            if not canonical and first != id_map.get(first):
                leaks.append(first)
            if m.group("chain") and chain_re is not None:
                for c in chain_re.finditer(m.group("chain")):
                    leaks.append(c.group(1))
    return leaks


_ID_FIELDS = {"sample_id", "样品编号", "Sample", "sample"}
# Only these containers index their entries by sample ID. Profile and
# measurement dictionaries are records even when a field equals an ID.
_SAMPLE_MAPS = {"per_sample", "by_sample", "results_by_sample", "sample_labels"}
_KEEP_FIELDS = {
    "status", "water_type", "water_body", "water_body_source",
    "tds_source", "ec_source", "pH_source", "rule_id",
    "verification_status", "basis_verification_state", "分级", "采用",
    "sw_type", "ai_type", "verdict", "database", "version",
    "ec_original_unit", "unit", "raw_unit", "level",
    "provenance_labels", "source_classification", "source_label",
    "label", "declared_nature", "independence", "ion", "标记",
    "复核状态", "reporting_basis", "standard", "summary", "exceeded",
    "软件 ΣC", "AI ΣC", "ΔΣC", "软件 ΣA", "AI ΣA", "ΔΣA",
    "软件 CBE%", "AI CBE%", "ΔCBE", "CBE极差", "一致率%",
    "计划/实际请求", "Calcite", "Dolomite", "Gypsum", "Halite",
    "qc_summary", "cbe_pass_rate_label", "grade", "bias_direction",
}


#: 自由文本字段：整字段恰等于编号时按整字段规则替换（与预检一致），
#: 即使该编号是纯数字（如 QC 说明恰「2」）；数值/分类数据字段恰
#: 「2」则保留。顶层字符串/列表项（AI 解读、声明行）key=None 同此。
_FREE_TEXT_KEYS = {
    "message", "text", "note", "notes", "detail", "reason",
    "description", "ai_diagnosis", "notice", "未采用原因", "结论",
    "异常值排除",
}


def scrub_obj(obj, id_map, long_map=None, key=None):
    """报告字段级匿名：编号字段精确、程序/分类/数值字段保短编号、
    自由文本指代式/整字段、长标识。gb14848 子树整体按程序生成。"""
    long_map = dict(long_map or {})
    if isinstance(obj, dict):
        out = {}
        indexed = key in _SAMPLE_MAPS or (
            key is None and bool(obj) and set(obj) <= set(id_map)
            and not any(isinstance(v, (dict, list)) for v in obj.values()))
        for k, v in obj.items():
            new_key = id_map.get(k, k) if indexed else k
            if new_key in out:
                raise ValueError("匿名样品键冲突，拒绝覆盖")
            child = "sample_record" if indexed else ("gb14848" if key == "gb14848" else k)
            out[new_key] = scrub_obj(v, id_map, long_map, child)
        return out
    if isinstance(obj, (list, tuple)):
        return [scrub_obj(v, id_map, long_map, key) for v in obj]
    if key in _ID_FIELDS and isinstance(obj, (str, int)) \
            and not isinstance(obj, bool):
        if str(obj) in id_map:
            return id_map[str(obj)]
        return replace_free_text(str(obj), id_map, long_map) \
            if isinstance(obj, str) else obj
    if isinstance(obj, str):
        if key in _KEEP_FIELDS or key == "gb14848":
            return replace_long_only(obj, id_map, long_map)
        if _NUMERIC_RE.fullmatch(obj.strip()):
            stripped = obj.strip()
            if (stripped in id_map or stripped in long_map) and (
                    key is None or key in _FREE_TEXT_KEYS):
                return replace_free_text(obj, id_map, long_map)
            return replace_long_only(obj, id_map, long_map)
        return replace_free_text(obj, id_map, long_map)
    return obj


# ------------------------------------------------------------ 报告预检

_CHART_LABEL_CLASSES = {"hc-piper-sample-label", "hc-cbe-sample-label",
                        "hc-chart-foot"}


class _ReportZones(HTMLParser):
    """完整报告分区收集：样品单元格 / 图标签悬停 / 处理后自由文本。

    CSS、HTML 属性（悬停 data-tip 与 title/alt/aria-label/meta
    content 等人类文本属性除外）与固定模板文本不进短编号检查；
    长标识与绝对路径由调用方整文扫描，短角色标识只扫可见文本/
    人类属性/注释（排除 style/script 模板区与标签名）。
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[dict] = []
        self.sample_cells: list[str] = []
        self.free_texts: list[str] = []
        self.chart_texts: list[str] = []
        self.tips: list[str] = []
        self.all_texts: list[str] = []
        # (文本, 是否在 SVG 内)：短纯数字角色标识的刻度豁免只限
        # SVG 纯数值文本节点，非图区孤立数字单元格仍判残留。
        self.all_text_contexts: list[tuple[str, bool]] = []
        self.attr_texts: list[str] = []
        self.comments: list[str] = []
        self.has_html = False
        self.has_marker = False
        self._tables: list[dict] = []

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        classes = set((attr.get("class") or "").split())
        if tag == "html":
            self.has_html = True
        if classes & ({"hc-sample-id", "hc-free-text"}
                      | _CHART_LABEL_CLASSES):
            self.has_marker = True
        if attr.get("data-tip"):
            self.tips.append(_html.unescape(attr["data-tip"]))
        for name in ("title", "alt", "aria-label"):
            if attr.get(name):
                self.attr_texts.append(_html.unescape(attr[name]))
        if tag == "meta" and attr.get("content"):
            self.attr_texts.append(_html.unescape(attr["content"]))
        frame = {"tag": tag, "classes": classes, "text": [],
                 "collect": bool(classes & ({"hc-sample-id", "hc-free-text"}
                                            | _CHART_LABEL_CLASSES))
                 or tag in ("th", "td")}
        self.stack.append(frame)
        if tag == "table":
            self._tables.append({"headers": [], "row": None,
                                 "in_thead": False})
        elif tag == "thead" and self._tables:
            self._tables[-1]["in_thead"] = True
        elif tag == "tr" and self._tables:
            self._tables[-1]["row"] = []

    def handle_endtag(self, tag):
        # 弹出到匹配标签（容忍 void 元素未闭合）
        idx = next((i for i in range(len(self.stack) - 1, -1, -1)
                    if self.stack[i]["tag"] == tag), None)
        if idx is None:
            return
        frames = self.stack[idx:]
        del self.stack[idx:]
        for frame in frames:
            text = "".join(frame["text"]).strip()
            classes = frame["classes"]
            if "hc-sample-id" in classes and text:
                self.sample_cells.append(text)
            if "hc-free-text" in classes and text:
                self.free_texts.append(text)
            if classes & _CHART_LABEL_CLASSES and text:
                self.chart_texts.append(text)
        if self._tables:
            table = self._tables[-1]
            if tag == "thead":
                table["in_thead"] = False
            elif tag in ("th", "td") and table["row"] is not None:
                text = "".join(frames[0]["text"]).strip() if frames else ""
                if tag == "th" and table["in_thead"]:
                    table["headers"].append(text)
                else:
                    table["row"].append(text)
            elif tag == "tr" and table["row"] is not None:
                headers, row = table["headers"], table["row"]
                for j, cell in enumerate(row):
                    if j < len(headers) and headers[j] in (
                            "样品编号", "样品", "Sample", "sample_id"):
                        if cell:
                            self.sample_cells.append(cell)
                table["row"] = None
            elif tag == "table":
                self._tables.pop()

    def handle_data(self, data):
        if any(f["tag"] in ("style", "script") for f in self.stack):
            return
        for frame in self.stack:
            if frame["collect"]:
                frame["text"].append(data)
        if data.strip():
            self.all_texts.append(data.strip())
            self.all_text_contexts.append(
                (data.strip(),
                 any(f["tag"] == "svg" for f in self.stack)))

    def handle_comment(self, data):
        if data.strip():
            self.comments.append(data.strip())


def _bare_list_leaks(text, short_ids, chart=False) -> list[str]:
    """图表脚注/质量说明裸编号列表兜底：已知引导语后的裸名单
    （未绘制…：C、D、超界样品…：C、不合格/警告样品…：C、D、
    最大偏差样品为 C）判残留；规范匿名名样品N 混排合法，计数
    （2个样品）与数值冒号（CBE：2）不误报。图表脚注另认冒号后
    两项以上裸名单。"""
    if not short_ids:
        return []
    id_alt = _id_alternation(short_ids)
    item = r"(?:样品[0-9]+|" + id_alt + r")"
    stop = r"(?![A-Za-z0-9]|\.[0-9]|\s*[" + _QUANTIFIERS + r"])"
    lst = item + stop + r"(?:\s*[、,，/／;；]\s*" + item + stop + r")*"
    patterns = [
        r"(?:未绘制|超界样品|不合格样品|警告样品)[^：:；]*[：:]\s*("
        + lst + r")",
        r"最大偏差样品为\s*(" + lst + r")",
    ]
    if chart:
        patterns.append(r"[：:]\s*(" + item + stop
                        + r"(?:\s*[、,，/／;；]\s*" + item + stop
                        + r")+)")
    leaks: list[str] = []
    for pat in patterns:
        for m in re.finditer(pat, text):
            for token in re.split(r"\s*[、,，/／;；]\s*", m.group(1)):
                token = token.strip().rstrip("…")
                if token in short_ids and token not in leaks:
                    leaks.append(token)
    return leaks


def share_precheck_text(text, identifiers, long_identifiers=()) -> list[str]:
    """分享前预检：短编号分区判定，长标识/绝对路径整文扫描（含转义）。

    identifiers 为样品编号（顺序即匿名序）；long_identifiers 为
    项目/批次/操作人/地区/对象/修订等长标识（1–3 位 ASCII 短角色
    标识按词边界且排除 style/script 模板区，短纯数字角色标识另
    排除刻度/计数上下文且豁免 SVG 纯数值刻度节点，四位以上纯
    数字按数字边界，其余整文子串）。完整报告只查样品编号单元格、
    图标签/悬停与处理后自由文本，不扫 CSS/固定模板；片段按自由
    文本判定。
    """
    body = str(text or "")
    decoded = _url.unquote(_html.unescape(body))
    sample_ids = [str(i) for i in identifiers or [] if str(i or "")]
    long_ids = [str(i) for i in long_identifiers or [] if str(i or "")]
    leaks: list[str] = []

    def add(kind, ident):
        entry = f"{kind}: {ident}"
        if entry not in leaks:
            leaks.append(entry)

    zones = _ReportZones()
    try:
        zones.feed(body)
        zones.close()
    except Exception:
        zones = None
    full_doc = zones is not None and (zones.has_html or zones.has_marker)

    # 长标识整文扫描（含 HTML 转义形态）；短角色标识只扫可见文本/
    # 人类属性/注释/悬停并按词边界，完整文档外按片段全文词边界。
    seen: set[str] = set()
    for ident in [i for i in sample_ids if not is_short_id(i)] + long_ids:
        if ident in seen:
            continue
        seen.add(ident)
        if ident in long_ids and is_short_id(ident):
            if ident.isdigit():
                pat = re.compile(_short_digit_role_pattern([ident]))
            else:
                pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(ident)
                                 + r"(?![A-Za-z0-9])")
            if zones is not None and (full_doc
                                      or zones.all_text_contexts
                                      or zones.attr_texts
                                      or zones.comments
                                      or zones.tips):
                # 可见文本/人类属性/注释/悬停逐片检查（排除
                # style/script 模板区）；短纯数字角色标识豁免
                # SVG 纯数值刻度节点，非图区孤立数字仍拦截。
                pieces = [text for text, in_svg
                          in zones.all_text_contexts
                          if not (ident.isdigit() and in_svg
                                  and _NUMERIC_RE.fullmatch(text))]
                haystacks = (pieces + zones.attr_texts
                             + zones.comments
                             + [re.sub(r"<[^>]+>", " ", t)
                                for t in zones.tips])
                hit = any(pat.search(_url.unquote(h)) for h in haystacks)
            else:
                hit = bool(pat.search(decoded))
            if hit:
                add("标识残留", ident)
        elif ident.isdigit():
            pat = re.compile(r"(?<![0-9A-Za-z.])(?<!\d[-/])"
                             + re.escape(ident)
                             + r"(?![0-9A-Za-z]|\.[0-9]|[-/][0-9])")
            if pat.search(body) or pat.search(decoded):
                add("标识残留", ident)
        elif ident in body or ident in decoded \
                or _html.escape(ident, quote=True) in body:
            add("标识残留", ident)
        elif zones is not None:
            joined = "".join(zones.sample_cells) + "".join(zones.all_texts)
            if ident in joined or ident in "".join(zones.free_texts):
                add("标识残留", ident)
    for m in _PATH_RE.finditer(decoded):
        add("绝对路径残留", m.group(0))

    short_ids = [i for i in sample_ids if is_short_id(i)]
    if not short_ids:
        return leaks
    if full_doc:
        for cell in zones.sample_cells:
            if cell in short_ids:
                add("标识残留", cell)
            for ident in free_text_leaks(cell, sample_ids):
                if ident in short_ids:
                    add("标识残留", ident)
        for free in zones.free_texts:
            for ident in free_text_leaks(free, sample_ids) \
                    + _bare_list_leaks(free, short_ids):
                if ident in short_ids:
                    add("标识残留", ident)
        for chart_text in zones.chart_texts:
            for ident in free_text_leaks(chart_text, sample_ids) \
                    + _bare_list_leaks(chart_text, short_ids, chart=True):
                if ident in short_ids:
                    add("标识残留", ident)
        for tip in zones.tips:
            tip_text = re.sub(r"<[^>]+>", " ", tip)
            for ident in free_text_leaks(tip_text, sample_ids):
                if ident in short_ids:
                    add("标识残留", ident)
            bold = re.search(r"<b>(.*?)</b>", tip, re.S)
            if bold and _html.unescape(bold.group(1)).strip() in short_ids:
                add("标识残留", _html.unescape(bold.group(1)).strip())
    else:
        # 片段：自由文本指代式/整字段/裸名单 + 单元格整格
        for ident in free_text_leaks(decoded, sample_ids) \
                + _bare_list_leaks(decoded, short_ids):
            if ident in short_ids:
                add("标识残留", ident)
        if zones is not None:
            for cell in zones.all_texts:
                if cell in short_ids and re.search(
                        r"<t[dh][\s>]", body, re.I):
                    add("标识残留", cell)
    return leaks


# ------------------------------------------------------------ 图件检查

_TEMPLATE_LABELS = {
    "Ca", "Mg", "Na", "K", "HCO3", "CO3", "SO4", "Cl", "NO3", "F",
    "TDS", "EC", "pH", "Sample", "样品", "piper", "gibbs", "durov",
    "schoeller", "stiff", "mg/L", "meq/L",
}


def filename_leaks(name, sample_ids) -> list[str]:
    """产物文件名残留：长编号子串；短编号为独立 token 时残留
    （stiff_1.svg 残留、stiff_12.svg 非本批编号不误报、
    stiff_样品1.svg 为匿名名合法）。"""
    name = str(name or "")
    leaks = []
    for ident in sample_ids:
        ident = str(ident)
        if not ident:
            continue
        if not is_short_id(ident):
            if ident in name:
                leaks.append(ident)
        elif ident in re.split(r"[_\-. ]+", name):
            leaks.append(ident)
    return leaks


def svg_leaks(data: bytes, sample_ids) -> list[str]:
    """SVG 只读残留检查：只查文本/注释/标题/描述/元数据标题与
    人类属性文本（title/aria-label/data-tip/alt），不扫整源码——
    坐标、路径、日期、样式中的四位数字不误报长编号；纯数字刻度
    与离子/模板标签不误报短编号，整段恰为长编号仍判残留。"""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return ["<svg-undecodable>"]
    leaks: list[str] = []
    pieces = re.findall(r"<!--(.*?)-->", text, re.S)
    pieces += re.findall(
        r"<(?:[A-Za-z]+:)?(?:title|desc|description|creator|subject|"
        r"keywords)[^>]*>(.*?)"
        r"</(?:[A-Za-z]+:)?(?:title|desc|description|creator|subject|"
        r"keywords)>", text, re.S)
    pieces += re.findall(r"<(?:[A-Za-z]+:)?text[^>]*>(.*?)</(?:[A-Za-z]+:)?text>",
                         text, re.S)
    pieces += [v for _q, v in re.findall(
        r"(?:title|aria-label|data-tip|data-label|alt|id|class)\s*=\s*"
        r"([\"'])(.*?)\1", text)]
    for piece in pieces:
        plain = _html.unescape(re.sub(r"<[^>]+>", "", piece)).strip()
        if not plain:
            continue
        if _NUMERIC_RE.fullmatch(plain):
            # 刻度数字不是样品残留；整段恰为长编号（图例裸名）除外
            if plain in [str(i) for i in sample_ids] \
                    and not is_short_id(plain) and plain not in leaks:
                leaks.append(plain)
            continue
        for ident in free_text_leaks(plain, sample_ids):
            if ident not in leaks:
                leaks.append(ident)
        # 整段文本恰为非数字短编号（图例/标题样品名）判残留；
        # 刻度数字与离子模板标签除外。
        if plain in [str(i) for i in sample_ids] \
                and not plain.isdigit() \
                and plain not in _TEMPLATE_LABELS \
                and plain not in leaks:
            leaks.append(plain)
        # 图例分组前缀（GW1/GW2 -> GW）亦为原编号派生残留
        for ident in sample_ids:
            ident = str(ident)
            m = re.fullmatch(r"([A-Za-z]{2,})[0-9]+", ident)
            if m and plain == m.group(1) \
                    and plain not in _TEMPLATE_LABELS \
                    and ident not in leaks:
                leaks.append(ident)
    return leaks


def _pdf_literal(raw: bytes) -> str:
    out = bytearray()
    i = 0
    while i < len(raw):
        if raw[i:i + 1] == b"\\" and i + 1 < len(raw):
            nxt = raw[i + 1:i + 2]
            mapping = {b"n": b"\n", b"r": b"\r", b"t": b"\t",
                       b"(": b"(", b")": b")", b"\\": b"\\"}
            if nxt in mapping:
                out += mapping[nxt]
                i += 2
            elif nxt in (b"\r", b"\n"):
                i += 3 if raw[i + 1:i + 3] == b"\r\n" else 2
            elif nxt in b"01234567":
                j = i + 1
                while j < len(raw) and j < i + 4 and raw[j] in b"01234567":
                    j += 1
                out.append(int(raw[i + 1:j], 8) & 0xFF)
                i = j
            else:
                out += nxt
                i += 2
        else:
            out += raw[i:i + 1]
            i += 1
    return _pdf_decode(bytes(out))


def _pdf_decode(raw: bytes) -> str:
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", "replace")
    return raw.decode("latin-1", "replace")


def _pdf_read_literal(blob: bytes, start: int) -> tuple[bytes, int] | None:
    """Read a PDF literal string starting at '('; nested parentheses are legal."""
    if start >= len(blob) or blob[start] != 0x28:
        return None
    i = start + 1
    depth = 1
    out = bytearray()
    while i < len(blob) and depth:
        ch = blob[i]
        if ch == 0x5C and i + 1 < len(blob):  # backslash
            out.append(ch)
            out.append(blob[i + 1])
            i += 2
            continue
        if ch == 0x28:
            depth += 1
            out.append(ch)
        elif ch == 0x29:
            depth -= 1
            if depth:
                out.append(ch)
        else:
            out.append(ch)
        i += 1
    if depth:
        return None
    return bytes(out), i


def _pdf_string(blob, i):
    if blob[i] == 40:
        part = _pdf_read_literal(blob, i)
        if part is None:
            raise ValueError("unterminated PDF literal")
        return _pdf_literal(part[0]), part[1]
    end = blob.index(b">", i + 1)
    hexstr = re.sub(rb"\s+", b"", blob[i + 1:end])
    if len(hexstr) % 2:
        hexstr += b"0"
    return _pdf_decode(bytes.fromhex(hexstr.decode("ascii"))), end + 1


def _pdf_shown_strings(blob: bytes) -> list[str] | None:
    """Consume operands in stream order, including mixed strings inside TJ."""
    shown, operands = [], []
    array = False
    i = 0
    try:
        while i < len(blob):
            if blob[i] == 37:
                i += len(re.match(rb"[^\r\n]*", blob[i:])[0])
            elif blob.startswith((b"<<", b">>"), i):
                i += 2
            elif blob[i] in b"(<":
                value, i = _pdf_string(blob, i)
                if not array:
                    operands.clear()
                operands.append(value)
            elif blob[i] == 91:
                operands.clear()
                array = True
                i += 1
            elif blob[i] == 93:
                array = False
                i += 1
            elif blob[i] in b" \t\r\n\x00\f":
                i += 1
            else:
                token = re.match(rb"/?[^\s<>()\[\]%/]+", blob[i:])
                if not token:
                    i += 1
                    continue
                op = token[0]
                i += len(op)
                if op in (b"Tj", b"TJ", b"'", b'"'):
                    if array or (not operands and op != b"TJ"):
                        return None
                    shown.extend(operands)
                    operands.clear()
                elif not array:
                    operands.clear()
    except ValueError:
        return None
    return None if array else shown


def _pdf_streams(data):
    """Yield outside text and decoded streams. Never trim binary data."""
    marker = re.compile(rb"(?<!\w)stream[ \t]*\r?\n")
    pos = 0
    while match := marker.search(data, pos):
        outside = data[pos:match.start()]
        yield False, outside
        header = outside[outside.rfind(b"obj") + 3:]
        start = match.end()
        try:
            lengths = re.findall(rb"/Length\s+(\d+)(?:\s+(\d+)\s+R\b)?", header)
            if len(lengths) != 1:
                raise ValueError("missing or ambiguous stream length")
            size, generation = lengths[0]
            if generation:
                values = re.findall(rb"(?<!\d)" + size + rb"\s+" + generation
                                    + rb"\s+obj\s+(\d+)\s+endobj\b", data)
                if len(values) != 1:
                    raise ValueError("unresolved stream length")
                size = values[0]
            end = start + int(size)
            tail = re.compile(rb"(?:\r\n?|\n)?endstream\b").match(data, end)
            if not tail:
                raise ValueError("invalid endstream")
            raw = data[start:end]
            pos = tail.end()
            if b"/Filter" in header:
                if (header.count(b"/Filter") != 1 or b"/DecodeParms" in header
                        or not re.search(rb"/Filter\s*(?:/(?:FlateDecode|Fl)\b|"
                                         rb"\[\s*/(?:FlateDecode|Fl)\s*\])", header)):
                    raise ValueError("unsupported PDF filter")
                decoder = zlib.decompressobj()
                raw = decoder.decompress(raw, 32 * 1024 * 1024)
                if not decoder.eof or decoder.unused_data:
                    raise ValueError("incomplete or trailing compressed content")
            yield True, raw
        except (zlib.error, ValueError, OverflowError):
            yield True, None
            # A malformed plain-text stream can still disclose a known ID.
            end = data.find(b"endstream", start)
            if end < 0:
                return
            if b"/Filter" not in header:
                yield True, data[start:end]
            pos = end + len(b"endstream")
    yield False, data[pos:]


def _pdf_display_zones(data: bytes) -> list[tuple[str, bool]]:
    texts = []
    for content, blob in _pdf_streams(data):
        if blob is None:
            texts.append(("<pdf-unparsed-stream>", True))
        elif not content:
            for m in re.finditer(rb"/(?:Title|Author|Creator|Producer|Subject|Keywords)"
                                 rb"\s*(?=[(<])", blob):
                try:
                    texts.append((_pdf_string(blob, m.end())[0], False))
                except ValueError:
                    texts.append(("<pdf-unparsed-stream>", False))
        elif b"<x:xmpmeta" in blob or b"<rdf:RDF" in blob:
            texts.append((blob.decode("utf-8", "replace"), False))
        elif re.search(rb"\b(?:BT|Tj|TJ)\b", blob):
            shown = _pdf_shown_strings(blob)
            if shown is None:
                texts.append(("<pdf-unparsed-stream>", True))
            elif shown:
                texts.append(("".join(shown), True))
    return texts


def pdf_display_texts(data: bytes) -> list[str]:
    """PDF 真正文本（内容流拼接整段 + 元数据），不分区版本。"""
    return [text for text, _is_content in _pdf_display_zones(data)]


def pdf_leaks(data: bytes, sample_ids) -> list[str]:
    """只对拼接后文本与元数据判残留。内容流：free_text_leaks
    统一规则（指代式/整字段/长标识）之外，四位以上纯数字长编号
    按子串拦截——真实 Stiff 图例编号与相邻离子标签字形拼接
    （SO2<控制符>4+2026）前接数字亦漏检不得放行；Stiff 轴刻度
    为 meq 小数字、日期在元数据/XMP，故内容流子串判残留可接受
    （刻度值恰含编号子串会误拒，fail-closed）。元数据/XMP：仍走
    free_text_leaks 数字边界，日期中的 2026 不误报、标题残留拦截。
    短编号/单字母规则不变（只按拼接文本指代式/整字段判定）。"""
    ids = [str(i) for i in sample_ids if str(i or "")]
    long_digit = [i for i in ids if i.isdigit() and len(i) >= 4]
    leaks: list[str] = []

    def add(ident):
        if ident not in leaks:
            leaks.append(ident)

    for text, is_content in _pdf_display_zones(data):
        stripped = text.strip()
        if _NUMERIC_RE.fullmatch(stripped):
            if is_content:
                # 纯数字拼接串内部含长编号子串亦残留（如 0144748）
                for ident in long_digit:
                    if ident in stripped:
                        add(ident)
            elif stripped in ids and not is_short_id(stripped):
                # 元数据整段恰为长编号（标题裸名）残留；刻度/日期
                # 类纯数字不是样品残留
                add(stripped)
            continue
        for ident in free_text_leaks(text, ids):
            add(ident)
        if is_content:
            for ident in long_digit:
                if ident in text:
                    add(ident)
        if text == "<pdf-unparsed-stream>":
            add("<pdf-unchecked>")
    return leaks
