"""Canonical JSON, immutable records and bounded Windows sharing-error retries."""
from __future__ import annotations

import errno
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from uuid import UUID

from .errors import ValidationError


def canonical_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def digest_bytes(content):
    return hashlib.sha256(content).hexdigest()


def file_sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValidationError("JSON 含重复字段")
            result[key] = value
        return result
    return json.loads(Path(path).read_bytes().decode("utf-8"), object_pairs_hook=unique,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValidationError(value)))


def uuid_text(value):
    if not isinstance(value, str):
        raise ValidationError("命令与版本编号必须为 UUID 文本")
    try:
        result = str(UUID(value))
    except ValueError as exc:
        raise ValidationError("命令与版本编号必须为 UUID 文本") from exc
    if value != result:
        raise ValidationError("UUID 必须使用标准小写格式")
    return result


def local_path(value):
    path = Path(value).expanduser().resolve()
    if str(path).startswith("\\\\"):
        raise ValidationError("首版仅支持本机磁盘，请选择本机目录")
    return path


def relative_file(root, name):
    if not isinstance(name, str) or Path(name).is_absolute() or ".." in Path(name).parts:
        raise ValidationError("项目内文件路径无效")
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValidationError("项目内文件超出项目目录")
    return path


def write_new_json(path, value):
    content = canonical_bytes(value)
    with Path(path).open("xb") as out:
        out.write(content)
        out.flush()
        os.fsync(out.fileno())
    if Path(path).read_bytes() != content:
        raise OSError("新记录复读验证失败")


def replace_file(source, target, *, attempts=4, interval=0.05):
    """Same-directory os.replace only; never delete the old target first."""
    if Path(source).parent.resolve() != Path(target).parent.resolve():
        raise ValidationError("替换临时文件必须与目标处于同一目录")
    if type(attempts) is not int or not 1 <= attempts <= 10 or not 0 <= interval <= 0.2:
        raise ValidationError("替换重试参数超出有限短间隔范围")
    for attempt in range(attempts):
        try:
            os.replace(source, target)
            return
        except OSError as exc:
            transient = (isinstance(exc, PermissionError) or
                         (exc.winerror if hasattr(exc, "winerror") else None) in (5, 32, 33) or
                         exc.errno in (errno.EACCES, errno.EBUSY))
            if not transient or attempt == attempts - 1:
                raise
            time.sleep(interval)


def atomic_json(path, value):
    path = Path(path)
    content = canonical_bytes(value)
    fd, name = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        if temp.read_bytes() != content or canonical_bytes(read_json(temp)) != content:
            raise OSError("临时文件复读验证失败")
        replace_file(temp, path)
    finally:
        temp.unlink(missing_ok=True)
