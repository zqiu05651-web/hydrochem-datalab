"""R3 actual-interface theme; isolated from the original backend and user config."""
from html import escape

COLORS = {
    "brand": "#0B2A4A", "background": "#F4F6F8", "card": "#FFFFFF",
    "border": "#E2E8F0", "ink": "#293D53", "muted": "#71859D",
    "green": ("#E8F5EF", "#08765C"), "orange": ("#FFF2DF", "#A86005"),
    "purple": ("#F0EAF8", "#71459E"), "red": ("#FCEBED", "#B33746"),
    "gray": ("#F0F3F6", "#68798B"), "blue": ("#EAF2FC", "#315F8A"),
    "formula": ("#E8F5F1", "#1D7A66"),
}
FONT_SIZES = (12, 14, 16, 20, 28)
FONT_CN = '"Microsoft YaHei UI", "Microsoft YaHei", sans-serif'
FONT_NUMBER = "Consolas, monospace"
SEMANTICS = {
    "待确认": "orange", "草稿": "orange", "已确认": "green",
    "已失效": "purple", "阻断": "red", "不适用": "gray",
    "原始实测": "blue", "公式派生": "formula", "原值保留": "gray", "BDL替代值": "purple",
}

def tag(label):
    bg, fg = COLORS[SEMANTICS.get(label, "gray")]
    return f'<span class="hc-tag" style="background:{bg};color:{fg}">{escape(str(label))}</span>'

def html(text):
    return escape(str(text))

