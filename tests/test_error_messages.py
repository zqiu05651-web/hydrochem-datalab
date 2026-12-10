"""报错人话化（展示层改写）契约测试。

关键不变式：quality_service.py 等文件被 QC 语义注册表按 sha256 钉死，
服务层原文一字不能改 —— 改写只能发生在界面展示层（error_messages）。
本测试同时锁定：① 注册表里的 quality_service.py 摘要与文件现状一致
（即原文未被改动）；② 人话改写在用户实际撞上的文案上生效；
③ 未收录文案原样透传，不误伤其他报错。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "app" / "interface"))

from error_messages import humanize_error  # noqa: E402


def test_quality_service_bytes_still_match_qc_registry():
    registry = json.loads((ROOT / "app" / "QC_EXTENSION_REGISTRY.json")
                          .read_text(encoding="utf-8"))
    row = next(r for r in registry["files"]
               if r["path"] == "interface/quality_service.py")
    data = (ROOT / "app" / "interface" / "quality_service.py").read_bytes()
    assert len(data) == row["bytes"]
    assert hashlib.sha256(data).hexdigest() == row["sha256"]
    # 服务层原文保持不变（改写只在展示层）
    assert "科学证明需非重复的目标核实引用" in data.decode("utf-8")


def test_headline_message_is_humanized():
    out = humanize_error("科学证明需非重复的目标核实引用")
    assert "科学证明" not in out
    assert "检测限与特殊问题" in out and "依据正式核实" in out


def test_other_evidence_messages_are_humanized():
    assert "去掉重复项" in humanize_error("核实引用重复")
    assert "正式核实记录" in humanize_error("来源证明缺少当前目标有效正式核实记录")
    assert "不能核实" in humanize_error("外部登记/授权或无效记录不能核实为修正证明")
    assert "哈希对不上" in humanize_error("证据不存在或SHA不匹配")


def test_unknown_message_passes_through():
    assert humanize_error("某个未收录的报错") == "某个未收录的报错"
    assert humanize_error("") == ""


def test_prefix_match_keeps_suffix():
    out = humanize_error("核实引用重复（第 2 项）")
    assert out.startswith("同一份证据被重复选择了")
    assert "（第 2 项）" in out
