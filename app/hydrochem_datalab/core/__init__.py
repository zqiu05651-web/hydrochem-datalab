"""HydroChem DataLab 计算内核。

本包**不得** import streamlit / plotly / matplotlib 等 UI 或绘图库：
界面层（app.py、pages/）只调用这里，反向依赖一律禁止。
"""

from core.constants import APP_NAME, APP_NAME_ZH, APP_VERSION, IONS, REQUIRED_IONS

__all__ = ["APP_NAME", "APP_NAME_ZH", "APP_VERSION", "IONS", "REQUIRED_IONS", "__version__"]
__version__ = APP_VERSION