CSS = f"""
<style>
/*
兼容性边界：st-key-*为Streamlit container(key=...)公开支持的样式类。
data-testid、stButton内部button等为1.58.0实现细节，只在此集中使用，
用于全页留白、原生侧栏和紧凑表格行；升级需复核。保留原生组件作为退路。
不隐藏主菜单/原生错误；小屏保留顶部侧栏开关。无网络字体、无动效。
*/
html, body, p, label, input, button, select, textarea {{
  font-family: {FONT_CN}; font-size:14px;
}}
[data-testid="stAppViewContainer"] {{background:{COLORS["background"]};}}
[data-testid="stMainBlockContainer"] {{max-width:none;padding:18px 28px 22px;}}
[data-testid="stVerticalBlock"] {{gap:10px;}}
[data-testid="stHeader"] {{background:transparent;}}
[data-testid="stToolbar"] {{visibility:hidden;}}
[data-testid="stSidebar"] {{min-width:230px;max-width:230px;background:{COLORS["card"]};border-right:1px solid {COLORS["border"]};}}
[data-testid="stSidebarContent"] {{padding-top:0;}}
[data-testid="stSidebarUserContent"] {{padding:22px 17px;}}
[data-testid="stSidebar"] [data-testid="stVerticalBlock"] {{gap:9px;}}
[data-testid="stCaptionContainer"] p {{font-size:12px;color:{COLORS["muted"]};}}
[data-testid="stWidgetLabel"] p {{font-size:12px;}}
[data-testid="stButton"] button, [data-testid="stPopover"] button {{
  border-radius:7px; min-height:34px; font-size:12px; box-shadow:none;
}}
button[kind="primary"] {{background:{COLORS["brand"]};border-color:{COLORS["brand"]};color:{COLORS["card"]};}}
h1 {{font-size:28px!important;font-weight:750!important;color:{COLORS["brand"]};padding:0!important;margin:0;}}
h2,h3 {{font-size:20px!important;color:{COLORS["ink"]};}}
.hc-brand {{display:flex;align-items:center;gap:12px;margin:1px 5px 25px;}}
.hc-brand-mark {{display:grid;place-items:center;width:44px;height:44px;border-radius:8px;background:{COLORS["brand"]};flex-shrink:0;}}
.hc-brand-ring {{width:18px;height:18px;border:5px solid #7BCDC4;border-radius:50%;}}
.hc-brand-name {{font-size:20px;font-weight:750;color:{COLORS["brand"]};line-height:1.1;letter-spacing:-.4px;}}
.hc-brand-sub {{font-size:12px;letter-spacing:4px;color:{COLORS["muted"]};line-height:1.6;}}
.hc-small {{font-size:12px;color:{COLORS["muted"]};line-height:1.65;}}
.hc-section-label {{font-size:12px;color:{COLORS["muted"]};margin:6px 0;text-align:left;}}
.hc-project {{border:1px solid {COLORS["border"]};border-radius:7px;background:#F7F9FB;padding:12px 14px;margin:0 2px 10px;}}
.hc-project strong {{display:block;font-size:16px;color:{COLORS["ink"]};}}
.hc-divider {{height:1px;background:{COLORS["border"]};margin:16px 6px;}}
.hc-sidebar-stat {{font-size:14px;color:{COLORS["muted"]};margin:8px 9px;}}
.hc-dot {{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:10px;}}
.hc-actor {{display:flex;gap:10px;align-items:center;padding:12px 10px;border:1px solid {COLORS["border"]};border-radius:7px;margin:20px 2px 0;}}
.hc-avatar {{font-size:20px;background:#DFEBF1;color:{COLORS["brand"]};border-radius:50%;width:34px;height:34px;text-align:center;line-height:34px;}}
.hc-actor strong {{font-size:14px;}}
.st-key-r3-nav [data-testid="stButton"] button {{width:100%;justify-content:flex-start;text-align:left;white-space:normal;height:auto;padding:9px 13px;line-height:1.6;}}
.st-key-r3-nav [data-testid="stButton"] button p {{text-align:left;width:100%;}}
.st-key-r3-nav [data-testid="stButton"] button > div {{width:100%;justify-content:flex-start;}}
.st-key-r3-nav [data-testid="stButton"] button:disabled {{opacity:1;color:#91A0AF;background:transparent;border:1px solid transparent;}}
.hc-breadcrumb {{font-size:12px;color:{COLORS["muted"]};margin:0 0 4px;}}
.hc-subtitle {{font-size:14px;color:{COLORS["muted"]};margin:4px 0 8px;line-height:1.7;}}
.hc-preview {{padding:6px 12px;border:1px solid {COLORS["border"]};border-radius:7px;background:{COLORS["card"]};font-size:12px;text-align:center;color:#536E89;}}
.hc-preview:before {{content:"";display:inline-block;background:#C97C13;width:7px;height:7px;border-radius:50%;margin-right:8px;}}
.hc-file {{border:1px solid {COLORS["border"]};background:{COLORS["card"]};border-radius:7px;padding:9px 14px;margin-top:9px;line-height:1.4;}}
.hc-file strong {{font-size:14px;}}
.hc-card-title {{display:flex;justify-content:space-between;align-items:center;gap:12px;}}
.hc-card-title strong {{font-size:20px;color:{COLORS["ink"]};}}
.hc-count {{border-radius:6px;background:#F0F4F7;padding:3px 11px;font-size:12px;color:{COLORS["muted"]};white-space:nowrap;}}
.hc-tag {{display:inline-block;padding:3px 7px;line-height:18px;font-size:12px;border-radius:5px;white-space:nowrap;}}
.hc-legend {{display:flex;gap:6px;align-items:center;flex-wrap:wrap;font-size:12px;color:{COLORS["muted"]};margin:3px 0 2px;}}
.hc-progress {{padding:13px 23px 12px;border:1px solid {COLORS["border"]};border-radius:8px;background:{COLORS["card"]};margin-bottom:7px;}}
.hc-progress-head {{display:flex;justify-content:space-between;font-size:14px;color:{COLORS["muted"]};margin-bottom:8px;}}
.hc-progress-head strong {{color:{COLORS["brand"]};}}
.hc-steps {{display:flex;align-items:flex-start;justify-content:space-between;position:relative;gap:0;}}
.hc-step {{display:flex;flex:1;align-items:center;flex-direction:column;gap:4px;position:relative;font-size:12px;text-align:center;color:{COLORS["muted"]};z-index:1;}}
.hc-step-arrow {{flex:.65;min-width:12px;margin:6px 8px 0;color:#BCC8D5;}}
.hc-step-arrow svg {{display:block;width:100%;height:16px;overflow:visible;}}
.hc-step-arrow path {{fill:none;stroke:currentColor;stroke-width:1.5;vector-effect:non-scaling-stroke;stroke-linecap:round;stroke-linejoin:round;}}
.hc-step-arrow.done {{color:{COLORS["green"][1]};}}
.hc-step span {{display:inline-block;border-radius:50%;width:27px;height:27px;line-height:25px;border:1px solid #D3DDE7;background:{COLORS["background"]};}}
.hc-step.done {{color:{COLORS["green"][1]};}} .hc-step.done span {{color:white;background:{COLORS["green"][1]};border-color:{COLORS["green"][1]};}}
.hc-step.active {{font-weight:700;color:{COLORS["brand"]};}} .hc-step.active span {{color:white;background:{COLORS["brand"]};border-color:{COLORS["brand"]};}}
.st-key-r3-fields, .st-key-r3-trace, .st-key-r3-gate {{
 background:{COLORS["card"]};border:1px solid {COLORS["border"]};border-radius:8px;padding:18px 20px;
}}
.st-key-r3-fields [data-testid="stVerticalBlock"], .st-key-r3-trace [data-testid="stVerticalBlock"] {{gap:8px;}}
[class*="st-key-r3-table-head-"] {{padding:7px 6px;background:#F4F7F9;border-radius:5px;}}
[class*="st-key-r3-table-head-"] p {{font-size:12px;color:{COLORS["muted"]};}}
[class*="st-key-r3-row-"] {{border:1px solid {COLORS["border"]};border-radius:5px;padding:2px 6px;}}
[class*="st-key-r3-row-"] [data-testid="stHorizontalBlock"], [class*="st-key-r3-table-head-"] [data-testid="stHorizontalBlock"] {{gap:5px;align-items:center;}}
[class*="st-key-r3-row-"] p {{font-size:14px;white-space:nowrap;}}
[class*="st-key-r3-row-"]:has(input:checked) {{background:#F7F9FC;border-color:#7597B9;}}
[class*="st-key-r3-row-"] [data-testid="stCheckbox"] {{margin:0;min-height:36px;display:flex;align-items:center;}}
[class*="st-key-r3-row-"] [data-testid="stCheckbox"] label {{min-height:24px;}}
[class*="st-key-r3-row-"] [data-testid="stButton"] button {{
 min-height:36px;padding:0 3px;width:100%;border:0;background:transparent;justify-content:flex-end;
 font-family:{FONT_NUMBER};font-weight:600;font-size:14px;color:{COLORS["ink"]};
}}
.hc-field {{font-size:14px;color:{COLORS["ink"]};font-weight:600;}}
.hc-unit {{font-family:{FONT_NUMBER};font-size:12px;color:#506982;}}
.st-key-r3-scope-box {{padding:12px 14px;background:#F7F9FB;border:1px solid {COLORS["border"]};border-radius:7px;}}
.hc-scope-title {{font-size:14px;font-weight:650;color:{COLORS["ink"]};}}
.hc-scope-list {{display:flex;flex-wrap:wrap;gap:5px 18px;margin:5px 0;font-size:14px;color:{COLORS["ink"]};}}
.hc-current {{background:#F6F8FA;border:1px solid {COLORS["border"]};border-radius:6px;padding:10px 13px;margin:1px 0 5px;}}
.hc-current strong {{font-size:16px;color:{COLORS["brand"]};}}
.hc-detail-grid {{display:grid;grid-template-columns:104px minmax(0,1fr);gap:0 16px;margin:0;}}
.hc-detail-grid dt, .hc-detail-grid dd {{margin:0;padding:9px 0;border-bottom:1px solid #EDF1F5;line-height:1.5;font-size:12px;}}
.hc-detail-grid dt {{color:{COLORS["muted"]};}}
.hc-detail-grid dd {{font-family:{FONT_NUMBER};color:{COLORS["ink"]};text-align:right;overflow-wrap:anywhere;}}
.hc-detail-grid .hc-code {{font-family:{FONT_NUMBER};}}
.hc-notice {{font-size:12px;color:{COLORS["muted"]};line-height:1.7;}}
.hc-gate-title {{display:flex;gap:12px;align-items:center;font-size:14px;color:{COLORS["ink"]};}}
.st-key-r3-gate [data-testid="stButton"] button > div {{width:100%;justify-content:flex-start;}}
.st-key-r3-gate [data-testid="stVerticalBlock"] {{gap:8px;}}
.hc-gate-title {{margin-bottom:4px;}}
.st-key-r3-gate [data-testid="stButton"] button {{font-size:12px;min-height:32px;padding:5px 10px;border-color:{COLORS["border"]};background:#F8FAFC;justify-content:flex-start;text-align:left;}}
.st-key-r3-gate [data-testid="stButton"] button p {{font-size:12px;text-align:left;}}
.st-key-r3-gate [data-testid="stButton"] button:hover:enabled {{border-color:#AABACA;background:#F0F4F8;color:{COLORS["ink"]};}}
.st-key-r3-gate [data-testid="stButton"] button:disabled {{justify-content:center;background:white;}}
.st-key-r3-gate [data-testid="stHorizontalBlock"] {{gap:7px;}}
.hc-gate-message {{color:{COLORS["muted"]};font-size:12px;margin-top:4px;}}
@media (min-width: 1000px) {{
 [data-testid="stHeader"] {{height:0;}}
 .st-key-r3-gate {{position:sticky;bottom:12px;z-index:10;box-shadow:0 1px 6px rgba(11,42,74,.035);}}
}}
@media (max-width: 1400px) and (min-width: 1000px) {{
 [data-testid="stSidebar"] {{min-width:214px;max-width:214px;}}
 [data-testid="stMainBlockContainer"] {{padding:16px 20px;}}
 .st-key-r3-fields, .st-key-r3-trace {{padding:14px;}}
 .hc-detail-grid {{grid-template-columns:82px minmax(0,1fr);gap:0 10px;}}
}}
@media (max-width: 1100px) {{
 .st-key-r3-workspace > [data-testid="stVerticalBlock"] > [data-testid="stHorizontalBlock"] {{flex-direction:column;}}
 .st-key-r3-workspace [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {{min-width:0;}}
 .st-key-r3-workspace > [data-testid="stVerticalBlock"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {{width:100%;flex:1 1 100%;}}
}}
@media (max-width: 760px) {{
 [data-testid="stMainBlockContainer"] {{padding:52px 12px 18px;}}
 .st-key-r3-fields, .st-key-r3-trace, .st-key-r3-gate {{padding:12px;}}
 .hc-card-title strong {{font-size:20px;}}
 .hc-progress {{padding:12px;}}
 .hc-step {{font-size:12px;}}
 .hc-detail-grid {{grid-template-columns:90px minmax(0,1fr);gap:0 10px;}}
 [class*="st-key-r3-row-"], [class*="st-key-r3-table-head-"] {{min-width:670px;}}
 [class*="st-key-r3-records-"] {{overflow-x:auto;max-width:100%;}}
 .st-key-r3-fields {{min-width:0;}}
 .hc-subtitle {{font-size:12px;}}
}}
</style>
"""

