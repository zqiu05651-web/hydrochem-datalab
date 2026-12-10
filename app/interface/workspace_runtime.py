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
                          for axis in ('metric', 'unit', 'source_nature')}
    return prep


def input_columns(prep):
    return [d for d in prep.get('input_declarations', []) if d['column_role'] == 'input']


def pending_axes(prep):
    labels = {'metric': '指标', 'unit': '单位', 'source_nature': '来源'}
    return [f"{d['column_letter']} · {d['metric_selection'] or '未映射'}：{label}待确认"
            for d in input_columns(prep) for axis, label in labels.items()
            if d['effective'].get(axis) is None]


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


def declare_inputs(service, view, batch_id, *, units, mode, provider, reason, acknowledged):
    if acknowledged is not True:
        raise ValidationError('请先核对并勾选本次确认内容')
    prep = preparation(view.state['batches'][batch_id])
    columns = [d['column_index'] for d in input_columns(prep)]
    if not columns or set(units) != set(columns) or any(v is None for v in units.values()):
        raise ValidationError('每个输入列都需要明确选择单位；未知单位不能默认填入')
    if mode == 'measured':
        body = bulk_review(prep, columns, units, 'measured')
        return service.save_mapping_review(batch_id, body, command_id=str(uuid4()),
                                           expected_revision=view.revision_id)
    if mode not in ('external', 'synthetic'):
        raise ValidationError('请明确本批数据的来源性质')
    if mode == 'synthetic':
        provider = provider.strip() or '模拟数据提供者'
        reason = '模拟/测试数据，非原始实测；' + reason
    return service.approve_external_inputs(batch_id, columns=columns, units=units,
        provider=provider, note=reason, acknowledged=True, command_id=str(uuid4()),
        expected_revision=view.revision_id)


def prepare_inputs(service, view, batch_id):
    prep = preparation(view.state['batches'][batch_id])
    if pending_axes(prep):
        raise ValidationError('单位或来源尚未确认，请先完成核对')
    if current_authorizations(prep, view.project_id, batch_id):
        return service.prepare_approved_inputs(batch_id, expected_revision=view.revision_id)
    return prepare_numeric_inputs(service, batch_id, expected_revision=view.revision_id)


def create_demo_file(target, *, variant=False):
    """Explicit synthetic fixture, with distinct IDs and CBE in variant B."""
    from openpyxl import Workbook
    p = Path(target)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        raise ValidationError('不覆盖已存在的模拟输入文件')
    wb = Workbook()
    ws = wb.active
    ws.title = 'water'
    ws.append(['样品编号', 'Na', 'K', 'Ca', 'Mg', 'HCO3', 'Cl', 'SO4', 'NO3', 'F', 'TDS', 'pH', 'EC', 'TEMP'])
    for n in (1, 2):
        ws.append([f"DEMO-{'B' if variant else 'A'}{n}", 300 if variant else 100,
                   5, 60, 20, 300, 90, 80, 10, 1, 700, 7.2, 1100, 19])
    wb.save(p)
    return p


def read_local_preferences(target):
    try:
        data = json.loads(Path(target).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def write_local_preferences(target, value):
    """App navigation only; never written into the scientific project."""
    p = Path(target)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + '.' + uuid4().hex + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(p)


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
    reused = target.exists()
    if reused:
        if not target.is_dir() or any(not (target / name).is_file() or (target / name).read_bytes() != data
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
