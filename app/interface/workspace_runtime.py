"""Presentation snapshots and commands over the unchanged, audited services.

Only successful full inspections are cached. Every reuse hashes ALL project
files and the actual backend identity. Writes always use original services,
their locks, integrity checks and expected_revision checks; never a cached gate.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
from pathlib import Path
import stat
import tempfile
from uuid import uuid4

from application.bulk_preparation import bulk_review, prepare_numeric_inputs, structure_review
from application.calculation_codecs import load_verified
from application.calculation_workflow import artifact_current
from application.errors import ValidationError
from application.preparation_workflow import effective_axis
from core.reporting_basis import basis_options_text, resolve_declaration_basis
from application.repository import software_identity
from quality_service import QualityService
from ui_approved_calculation import current_authorizations


class ProjectTreeChanged(ValidationError):
    """An optional cache fingerprint was not a stable readable snapshot."""


log = logging.getLogger(__name__)


def file_tree_identity(root):
    """Content, membership and path identity, including audit/WAL/SHM/locks.

    No timestamp-only shortcut. Unreadable, disappearing, linked or added files
    invalidate reuse. Reads do not connect to SQLite or create project files.
    """
    root = Path(root).resolve()
    if os.name == 'nt' and not str(root).startswith('\\\\?\\'):
        root = Path('\\\\?\\' + str(root))
    h = hashlib.sha256()
    try:
        paths = sorted(root.rglob('*'))
        for p in paths:
            # is_file/is_dir suppress a disappearing sidecar into False/False.
            # lstat instead preserves that race as an unavailable fingerprint.
            info = p.lstat()
            if stat.S_ISLNK(info.st_mode) or p.is_junction() or not p.resolve().is_relative_to(root):
                raise ValidationError('项目含链接，不能复用已核验状态')
            name = p.relative_to(root).as_posix().encode('utf-8')
            h.update(len(name).to_bytes(8, 'big'))
            h.update(name)
            if stat.S_ISREG(info.st_mode):
                h.update(b'file')
                content = p.read_bytes()
                h.update(len(content).to_bytes(8, 'big'))
                h.update(hashlib.sha256(content).digest())
            elif stat.S_ISDIR(info.st_mode):
                h.update(b'directory')
            else:
                raise ValidationError('项目含无法识别的文件类型，请重新核查')
        if paths != sorted(root.rglob('*')):
            raise ProjectTreeChanged('读取时项目文件集合发生变化，不能复用缓存')
    except OSError as exc:
        # No omitted files, ignored sidecars or partial digest. The caller must
        # use the original complete inspection, including its own IO failures.
        raise ProjectTreeChanged('读取时文件暂不可用，不能复用缓存') from exc
    return h.hexdigest()


class VerifiedViewCache:
    def __init__(self):
        self.key = self.view = None

    def clear(self):
        self.key = self.view = None

    def read(self, service, *, force=False):
        root = service.repository.root
        try:
            before = file_tree_identity(root)
        except ProjectTreeChanged:
            self.clear()
            log.info('Project tree changed before cache lookup; using full service inspection.')
            return service.get_project_view(), False
        key = (str(root.resolve()), service.repository.actor,
               software_identity(), before)
        if not force and self.key == key and self.view is not None:
            return copy.deepcopy(self.view), True
        self.clear()
        view = service.get_project_view()
        try:
            after = file_tree_identity(root)
        except ProjectTreeChanged:
            log.info('Project tree changed after full inspection; returning uncached validated view.')
            return view, False
        # An inspect can create SQLite sidecars in the existing implementation.
        # Such a read is returned, but NOT cached under an unverified new state.
        if view.writes_allowed and view.state is not None and after == key[-1]:
            self.key, self.view = key, copy.deepcopy(view)
        return view, False


def preparation(batch):
    """Detached presentation only, derived exclusively from validated state."""
    prep = copy.deepcopy(batch.get('preparation', {}))
    for d in prep.get('input_declarations', []):
        d['effective'] = {axis: effective_axis(d, axis, prep['review_records'])
                          for axis in ('metric', 'unit', 'source_nature', 'reporting_basis')}
    return prep


def input_columns(prep):
    return [d for d in prep.get('input_declarations', []) if d['column_role'] == 'input']


def pending_axes(prep):
    labels = {'metric': '指标', 'unit': '单位', 'source_nature': '来源'}
    pending = [f"{d['column_letter']} · {d['metric_selection'] or '未映射'}：{label}待确认"
               for d in input_columns(prep) for axis, label in labels.items()
               if d['effective'].get(axis) is None]
    # B2: 表头带非离子基准标记但未正式声明基准的列阻断正式计算，
    # 提示指名列、证据与可选值；无标记敏感离子走低置信度警告身份，不在此阻断。
    for d in input_columns(prep):
        resolved = resolve_declaration_basis(
            d, prep.get('review_records', []), d['effective'].get('reporting_basis'))
        if resolved['blocking']:
            pending.append(
                f"{d['column_letter']} · {d['metric_selection']}：报告基准未解析"
                f"（{resolved['evidence']}），请声明基准，可选 "
                f"{basis_options_text(d['metric_selection'])}")
    return pending


def qc_review_status(state, batch_id, object_id, *, branch=None):
    """Explain an existing QC selection. Never moves pointers or grants permission."""
    import quality_dependencies as qc
    quality = state['batches'][batch_id].get('quality') or {}
    item = quality.get('artifacts', {}).get(object_id)
    if not item or item.get('kind') != 'quality':
        return dict(selected=False, branch=None, branch_matches=False,
                    approved=False, inputs_match=False, usable=False,
                    notice='QC 对象不存在或类型不符，禁止生成诊断。')
    identity = qc.semantic_identity()
    approved = qc.acceptance_status(identity)['status'] == 'accepted'
    selected = quality.get('current', {}).get('quality') == object_id
    actual = item['request'].get('branch')
    branch_matches = actual in ('raw', 'corrected') and branch in (None, actual)
    binding = item.get('binding') or {}
    inputs_match = (item.get('object_id') == object_id and item.get('batch_id') == batch_id
                    and binding.get('quality_object_id') == object_id
                    and binding.get('project_id') == item.get('project_id')
                    and binding.get('branch') == actual and binding.get('batch_id') == batch_id
                    and binding.get('dependencies') == item.get('dependencies')
                    and qc.artifact_matches_inputs(state, batch_id, item, identity))
    problems = []
    if not selected:
        problems.append('所选对象与当前QC指针不符。')
    if not inputs_match:
        problems.append('QC 已失效或绑定不符，请核对输入、配置、分支与计算版本。')
    if not branch_matches:
        problems.append(f'对象分支为 {actual}，不符合此处的 {branch or "有效"} 分支要求。')
    if not approved:
        problems.append('运行身份尚未核准。')
    return dict(selected=selected, branch=actual, branch_matches=branch_matches,
                inputs_match=inputs_match, approved=approved, usable=not problems,
                notice=''.join(problems))


def selected_cbe(view, batch_id):
    """Never fall back to another batch or to the latest historical object."""
    if view.state is None or batch_id not in view.state['batches']:
        return None
    analysis = view.state['batches'][batch_id].get('analysis', {})
    oid = analysis.get('current', {}).get('cbe')
    a = analysis.get('artifacts', {}).get(oid)
    if not a or a.get('kind') != 'cbe' or a.get('status') != 'completed' or a.get('outcome') != 'completed':
        return None
    if not artifact_current(view.state, a):
        return None
    return {'object_id': oid, 'artifact': a, 'result': load_verified(a['value'])}


def batch_label(batch_id, batch):
    mapping = batch.get('preparation', {}).get('mapping') or {}
    count = mapping.get('sample_row_count')
    suffix = f' · {count} 个样品' if count is not None else ' · 待核对'
    return batch['source']['filename'] + suffix + ' · ' + batch_id[:8]


def snapshot_table(batch, limit=12):
    snap = batch.get('import_parse', {}).get('snapshot')
    if not snap:
        return []
    return [{'Excel行': i + 1, **{str(j + 1): c.get('formula') or c.get('raw_text', '')
                                for j, c in enumerate(row)}}
            for i, row in enumerate(snap['cells'][:limit])]


def save_structure(service, batch_id, body, *, expected_revision):
    preview = service.preview_preparation(batch_id, body)
    return service.save_mapping_review(batch_id, structure_review(preview),
        command_id=str(uuid4()), expected_revision=expected_revision)


def declare_inputs(service, view, batch_id, *, units, mode, provider, reason, acknowledged,
                   bases=None, column_modes=None, basis_override_reasons=None):
    """保存单位/基准/来源。column_modes 可逐列覆盖本批共同来源模式
    （measured/external/synthetic），使公式派生列走外部批准、其余列
    保持实测声明，不再整批一刀切（批 06 / B02）。"""
    if acknowledged is not True:
        raise ValidationError('请先核对并勾选本次确认内容')
    prep = preparation(view.state['batches'][batch_id])
    columns = [d['column_index'] for d in input_columns(prep)]
    if not columns or set(units) != set(columns) or any(v is None for v in units.values()):
        raise ValidationError('每个输入列都需要明确选择单位；未知单位不能默认填入')
    modes = {c: (column_modes or {}).get(c, mode) for c in columns}
    if any(m not in ('measured', 'external', 'synthetic') for m in modes.values()):
        raise ValidationError('请明确本批数据的来源性质')
    bases = bases or {}
    basis_override_reasons = basis_override_reasons or {}
    revision = view.revision_id
    result = None
    measured_cols = [c for c in columns if modes[c] == 'measured']
    if measured_cols:
        body = bulk_review(
            prep, measured_cols, {c: units[c] for c in measured_cols}, 'measured',
            bases={c: bases[c] for c in measured_cols if c in bases},
            basis_override_reasons={c: basis_override_reasons[c]
                                    for c in measured_cols
                                    if c in basis_override_reasons})
        result = service.save_mapping_review(batch_id, body, command_id=str(uuid4()),
                                             expected_revision=revision)
        revision = result.revision_id
    for group_mode in ('external', 'synthetic'):
        group = [c for c in columns if modes[c] == group_mode]
        if not group:
            continue
        g_provider, g_reason = provider, reason
        if group_mode == 'synthetic':
            g_provider = g_provider.strip() or '模拟数据提供者'
            g_reason = '模拟/测试数据，非原始实测；' + g_reason
        result = service.approve_external_inputs(
            batch_id, columns=group, units={c: units[c] for c in group},
            bases={c: bases[c] for c in group if c in bases},
            basis_override_reasons={c: basis_override_reasons[c] for c in group
                                    if c in basis_override_reasons},
            provider=g_provider, note=g_reason, acknowledged=True,
            # R11：模拟身份结构化登记，不再靠备注前缀识别。
            source_classification='synthetic' if group_mode == 'synthetic'
            else 'externally_processed',
            command_id=str(uuid4()), expected_revision=revision)
        revision = result.revision_id
    return result


def prepare_inputs(service, view, batch_id):
    prep = preparation(view.state['batches'][batch_id])
    if pending_axes(prep):
        raise ValidationError('单位或来源尚未确认，请先完成核对')
    if current_authorizations(prep, view.project_id, batch_id):
        return service.prepare_approved_inputs(batch_id, expected_revision=view.revision_id)
    return prepare_numeric_inputs(service, batch_id, expected_revision=view.revision_id)


def _check_input_path(path):
    """Inspect components before making directories, including a dangling leaf."""
    parts = path.absolute()
    for component in (*reversed(parts.parents), parts):
        try:
            info = component.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(info.st_mode) or component.is_junction():
            raise ValidationError('输入路径含符号链接或目录联接，拒绝写入')


def _write_new_input(path, write):
    _check_input_path(path)
    try:
        fh = path.open('xb')
    except FileExistsError as exc:
        raise ValidationError('不覆盖已存在的输入文件') from exc
    created = None
    try:
        with fh:
            created = os.fstat(fh.fileno())
            write(fh)
            fh.flush()
            os.fsync(fh.fileno())
    except Exception:
        # Never remove a file created by someone else, including a replacement.
        try:
            if created is not None and os.path.samestat(created, path.lstat()):
                path.unlink()
        except FileNotFoundError:
            pass
        raise


def create_demo_file(target, *, variant=False):
    """Explicit synthetic fixture, with distinct IDs and CBE in variant B.

    批 11 排他创建（xb）：同名文件、悬空符号链接一律拒绝，绝不
    跟随链接写穿到别处，也不覆盖/删除无关文件；失败只清理自己
    刚排他创建的文件。
    """
    from openpyxl import Workbook
    p = Path(target)
    _check_input_path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = 'water'
    ws.append(['样品编号', 'Na', 'K', 'Ca', 'Mg', 'HCO3', 'Cl', 'SO4', 'NO3', 'F', 'TDS', 'pH', 'EC', 'TEMP'])
    for n in (1, 2):
        ws.append([f"DEMO-{'B' if variant else 'A'}{n}", 300 if variant else 100,
                   5, 60, 20, 300, 90, 80, 10, 1, 700, 7.2, 1100, 19])
    _write_new_input(p, wb.save)
    return p


def stage_uploaded_file(upload_name, data, base_dir):
    """把上传文件写成暂存副本并返回其路径（批 11）。

    原件在用户电脑上不被触碰；暂存副本位于 base_dir 下新建的
    uuid 文件夹内（排他建夹+排他建文件），只保留原始文件名
    （basename），路径成分一律剥离，空名/./.. 拒绝。登记时后端
    再把副本复制进项目并记录原始文件名与哈希，原件/暂存/项目
    副本三者可区分。
    """
    name = Path(str(upload_name or '').replace('\\', '/')).name
    if not name or name in ('.', '..'):
        raise ValidationError('上传文件名无效，未暂存')
    folder = Path(base_dir) / uuid4().hex
    _check_input_path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    target = folder / name
    try:
        _write_new_input(target, lambda fh: fh.write(data))
    except Exception:
        # Preserve any foreign entry left in this freshly created directory.
        if not folder.is_symlink() and not folder.is_junction() and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
        raise
    return target


def read_local_preferences(target):
    try:
        data = json.loads(Path(target).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def local_preferences_corrupt(target):
    """偏好文件存在但不可解析/非 dict 时返回错误说明，否则 None。"""
    p = Path(target)
    if not p.exists() and not p.is_symlink():
        return None
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
    except Exception as exc:
        return f'{p}：{type(exc).__name__}: {exc}'
    if not isinstance(data, dict):
        return f'{p}：内容不是设置对象'
    return None


def write_local_preferences(target, value):
    """App navigation only; never written into the scientific project.

    批 11：既有偏好文件损坏时拒绝覆盖（保留原文件供修复，不静默
    丢弃其他设置）；写入走同目录排他临时文件+replace，目标是
    符号链接时替换链接本身、不写穿链接目标。
    """
    p = Path(target)
    corrupt = local_preferences_corrupt(p)
    if corrupt:
        raise ValidationError('本地偏好文件已损坏，未覆盖原文件：' + corrupt
                              + '。请修复或手动删除该文件后重试。')
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + '.' + uuid4().hex + '.tmp')
    try:
        with tmp.open('xb') as fh:
            fh.write(json.dumps(value, ensure_ascii=False, indent=2).encode('utf-8'))
            fh.flush()
            os.fsync(fh.fileno())
        tmp.replace(p)
    finally:
        tmp.unlink(missing_ok=True)


def save_export_to_folder(service, export_id, *, expected_revision, destination):
    """Materialize a checked package and its existing receipt outside projects.

    No export publication, calculation, or new audit event. Existing output is
    reused only if every byte matches; conflicting files are never overwritten.
    """
    from application import storage
    from batch5.verify_bundle import verify_bundle

    storage.uuid_text(export_id)
    base = Path(destination).expanduser().resolve()
    target = base / ('HydroChem_' + export_id)
    for protected in (service.repository.root.resolve(), Path(__file__).resolve().parents[1]):
        resolved = target.resolve()
        if resolved.is_relative_to(protected) or protected.is_relative_to(resolved):
            raise ValidationError('结果副本必须保存到项目及程序文件夹之外')
    if target.is_symlink() or target.is_junction():
        raise ValidationError('结果保存位置不能是链接')
    download = service.read_download(export_id, expected_revision=expected_revision)
    receipt = service.get_publication_receipt(export_id, expected_revision=expected_revision)
    record = download['status']['record']
    verification = verify_bundle(download['data'], expected_package_sha=download['sha256'],
                                 expected_manifest_sha=record['manifest']['sha256'], receipt=receipt)
    verification = {k: v for k, v in verification.items() if k != 'manifest'}
    files = {
        '水样分析结果.zip': download['data'],
        '发布回执.json': json.dumps(receipt, ensure_ascii=False, sort_keys=True, indent=2).encode('utf-8'),
        'SHA256.txt': (download['sha256'] + '  水样分析结果.zip\r\n').encode('utf-8'),
    }
    if base.exists() and not base.is_dir():
        raise ValidationError('结果保存位置的父路径是文件，不是文件夹；请选择其他文件夹')
    reused = target.exists() or target.is_symlink()
    if reused:
        # 批 11：复用副本必须是真实文件，符号链接/junction 指向的
        # 别处文件不冒充本副本（原件与暂存副本须可区分）。
        if target.is_symlink() or target.is_junction() or not target.is_dir() or any(
                (target / name).is_symlink() or (target / name).is_junction()
                or not (target / name).is_file()
                or (target / name).read_bytes() != data
                for name, data in files.items()):
            raise ValidationError('保存位置已有不同或不完整文件，未覆盖；请选择其他文件夹')
    else:
        base.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix='.hydrochem-save-', dir=base))
        try:
            for name, data in files.items():
                with (stage / name).open('xb') as out:
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
            if hashlib.sha256((stage / '水样分析结果.zip').read_bytes()).hexdigest() != download['sha256']:
                raise ValidationError('结果副本写入核验失败，未发布保存文件夹')
            if target.exists() or target.is_symlink():
                raise ValidationError('保存位置在写入期间被占用，未覆盖；请选择其他文件夹')
            stage.rename(target)
        finally:
            if stage.exists():
                # Only our three flat staging files, never recursive cleanup.
                for name in files:
                    (stage / name).unlink(missing_ok=True)
                stage.rmdir()
    return {'directory': str(target), 'package_path': str(target / '水样分析结果.zip'),
            'receipt_path': str(target / '发布回执.json'), 'sha256': download['sha256'],
            'verification': verification, 'reused': reused}