# 附加样式仍从集中令牌生成，不在示例页散落颜色。
CSS = CSS.replace("</style>", """
/* R3浏览器实测后的紧凑布局修订；兼容范围仍为Streamlit 1.58.0。 */
[class^="hc-"], [class*=" hc-"] {font-family: __FONT__;}
[data-testid="stSidebarContent"] {padding:0;}
[data-testid="stSidebarUserContent"] {padding:20px 16px!important;margin:0!important;}
[data-testid="stExpandSidebarButton"] {visibility:visible!important;}
.hc-project strong {font-size:14px;}
.st-key-r3-nav-active [data-testid="stButton"] button {color:__BRAND__;background:#EAF1F3;border:1px solid transparent;border-left:4px solid __BRAND__;font-weight:700;}
.st-key-r3-nav > [data-testid="stElementContainer"] [data-testid="stButton"] button:disabled {background:transparent;border-left:1px solid transparent;color:#91A0AF;font-weight:400;}
.hc-brand {margin-bottom:15px;}
[class*="st-key-r3-row-"] {padding:0 6px;}
[class*="st-key-r3-row-"] [data-testid="stHorizontalBlock"] {min-height:40px;}
[class*="st-key-r3-row-"] [data-testid="stCheckbox"] {min-height:32px;}
[class*="st-key-r3-row-"] [data-testid="stCheckbox"] label {min-height:22px;}
[class*="st-key-r3-row-"] [data-testid="stButton"] button {min-height:32px;}
[class*="st-key-r3-row-"] [data-testid="stButton"] button p {font-family:Consolas,monospace;font-weight:600;font-size:14px;}
[class*="st-key-r3-records-"] {gap:4px!important;}
.st-key-r3-scope-box {padding:10px 13px;}
.st-key-r3-scope-box [data-testid="stVerticalBlock"] {gap:5px;}
.hc-detail-grid dt, .hc-detail-grid dd {padding:8px 0;}
.hc-current {padding:9px 12px;}
@media (min-width:1101px) {
 [data-testid="stSidebarHeader"] {display:none;}
 [data-testid="stSidebarUserContent"] {padding-top:22px!important;}
 .st-key-r3-workspace {overflow:visible;padding-right:1px;}
 .st-key-r3-fields[data-testid="stVerticalBlock"], .st-key-r3-trace[data-testid="stVerticalBlock"] {height:calc(100dvh - 415px);max-height:calc(100dvh - 415px);min-height:0;overflow-y:auto;scrollbar-width:thin;scrollbar-gutter:stable;overscroll-behavior-y:contain;}
 .hc-actor {position:fixed;left:20px;bottom:22px;width:190px;margin:0;}
 .st-key-r3-gate {position:fixed;left:258px;right:28px;bottom:15px;width:auto;z-index:10;padding:14px 18px;}
 [data-testid="stMainBlockContainer"] {padding-bottom:170px;}
}
@media (max-width:1400px) and (min-width:1101px) {
 .st-key-r3-gate {left:234px;right:20px;}
 .hc-actor {width:174px;}
}
@media (max-height:850px) {
 .hc-actor {position:static;margin:18px 2px 0;width:auto;}
}
@media (max-width:1100px) {
 .st-key-r3-workspace > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {flex-direction:column;}
 .st-key-r3-workspace > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {width:100%;flex:1 1 100%;min-width:0;}
 .st-key-r3-gate {position:static;}
}
@media (max-width:760px) {
 .hc-step-arrow {margin-left:2px;margin-right:2px;flex:.32;}
 [data-testid="stMainBlockContainer"] {overflow-x:hidden;}
 .st-key-r3-records-ion,.st-key-r3-records-reference {overflow-x:auto;}
 [class*="st-key-r3-row-"] [data-testid="stHorizontalBlock"] {flex-wrap:nowrap;}
 [class*="st-key-r3-row-"] [data-testid="stColumn"] {min-width:0;}
}
""".replace("__FONT__", FONT_CN).replace("__BRAND__", COLORS["brand"]) + "\n</style>")

