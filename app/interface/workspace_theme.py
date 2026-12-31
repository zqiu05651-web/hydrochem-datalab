"""Layout: v3 document flow (centred column, heading sections, inline
text statistics) plus the v4 visual layer: light frosted glass.

v4 changes CSS only: a pale blue-grey gradient backdrop with two soft
radial glows and a faint contour-line texture, a frosted-glass sticky
status bar, a four-step progress indicator, SVG score rings, gradient
primary buttons, glassy table headers and a sidebar current-page pill.
No layout structure, widget or text contract changes.

v4.2 adds one CSS rule only: when the sidebar is collapsed
(section[data-testid="stSidebar"][aria-expanded="false"], detected via
:has()), the main block widens from 980px to 1240px; expanded state and
all other rules are unchanged.

Final version fixes the collapse rule properly. Evidence from the
locked Streamlit 1.58 frontend bundle (static/js/index.*.js): the
sidebar is a styled <section data-testid="stSidebar"> rendered with
"aria-expanded": !isCollapsed; its emotion styles set minWidth /
maxWidth to 0 and transform translateX(-sidebarWidth) when collapsed.
But this theme's own [data-testid="stSidebar"] rule sets
min-width:265px / max-width:285px at equal specificity, and the
st.markdown <style> block sits later in the document than the
emotion-injected styles, so the theme rule wins the tie and defeats
the collapsed 0 — the off-canvas sidebar keeps a ~265-285px flex
slot and the main area never reclaims it (the blank strip the user
saw; v4.2 only widened the inner block container, not the slot).
Fix: a collapsed-state rule with !important forces the sidebar slot
to zero width; the :has() 1240px widening of the main block stays as
the second layer. Expanded state is untouched.
"""
CSS = '''<style>
html {color-scheme:light;}
html,body,p,label,input,button,select,textarea,h1,h2,h3,h4 {font-family:"Microsoft YaHei UI","Microsoft YaHei",system-ui,sans-serif!important;}
body {font-variant-numeric:tabular-nums;}
/* ---- v4 背景：浅蓝灰渐变 + 两处径向光晕 + 极淡等高线纹理（data-URI SVG 平铺） ---- */
.stApp {color:#0f2a3d;
 background-color:#e9f1f6;
 background-image:
  url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='360' height='360'%3E%3Cg fill='none' stroke='%230e7490' stroke-opacity='0.055'%3E%3Ccircle cx='88' cy='92' r='26'/%3E%3Ccircle cx='88' cy='92' r='52'/%3E%3Ccircle cx='88' cy='92' r='78'/%3E%3Ccircle cx='292' cy='298' r='22'/%3E%3Ccircle cx='292' cy='298' r='46'/%3E%3Ccircle cx='292' cy='298' r='70'/%3E%3C/g%3E%3C/svg%3E"),
  radial-gradient(620px 420px at 92% -80px, rgba(56,150,200,.20), rgba(56,150,200,0) 70%),
  radial-gradient(700px 460px at -140px 110%, rgba(20,160,150,.15), rgba(20,160,150,0) 70%),
  linear-gradient(180deg,#f3f8fb 0%,#eaf2f7 55%,#e6eef5 100%);
 background-attachment:fixed,fixed,fixed,fixed;
}
[data-testid="stMainBlockContainer"] {max-width:980px;padding-top:2.8rem;padding-bottom:3rem;}
/* v4.2 侧边栏收起时正文自适应放宽：Streamlit 收起侧边栏时给
   section[data-testid="stSidebar"] 设置 aria-expanded="false"（DOM 中仍保留该节点，
   仅以 transform 移出画面）。用 :has() 检测这一状态把正文上限由 980px 放宽到 1240px；
   展开状态（aria-expanded="true"）不命中此规则，保持 980px 居中文档流不变。
   :has() 需 Chromium 105+，目标环境 Chromium/WebView2 满足；子页共用同一主题 CSS，
   收起时同样放宽、展开时同样回到 980px，行为一致不另设规则。 */
.stApp:has(section[data-testid="stSidebar"][aria-expanded="false"]) [data-testid="stMainBlockContainer"],
[data-testid="stAppViewContainer"]:has(section[data-testid="stSidebar"][aria-expanded="false"]) [data-testid="stMainBlockContainer"] {max-width:1240px;}
/* 最终版修复（第二层）：收起时把侧边栏的布局槽位真正清零。1.58 前端在收起时
   本应把侧边栏 min/max-width 置 0 并以 transform 移出画面，但下方本主题的
   [data-testid="stSidebar"]{min-width:265px;max-width:285px} 与之同权重、
   且 <style> 在文档中更靠后，赢下了平局——侧边栏人走了、座位还在，
   正文区永远让出一条空白。这里用 !important 在收起状态强制槽位为 0，
   正文才能真正用上腾出的宽度；展开状态（aria-expanded="true"）不命中。 */
section[data-testid="stSidebar"][aria-expanded="false"] {
 min-width:0!important;max-width:0!important;width:0!important;flex:0 0 0!important;
 border-right:none!important;box-shadow:none!important;overflow:hidden!important;}
[data-testid="stSidebar"] {min-width:265px;max-width:285px;
 background:linear-gradient(180deg, rgba(255,255,255,.78), rgba(238,247,250,.66));
 -webkit-backdrop-filter:blur(14px);backdrop-filter:blur(14px);
 border-right:1px solid rgba(255,255,255,.75);
 box-shadow:8px 0 30px rgba(31,78,110,.05);}
/* 侧边栏当前页胶囊高亮（Streamlit 给激活链接设置 aria-current="page"） */
[data-testid="stSidebar"] a[aria-current="page"] {
 background:linear-gradient(135deg, rgba(8,145,178,.16), rgba(37,99,235,.16));
 border-radius:999px;color:#0b5cad!important;font-weight:600;
 box-shadow:inset 0 0 0 1px rgba(37,99,235,.28);}
h1 {font-size:2rem!important;letter-spacing:-.04em;}
h2 {font-size:1.35rem!important;margin-top:1.6rem;}
h3 {font-size:1.12rem!important;margin-top:1.3rem;}
[data-testid="stCaptionContainer"] {line-height:1.6;color:#42586a;}
/* R12：浅色背景强制时正文/告警/禁用态显式深色，系统深色主题下不白字落浅底；
   深浅不混搭：页头/输入框/下拉/表格/标签一并强制浅底深字。 */
.stApp [data-testid="stMarkdownContainer"],.stApp p,.stApp li {color:#0f2a3d;}
.stApp h1,.stApp h2,.stApp h3,.stApp h4,.stApp label {color:#0f2a3d!important;}
[data-testid="stAlert"] {color:#0f2a3d;}
[data-testid="stHeader"] {background:rgba(243,248,251,.85)!important;color:#0f2a3d!important;}
[data-testid="stToolbar"],[data-testid="stDecoration"] {color:#0f2a3d!important;}
[data-testid="stTextInput"] input,[data-testid="stTextArea"] textarea,
[data-testid="stNumberInput"] input,[data-testid="stDateInput"] input,
.stApp input,.stApp textarea,.stApp select {
 background:#ffffff!important;color:#0f2a3d!important;
 border-color:rgba(110,145,170,.55)!important;}
[data-testid="stSelectbox"] [data-baseweb="select"] > div,
[data-testid="stMultiSelect"] [data-baseweb="select"] > div {
 background:#ffffff!important;color:#0f2a3d!important;}
[data-baseweb="popover"],[data-baseweb="menu"] {
 background:#ffffff!important;color:#0f2a3d!important;}
[data-testid="stDataFrame"],[data-testid="stTable"] {
 background:#ffffff!important;color:#0f2a3d!important;}
[data-testid="stDataFrame"] > div {
 background:#ffffff!important;color:#0f2a3d!important;}
[data-testid="stTable"] th {
 background:#eef4f8!important;color:#0f2a3d!important;}
[data-testid="stTable"] td {
 background:#ffffff!important;color:#0f2a3d!important;}
/* R12 深色模式不混搭（固定浅色策略）：代码块/JSON 一并浅底深字，
   语法高亮 span 的浅色 token 不得落在浅底上。 */
[data-testid="stCode"],[data-testid="stJson"] {
 background:#ffffff!important;color:#0f2a3d!important;}
[data-testid="stCode"] div,[data-testid="stCode"] pre,
[data-testid="stCode"] code,.stApp pre,.stApp code {
 background:#f6f9fb!important;color:#0f2a3d!important;}
[data-testid="stCode"] span {
 background:transparent!important;color:#0f2a3d!important;}
/* R12：JSON 白底浅色语法高亮（react-json-view token 类），
   深色 token 在白底可读，不再全单色压平。实际文字在 token
   容器内的 span 上，须用后代选择器作用于文字本身，否则上方
   通用 span 深色规则压过容器继承色、高亮只染容器不染字。 */
[data-testid="stJson"] div,[data-testid="stJson"] span {
 background:transparent!important;color:#0f2a3d!important;}
[data-testid="stJson"] .object-key,
[data-testid="stJson"] .object-key span {
 color:#0b5cad!important;font-weight:600;}
[data-testid="stJson"] .string-value,
[data-testid="stJson"] .string-value span {color:#137333!important;}
[data-testid="stJson"] .variable-value,
[data-testid="stJson"] .variable-value span {color:#7b1fa2!important;}
[data-testid="stJson"] .rjv-grey,
[data-testid="stJson"] .rjv-grey span {color:#5b7183!important;}
[data-testid="stExpander"],[data-testid="stTabs"] {color:#0f2a3d;}
/* 按钮内 <p> 跟随按钮文字色，不得被 .stApp p 深色规则覆盖
   （主按钮白字落蓝渐变、禁用态灰字均须生效）。 */
.stApp button p {color:inherit!important;}
[data-testid="stButton"] button:disabled,[data-testid="stFormSubmitButton"] button:disabled,
[data-testid="stDownloadButton"] button:disabled {
 color:#5b7183!important;background:#dbe7ee!important;opacity:1;}
[data-testid="stButton"] button:disabled p,
[data-testid="stButton"] button:disabled span,
[data-testid="stButton"] button:disabled [data-testid="stMarkdownContainer"],
[data-testid="stFormSubmitButton"] button:disabled p,
[data-testid="stFormSubmitButton"] button:disabled span,
[data-testid="stFormSubmitButton"] button:disabled [data-testid="stMarkdownContainer"],
[data-testid="stDownloadButton"] button:disabled p,
[data-testid="stDownloadButton"] button:disabled span,
[data-testid="stDownloadButton"] button:disabled [data-testid="stMarkdownContainer"] {color:#5b7183!important;}
[data-testid="stForm"] {border-radius:12px;padding:1.25rem;}
[data-testid="stButton"] button,[data-testid="stFormSubmitButton"] button {min-height:42px;border-radius:8px;}
[data-testid="stSidebar"] [data-testid="stButton"] button {min-height:36px;}
/* 主按钮：青→蓝渐变 + 柔和阴影；次按钮：玻璃描边。表单主提交
   （kind=primaryFormSubmit）同主按钮，不得落 Streamlit 默认红。 */
button[kind="primary"],button[kind="primaryFormSubmit"],
[data-testid="stBaseButton-primary"],
[data-testid="stBaseButton-primaryFormSubmit"] {
 background:linear-gradient(135deg,#0e7490,#1d4ed8)!important;border:1px solid transparent!important;
 color:#fff!important;box-shadow:0 8px 20px rgba(37,99,235,.28);
 transition:transform .15s ease, box-shadow .15s ease, filter .15s ease;}
button[kind="primary"]:hover,button[kind="primaryFormSubmit"]:hover,
[data-testid="stBaseButton-primary"]:hover,
[data-testid="stBaseButton-primaryFormSubmit"]:hover {
 filter:brightness(1.07);transform:translateY(-1px);box-shadow:0 12px 26px rgba(37,99,235,.34);}
/* R12 主按钮文字白色须穿透 stMarkdownContainer 深色规则：
   按钮 > markdown 容器 > p > span 全链显式白字（禁用态上方
   更高特异性的灰字规则仍胜出）。 */
button[kind="primary"] [data-testid="stMarkdownContainer"],
button[kind="primary"] p,button[kind="primary"] span,
button[kind="primary"] code,
button[kind="primaryFormSubmit"] [data-testid="stMarkdownContainer"],
button[kind="primaryFormSubmit"] p,
button[kind="primaryFormSubmit"] span,
button[kind="primaryFormSubmit"] code,
[data-testid="stBaseButton-primary"] [data-testid="stMarkdownContainer"],
[data-testid="stBaseButton-primary"] p,
[data-testid="stBaseButton-primary"] span,
[data-testid="stBaseButton-primaryFormSubmit"] [data-testid="stMarkdownContainer"],
[data-testid="stBaseButton-primaryFormSubmit"] p,
[data-testid="stBaseButton-primaryFormSubmit"] span {
 color:#fff!important;background:transparent!important;}
button[kind="secondary"],button[kind="secondaryFormSubmit"],
[data-testid="stBaseButton-secondary"],
[data-testid="stBaseButton-secondaryFormSubmit"] {
 color:#0f2a3d!important;
 background:rgba(255,255,255,.62)!important;
 -webkit-backdrop-filter:blur(8px);backdrop-filter:blur(8px);
 border:1px solid rgba(110,145,170,.45)!important;
 transition:transform .15s ease, box-shadow .15s ease;}
button[kind="secondary"]:hover,button[kind="secondaryFormSubmit"]:hover,
[data-testid="stBaseButton-secondary"]:hover,
[data-testid="stBaseButton-secondaryFormSubmit"]:hover {
 transform:translateY(-1px);box-shadow:0 6px 16px rgba(31,78,110,.12);}
[data-testid="stAlert"] {border-radius:9px;}
.hc-eyebrow {font-size:.8rem;font-weight:600;letter-spacing:.12em;opacity:.7;margin-bottom:.5rem;}
.hc-intro {font-size:1.05rem;opacity:.8;max-width:42rem;line-height:1.8;}
.hc-flow {display:flex;flex-wrap:wrap;gap:.4rem;align-items:center;margin:1.2rem 0;font-size:1rem;}
.hc-flow span {padding:.2rem .1rem;opacity:.85;}
/* 内联文字统计行：项目 · 批次 · 地区与水体 · DeepSeek 状态，一行平铺 */
.hc-inlinestats {font-size:.95rem;line-height:1.9;opacity:.9;margin:.2rem 0 .4rem;overflow-wrap:anywhere;}
/* 溯源状态胶囊：静默常驻的状态丸（圆点颜色随状态），不弹窗、不阻断 */
.hc-provcapsule {display:inline-flex;align-items:center;gap:.45rem;font-size:.85rem;line-height:1.5;
 padding:.22rem .8rem;margin:.1rem 0 .5rem;border-radius:999px;
 background:rgba(255,255,255,.55);border:1px solid rgba(14,116,144,.25);color:#0c4a5e;}
.hc-provdot {width:.55rem;height:.55rem;border-radius:50%;background:#d97706;flex:none;}
.hc-prov-ok .hc-provdot {background:#15803d;}
.hc-prov-pending .hc-provdot {background:#dc2626;}
.hc-provcount {opacity:.65;font-size:.78rem;}
/* v4 毛玻璃吸顶条：半透明白 + blur + 底部细线，滚动时吸附在顶部 */
.hc-glassbar {position:sticky;top:.55rem;z-index:60;opacity:1;
 background:rgba(255,255,255,.68);
 -webkit-backdrop-filter:blur(14px) saturate(1.45);backdrop-filter:blur(14px) saturate(1.45);
 border:1px solid rgba(255,255,255,.8);border-bottom:1px solid rgba(14,116,144,.20);
 border-radius:14px;padding:.5rem 1rem;margin:.2rem 0 .9rem;
 box-shadow:0 10px 30px rgba(31,78,110,.10);}
.hc-statusbar {font-size:.95rem;line-height:1.9;opacity:.85;margin:.2rem 0 .4rem;}
.hc-statusbar .hc-sb-item {white-space:normal;}
.hc-statusbar .hc-sb-label {opacity:.65;font-size:.85rem;margin-right:.35rem;}
.hc-statusbar .hc-sb-badge {font-weight:600;}
/* v4 四步进度条（纯展示）：连线 + 完成打勾 + 当前步渐变高亮 */
.hc-steps {display:flex;align-items:flex-start;margin:.35rem 0 1.05rem;padding:0 .2rem;}
.hc-step {display:flex;flex-direction:column;align-items:center;gap:.34rem;min-width:5.4rem;text-align:center;}
.hc-step-dot {width:30px;height:30px;border-radius:50%;display:flex;align-items:center;justify-content:center;
 font-size:.85rem;font-weight:700;color:#5b7183;background:rgba(255,255,255,.78);
 border:1.5px solid rgba(100,130,150,.45);box-shadow:0 2px 8px rgba(31,78,110,.08);}
.hc-step.done .hc-step-dot {background:linear-gradient(135deg,#0e9490,#2563eb);border-color:transparent;color:#fff;}
.hc-step.now .hc-step-dot {background:linear-gradient(135deg,#06b6c4,#2563eb);border-color:transparent;color:#fff;
 box-shadow:0 6px 16px rgba(37,99,235,.35);}
.hc-step-name {font-size:.86rem;color:#5b7183;white-space:nowrap;}
.hc-step.done .hc-step-name {color:#33617a;}
.hc-step.now .hc-step-name {color:#0b5cad;font-weight:700;}
.hc-step-line {flex:1;height:2px;min-width:1rem;margin-top:15px;border-radius:2px;
 background:linear-gradient(90deg, rgba(14,148,144,.5), rgba(37,99,235,.5));}
.hc-step-line.todo {background:rgba(120,145,165,.32);}
/* v4 评分环（内联 SVG 环形进度圈） */
.hc-rings {display:flex;gap:2.4rem;flex-wrap:wrap;margin:.35rem 0 .55rem;}
.hc-ring {display:flex;flex-direction:column;align-items:center;gap:.28rem;}
.hc-ring-cap {font-size:.9rem;opacity:.85;}
/* KPI 内联统计行的状态柔光小圆点 */
.hc-sdot {display:inline-block;width:.52rem;height:.52rem;border-radius:50%;margin-right:.32rem;}
.hc-sdot.ok {background:#10b981;box-shadow:0 0 0 3px rgba(16,185,129,.18);}
.hc-sdot.warn {background:#f59e0b;box-shadow:0 0 0 3px rgba(245,158,11,.20);}
.hc-sdot.bad {background:#ef4444;box-shadow:0 0 0 3px rgba(239,68,68,.18);}
/* 分节分隔线：极细渐变线（青→蓝→透明） */
.hc-sec-rule {border:none;height:1px;
 background:linear-gradient(90deg, rgba(14,116,144,.5), rgba(37,99,235,.20) 55%, rgba(37,99,235,0));
 margin:.15rem 0 .9rem;}
[data-testid="stDivider"] hr {border:none!important;height:1px;
 background:linear-gradient(90deg, rgba(14,116,144,.35), rgba(37,99,235,.14) 55%, rgba(37,99,235,0));}
/* 表格内的来源文字徽章（纯文字） */
.hc-badge {font-size:.85rem;font-weight:600;white-space:nowrap;}
/* v4 丰富套装：玻璃小块（数据亮点条 / 导出三宫格共用） */
.hc-tile {background:rgba(255,255,255,.62);
 -webkit-backdrop-filter:blur(10px);backdrop-filter:blur(10px);
 border:1px solid rgba(255,255,255,.85);border-radius:14px;
 padding:.65rem .85rem;box-shadow:0 8px 22px rgba(31,78,110,.08);
 min-height:4.8rem;}
.hc-tile-label {font-size:.8rem;font-weight:600;opacity:.68;margin-bottom:.22rem;}
.hc-tile-value {font-size:1.22rem;font-weight:700;line-height:1.35;overflow-wrap:anywhere;}
.hc-tile-sub {font-size:.83rem;opacity:.78;line-height:1.55;}
/* v4 丰富套装：AI 诊断高亮区（带 key 容器，渐变边 + 玻璃底） */
.st-key-hc_ai_zone {
 background:linear-gradient(rgba(255,255,255,.55), rgba(255,255,255,.55)) padding-box,
            linear-gradient(135deg, rgba(8,145,178,.55), rgba(37,99,235,.55)) border-box;
 border:1.5px solid transparent;border-radius:18px;
 padding:.9rem 1.1rem .35rem;margin:.6rem 0 1.2rem;
 box-shadow:0 14px 34px rgba(31,78,110,.10);
 -webkit-backdrop-filter:blur(10px);backdrop-filter:blur(10px);}
img,svg,iframe {max-width:100%;}
/* 表格质感：圆角 + 柔影；静态表表头浅毛玻璃、行 hover 高亮 */
[data-testid="stDataFrame"],[data-testid="stTable"] {max-width:100%;overflow-x:auto;}
[data-testid="stDataFrame"] {border-radius:12px;box-shadow:0 4px 18px rgba(31,78,110,.06);}
[data-testid="stTable"] thead th {background:rgba(255,255,255,.62);
 -webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px);}
[data-testid="stTable"] tbody tr {transition:background .12s ease;}
[data-testid="stTable"] tbody tr:hover {background:rgba(14,116,144,.06);}
@media(max-width:760px){
 [data-testid="stMainBlockContainer"]{padding:3.5rem 1rem 2rem;}
 [data-testid="stHorizontalBlock"]{flex-wrap:wrap;}
 h1{font-size:1.65rem!important;}
 .hc-step{min-width:3.9rem;} .hc-step-name{font-size:.74rem;}
}
@media(max-width:480px){
 .hc-inlinestats{font-size:.88rem;}
 .hc-statusbar{font-size:.88rem;}
 [data-testid="stSidebar"]{min-width:230px;max-width:250px;}
 .hc-rings{gap:1.4rem;}
}
</style>'''
