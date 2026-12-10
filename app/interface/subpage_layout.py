"""Shared layout helpers for the HydroChem detail subpages (4-8).

Frontend only: these helpers render a document-flow layout (banner,
inline text statistics and flat sections separated by hairline rules).
They hold no project state, call no backend and define no business
logic, so pages keep their existing call contracts, widget keys and
session_state semantics.

Colours are never hard-coded here: the base stylesheet comes from
``workspace_theme.CSS`` (transparent backgrounds + inherited text
colour), so Streamlit's Light / Dark / System theme switch keeps
full contrast.
"""
from contextlib import contextmanager
from html import escape

import streamlit as st

EXTRA_CSS = '''<style>
/* 子页 4-8 文档流版式：居中单列、标题分节 + 渐变细分隔线、表格干净化；
   v4 视觉层（背景光晕/水纹、毛玻璃吸顶条）来自 workspace_theme.CSS */
[data-testid="stMainBlockContainer"] {max-width:980px;}
.hc-subpage-note {font-size:.92rem;opacity:.75;line-height:1.7;margin:.2rem 0 .6rem;}
.hc-inlinestats {font-size:.95rem;line-height:1.9;opacity:.9;margin:.2rem 0 .4rem;
 overflow-wrap:anywhere;}
.hc-sec-rule {border:none;height:1px;
 background:linear-gradient(90deg, rgba(14,116,144,.5), rgba(37,99,235,.20) 55%, rgba(37,99,235,0));
 margin:.15rem 0 .9rem;}
.hc-statusbar .hc-sb-item {overflow-wrap:anywhere;}
[data-testid="stJson"],[data-testid="stDataFrame"],[data-testid="stTable"] {max-width:100%;overflow-x:auto;}
[data-testid="stHorizontalBlock"] {flex-wrap:wrap;}
@media(max-width:760px){
 [data-testid="stHorizontalBlock"]{flex-wrap:wrap;}
}
@media(max-width:480px){
 .hc-intro{font-size:.95rem;}
 .hc-inlinestats{font-size:.88rem;}
}
</style>'''


def subpage_css():
    """Inject the workspace base stylesheet plus the subpage additions."""
    try:
        from workspace_theme import CSS as _BASE_CSS
    except Exception:
        _BASE_CSS = ''
    st.markdown(_BASE_CSS + EXTRA_CSS, unsafe_allow_html=True)


def page_banner(eyebrow, title, subtitle=None):
    """Unified page head: eyebrow label, title and one-line description."""
    st.markdown(f'<div class="hc-eyebrow">{escape(str(eyebrow))}</div>',
                unsafe_allow_html=True)
    st.title(title)
    if subtitle:
        st.markdown(f'<div class="hc-intro">{escape(str(subtitle))}</div>',
                    unsafe_allow_html=True)


def status_strip(items):
    """Inline text statistics on a frosted-glass sticky bar (v4).

    Text contract unchanged: '项目 X · 批次 Y · 操作者 Z'.
    """
    text = ' · '.join(f'{escape(str(label))} {escape(str(value))}'
                      for label, value in items)
    st.markdown(f'<div class="hc-inlinestats hc-glassbar">{text}</div>',
                unsafe_allow_html=True)


@contextmanager
def section_card(title, caption=None, *, key=None):
    """Document-flow section: heading + hairline rule + flat content.

    The title text is rendered unchanged; there is no bordered box.
    ``key`` is accepted for call-site compatibility and ignored.
    """
    st.subheader(title)
    st.markdown('<hr class="hc-sec-rule">', unsafe_allow_html=True)
    if caption:
        st.caption(caption)
    yield