# Real declarations extend well beyond the preview table. Keep the gate in
# normal flow: neither a fixed height cap nor bottom padding can prevent a
# floating gate from covering the actual form submit button at every zoom.
CSS += """
<style>
.st-key-r3-gate {position:static!important;inset:auto!important;width:auto;max-height:none;overflow:visible;z-index:auto;}
.st-key-r3-gate-reasons {scrollbar-width:thin;overscroll-behavior-y:contain;}
.st-key-r3-fields-card,.st-key-r3-trace-card {background:white;}
@media (min-width:1101px) {
 [data-testid="stMainBlockContainer"] {padding-bottom:28px;}
}
</style>
"""


DARK_RULES = """
:root {color-scheme:dark;}
html,body,[data-testid="stAppViewContainer"],[data-testid="stMain"] {background:#10161f!important;color:#e6edf3!important;}
[data-testid="stMainBlockContainer"],[data-testid="stSidebar"],[data-testid="stSidebarContent"],[data-testid="stSidebarUserContent"] {background:#151d28!important;color:#e6edf3!important;}
[data-testid="stMarkdownContainer"] p,[data-testid="stWidgetLabel"] p,[data-testid="stCaptionContainer"] p,
[data-testid="stMarkdownContainer"] li,label,.hc-small,.hc-section-label,.hc-breadcrumb,.hc-subtitle,
.hc-progress-head,.hc-step,.hc-notice,.hc-gate-message {color:#b8c5d3!important;}
h1,h2,h3,.hc-brand-name,.hc-brand-sub,.hc-project strong,.hc-card-title strong,.hc-current strong,
.hc-gate-title,.hc-field,.hc-scope-title,.hc-scope-list {color:#e6edf3!important;}
.hc-brand-sub,.hc-small,.hc-section-label,.hc-breadcrumb,.hc-subtitle,.hc-step {color:#aab8c7!important;}
[data-testid="stVerticalBlockBorderWrapper"],[data-testid="stExpander"],
.st-key-r3-fields,.st-key-r3-trace,.st-key-r3-gate,.hc-progress,.hc-file,.hc-current,
.st-key-r3-scope-box,.hc-project {background:#18222e!important;border-color:#344252!important;color:#e6edf3!important;}
.st-key-r3-fields-card,.st-key-r3-trace-card {background:#18222e!important;}
.hc-preview,.st-key-r3-gate [data-testid="stButton"] button,
[class*="st-key-r3-table-head-"] {background:#202c39!important;border-color:#3b4a5b!important;color:#e0e8f0!important;}
.st-key-r3-row- {background:#18222e!important;border-color:#344252!important;}
[data-testid="stTextInput"] input,[data-testid="stTextArea"] textarea,
[data-testid="stNumberInput"] input,[data-baseweb="select"]>div,
[data-baseweb="input"]>div,[role="listbox"] {background:#111a24!important;color:#edf3f8!important;border-color:#46576a!important;}
[data-testid="stTextInput"] input::placeholder,[data-testid="stTextArea"] textarea::placeholder {color:#aab8c7!important;}
[data-baseweb="select"] [data-baseweb="select"] {color:#edf3f8!important;}
[data-baseweb="select"] [data-testid="stMarkdownContainer"],
[data-baseweb="select"] div[aria-selected],
[data-baseweb="select"] input,[data-baseweb="select"] input::placeholder,
[data-baseweb="select"] div[class*="placeholder"],
[data-baseweb="select"] div:has(>input) {color:#b8c5d3!important;}
[data-baseweb="select"] > div > div {color:#b8c5d3!important;}
[data-testid="stSelectbox"] [data-baseweb="select"] * {color:#d5e0ea!important;}
[data-testid="stSelectbox"] [data-baseweb="select"] svg path {fill:#b8c5d3!important;}
[data-testid="stTooltipContent"],[data-baseweb="tooltip"] {background:#263546!important;color:#edf3f8!important;}
[data-testid="stFormSubmitButton"] button {background:#26394d!important;color:#edf3f8!important;border-color:#62778e!important;}
[data-testid="stFormSubmitButton"] button p {color:#edf3f8!important;}
[data-testid="stFormSubmitButton"] button:disabled {background:#202936!important;color:#b8c5d3!important;opacity:1!important;}
[data-testid="stFormSubmitButton"] button:hover:enabled {background:#315d8d!important;color:white!important;}
[data-testid="stButton"] button,[data-testid="stDownloadButton"] button,[data-testid="stPageLink"] a,
[data-testid="stPopover"] button {background:#202c39!important;color:#edf3f8!important;border-color:#46576a!important;}
[data-testid="stButton"] button:hover:enabled,[data-testid="stPageLink"] a:hover {background:#2a3a4b!important;color:#fff!important;border-color:#8296ab!important;}
button[kind="primary"] {background:#315d8d!important;color:#fff!important;border-color:#527daf!important;}
[data-testid="stButton"] button:disabled {background:#202936!important;color:#aab8c7!important;border-color:#3b4a5b!important;opacity:1!important;}
[data-testid="stAlert"] {background:#1b2734!important;color:#e6edf3!important;border-color:#46576a!important;}
[data-testid="stDataFrame"],[data-testid="stTable"],table,thead,tbody,tr,th,td {background:#151d28!important;color:#e6edf3!important;border-color:#344252!important;}
[data-testid="stCheckbox"] label,[data-testid="stRadio"] label,[data-testid="stMultiSelect"] label {color:#e0e8f0!important;}
.hc-unit,.hc-detail-grid dd,.hc-detail-grid dt {color:#d5e0ea!important;}
.hc-detail-grid dt,.hc-detail-grid dd {border-color:#344252!important;}
.hc-avatar {background:#26394d!important;color:#d8e8fa!important;}
.hc-brand-mark {background:#0b2a4a!important;}
.hc-step span {background:#202c39!important;border-color:#52657a!important;color:#d6e0ea!important;}
.hc-step.active,.hc-progress-head strong {color:#c6dcf5!important;}
.st-key-r3-nav-active [data-testid="stButton"] button {background:#26394d!important;color:#e7f1fc!important;border-color:#52708c!important;}
.st-key-r3-nav [data-testid="stButton"] button:disabled {color:#aab8c7!important;}
.st-key-r3-gate [data-testid="stButton"] button:hover:enabled {background:#2a3a4b!important;color:#fff!important;}
hr {border-color:#344252!important;}
"""


