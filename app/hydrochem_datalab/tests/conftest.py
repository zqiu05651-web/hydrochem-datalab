"""pytest 公共配置：项目根目录入 sys.path；把临时目录改到工作区内。

本机沙箱把系统临时目录下的 pytest 运行目录设为不可写，
因此用工作区内的 ``tests/_tmp_pytest`` 覆盖 ``tmp_path`` 夹具，
行为与 pytest 原生一致（每个用例一个独立目录，用完即删）。
"""

import shutil
import sys
import uuid
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

_TMP_ROOT = Path(__file__).resolve().parent / "_tmp_pytest"


@pytest.fixture
def tmp_path():
    _TMP_ROOT.mkdir(parents=True, exist_ok=True)
    path = _TMP_ROOT / f"case-{uuid.uuid4().hex}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)