LIGHT_RULES = """
:root {color-scheme:light;}
html,body,[data-testid="stAppViewContainer"],[data-testid="stMain"],
[data-testid="stMainBlockContainer"] {background:#f4f6f8!important;color:#293d53!important;}
[data-testid="stSidebar"],[data-testid="stSidebarContent"],[data-testid="stSidebarUserContent"] {background:#fff!important;color:#293d53!important;}
body p,body li,body label,[data-testid="stMarkdownContainer"],
[data-testid="stMarkdownContainer"] p,[data-testid="stMarkdownContainer"] li,
[data-testid="stWidgetLabel"],[data-testid="stWidgetLabel"] p,
[data-testid="stCaptionContainer"],[data-testid="stCaptionContainer"] p,
[data-testid="stSidebar"] p,[data-testid="stSidebar"] label,
.hc-small,.hc-section-label,.hc-breadcrumb,.hc-subtitle,.hc-progress-head,
.hc-step,.hc-notice,.hc-gate-message {color:#40566c!important;}
h1 {color:#0b2a4a!important;}
h2,h3,.hc-brand-name,.hc-project strong,.hc-card-title strong,.hc-current strong,
.hc-gate-title,.hc-field,.hc-scope-title,.hc-scope-list,.hc-progress-head strong {color:#203b56!important;}
.hc-brand-sub,.hc-small,.hc-section-label,.hc-breadcrumb,.hc-subtitle,.hc-step {color:#536982!important;}
[data-testid="stVerticalBlockBorderWrapper"],[data-testid="stExpander"],
.st-key-r3-fields,.st-key-r3-trace,.st-key-r3-gate,.hc-progress,.hc-file,.hc-current,
.st-key-r3-scope-box,.hc-project,.st-key-r3-fields-card,.st-key-r3-trace-card {
 background:#fff!important;border-color:#d5dee7!important;color:#293d53!important;
}
.hc-preview,.st-key-r3-gate [data-testid="stButton"] button,
[class*="st-key-r3-table-head-"] {background:#f3f6f9!important;border-color:#d5dee7!important;color:#344f69!important;}
.st-key-r3-row- {background:#fff!important;border-color:#d5dee7!important;}
[data-testid="stTextInput"] input,[data-testid="stTextArea"] textarea,
[data-testid="stNumberInput"] input,[data-baseweb="select"]>div,
[data-baseweb="input"]>div,[role="listbox"] {
 background:#fff!important;color:#293d53!important;border-color:#aab8c6!important;
}
[data-testid="stTextInput"] input::placeholder,[data-testid="stTextArea"] textarea::placeholder {color:#63788d!important;opacity:1!important;}
[data-testid="stSelectbox"] [data-baseweb="select"] * {color:#293d53!important;}
[data-testid="stSelectbox"] [data-baseweb="select"] svg path {fill:#536982!important;}
[data-testid="stTooltipContent"],[data-baseweb="tooltip"] {background:#fff!important;color:#293d53!important;border:1px solid #cbd6e1!important;}
[data-testid="stButton"] button,[data-testid="stDownloadButton"] button,
[data-testid="stPageLink"] a,[data-testid="stPopover"] button,
[data-testid="stFormSubmitButton"] button {
 background:#fff!important;color:#293d53!important;border-color:#aab8c6!important;
}
[data-testid="stButton"] button p,[data-testid="stFormSubmitButton"] button p {color:#293d53!important;}
[data-testid="stButton"] button:hover:enabled,[data-testid="stPageLink"] a:hover,
[data-testid="stFormSubmitButton"] button:hover:enabled {background:#eaf1f6!important;color:#173b5d!important;border-color:#6f8ca8!important;}
button[kind="primary"] {background:#0b2a4a!important;color:#fff!important;border-color:#0b2a4a!important;}
button[kind="primary"] p {color:#fff!important;}
[data-testid="stButton"] button:disabled,[data-testid="stFormSubmitButton"] button:disabled {
 background:#f0f3f6!important;color:#536982!important;border-color:#d5dee7!important;opacity:1!important;
}
[data-testid="stAlert"] {background:#eaf2fc!important;color:#293d53!important;border-color:#c8d9eb!important;}
[data-testid="stAlert"] p,[data-testid="stAlert"] span,[data-testid="stAlert"] div {color:#293d53!important;}
[data-testid="stDataFrame"],[data-testid="stTable"],table,thead,tbody,tr,th,td {
 background:#fff!important;color:#293d53!important;border-color:#d5dee7!important;
}
[data-testid="stCheckbox"] label,[data-testid="stRadio"] label,
[data-testid="stMultiSelect"] label {color:#293d53!important;}
.hc-unit,.hc-detail-grid dd {color:#344f69!important;}
.hc-detail-grid dt {color:#536982!important;}
.hc-detail-grid dt,.hc-detail-grid dd {border-color:#e1e7ed!important;}
.hc-avatar {background:#dfebf1!important;color:#0b2a4a!important;}
.hc-brand-mark {background:#0b2a4a!important;}
.hc-step span {background:#fff!important;border-color:#c3cfda!important;color:#40566c!important;}
.hc-step.active {color:#0b2a4a!important;}
.hc-step.active span {background:#0b2a4a!important;border-color:#0b2a4a!important;color:#fff!important;}
.st-key-r3-nav-active [data-testid="stButton"] button {background:#eaf1f3!important;color:#0b2a4a!important;border-color:#b7c8d5!important;}
.st-key-r3-nav-active [data-testid="stButton"] button p {color:#0b2a4a!important;}
.st-key-r3-nav [data-testid="stButton"] button:disabled {color:#536982!important;}
.st-key-r3-gate [data-testid="stButton"] button:hover:enabled {background:#eaf1f6!important;color:#173b5d!important;}
hr {border-color:#d5dee7!important;}
"""


def theme_css(mode):
    if mode == 'light':
        return '<style>' + LIGHT_RULES + '</style>'
    if mode == 'dark':
        return '<style>' + DARK_RULES + '</style>'
    if mode == 'system':
        return '<style>@media (prefers-color-scheme: dark){' + DARK_RULES + '}</style>'
    return ''


