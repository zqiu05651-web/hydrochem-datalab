"""SQLite authority, append-only events, independent exports and external checkpoints."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from uuid import uuid4

from .model import (
    GENESIS, AuditEvent, StoredAuditEvent, AuditVerificationResult, AuditCheckpoint,
    CheckpointVerificationResult, FullAuditExportResult, AuditExcerptResult,
    AuditValidationError, DuplicateAuditEventError, AuditEventNotFound,
    AuditWriteError, AuditQueryError, AuditIntegrityError, AuditCheckpointError,
    canonical, digest, hash_text, timestamp_text, uuid_text, utc_now,
)


class AuditStore:
    def __init__(self, path, *, busy_timeout_ms=5000):
        if str(path) == ':memory:': raise AuditValidationError("Persistent explicit path required")
        self.path = Path(path).resolve()
        if type(busy_timeout_ms) is not int or busy_timeout_ms < 0:
            raise AuditValidationError("Invalid busy timeout")
        self.busy_timeout_ms = busy_timeout_ms
        try:
            with self._connection() as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.executescript('''
                    CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS events(
                        sequence INTEGER PRIMARY KEY CHECK(sequence>0),
                        event_id TEXT NOT NULL UNIQUE,
                        audit_run_id TEXT NOT NULL,
                        event_type TEXT NOT NULL, status TEXT NOT NULL, timestamp TEXT NOT NULL,
                        actor TEXT NOT NULL, project_id TEXT, batch_id TEXT,
                        parent_event_id TEXT REFERENCES events(event_id),
                        payload TEXT NOT NULL, previous_event_hash TEXT NOT NULL, event_hash TEXT NOT NULL
                    );
                    CREATE UNIQUE INDEX IF NOT EXISTS one_start ON events(audit_run_id)
                        WHERE event_type='run_started';
                    CREATE UNIQUE INDEX IF NOT EXISTS one_end ON events(audit_run_id)
                        WHERE event_type='run_completed';
                    CREATE INDEX IF NOT EXISTS run_lookup ON events(audit_run_id, sequence);
                    CREATE INDEX IF NOT EXISTS type_lookup ON events(event_type, sequence);
                    CREATE INDEX IF NOT EXISTS time_lookup ON events(timestamp, sequence);
                    CREATE TABLE IF NOT EXISTS event_samples(
                        sequence INTEGER NOT NULL REFERENCES events(sequence), sample_id TEXT NOT NULL,
                        PRIMARY KEY(sequence, sample_id)
                    );
                    CREATE INDEX IF NOT EXISTS sample_lookup ON event_samples(sample_id, sequence);
                    CREATE TABLE IF NOT EXISTS checkpoint_receipts(
                        checkpoint_id TEXT PRIMARY KEY, payload_hash TEXT NOT NULL
                    );
                ''')
                if conn.execute("SELECT value FROM metadata WHERE key='database_id'").fetchone() is None:
                    conn.execute("INSERT OR IGNORE INTO metadata VALUES ('database_id',?)", (str(uuid4()),))
                # Version 2 formalizes the already hash-covered sample index. Older stores
                # are migrated in place from immutable payloads; event rows/hashes are untouched.
                version = conn.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
                if version is None or int(version[0]) < 2:
                    conn.execute('BEGIN IMMEDIATE')
                    for row in conn.execute('SELECT sequence,payload FROM events ORDER BY sequence'):
                        try:
                            payload = json.loads(row['payload'])
                            samples = tuple(sorted(set(payload.get('sample_ids', ()))))
                        except (ValueError, TypeError, AttributeError) as exc:
                            raise AuditIntegrityError('Cannot migrate malformed event sample index') from exc
                        current = tuple(r[0] for r in conn.execute(
                            'SELECT sample_id FROM event_samples WHERE sequence=? ORDER BY sample_id',
                            (row['sequence'],)))
                        if current and current != samples:
                            raise AuditIntegrityError('Existing event-sample index conflicts with payload')
                        if not current and samples:
                            conn.executemany('INSERT INTO event_samples VALUES (?,?)',
                                             [(row['sequence'], sample) for sample in samples])
                    conn.execute("INSERT OR REPLACE INTO metadata VALUES ('schema_version','2')")
                elif version[0] != '2':
                    raise AuditIntegrityError(f'Unsupported audit schema version: {version[0]}')
                conn.commit()
        except sqlite3.Error as exc: raise AuditWriteError("Cannot initialize audit store") from exc

    @contextmanager
    def _connection(self):
        conn = sqlite3.connect(self.path, timeout=self.busy_timeout_ms / 1000, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            yield conn
        finally:
            conn.close()

    def _commit(self, conn):
        conn.commit()

    @staticmethod
    def _database_id(conn):
        return conn.execute("SELECT value FROM metadata WHERE key='database_id'").fetchone()[0]

    def start_run(self, *, actor, project_id=None, batch_id=None):
        run = str(uuid4())
        self.append_event(AuditEvent(audit_run_id=run, event_type="run_started", actor=actor,
                                    action="start audit run", status="started",
                                    project_id=project_id, batch_id=batch_id))
        return run

    def end_run(self, audit_run_id, *, status, details=None):
        if status not in {"success", "failed", "blocked"}:
            raise AuditValidationError("Final status must be success, failed or blocked")
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM events WHERE audit_run_id=? AND event_type='run_started'",
                               (audit_run_id,)).fetchone()
            if row is None: raise AuditValidationError("Unknown audit run")
            start = self._decode(conn, row)
        return self.append_event(AuditEvent(
            audit_run_id=audit_run_id, event_type="run_completed", actor=start.actor,
            action="end audit run", status=status, details=details or {},
            parent_event_id=start.event_id, project_id=start.project_id, batch_id=start.batch_id,
        ))

    def append_event(self, event):
        return self.append_events((event,))[0]

    def append_events(self, events):
        """Atomically append an ordered event group; earlier group members may be parents."""
        events = tuple(events)
        if not events:
            return ()
        if any(type(event) is not AuditEvent for event in events):
            raise AuditValidationError("Expected caller AuditEvent values")
        if len({event.event_id for event in events}) != len(events):
            raise DuplicateAuditEventError("Duplicate event_id within batch")
        try:
            with self._connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                appended = {}
                ended_runs = set()
                for event in events:
                    if conn.execute("SELECT 1 FROM events WHERE event_id=?", (event.event_id,)).fetchone():
                        raise DuplicateAuditEventError(event.event_id)
                    start = conn.execute("SELECT * FROM events WHERE audit_run_id=? AND event_type='run_started'",
                                         (event.audit_run_id,)).fetchone()
                    if event.event_type == 'run_started':
                        if start is not None or event.parent_event_id is not None:
                            raise AuditValidationError("Run already started or invalid start parent")
                    elif start is None and event.audit_run_id not in {
                            e.audit_run_id for e in appended.values() if e.event_type == 'run_started'}:
                        raise AuditValidationError("Run has not started")
                    if event.audit_run_id in ended_runs or conn.execute(
                            "SELECT 1 FROM events WHERE audit_run_id=? AND event_type='run_completed'",
                            (event.audit_run_id,)).fetchone():
                        raise AuditValidationError("Run already ended; duplicate completion refused")
                    if event.parent_event_id:
                        prior = appended.get(event.parent_event_id)
                        parent = (conn.execute("SELECT * FROM events WHERE event_id=?",
                                               (event.parent_event_id,)).fetchone())
                        if prior is None and (parent is None or parent['audit_run_id'] != event.audit_run_id):
                            raise AuditValidationError("Parent must already exist in the same run")
                        if prior is not None and prior.audit_run_id != event.audit_run_id:
                            raise AuditValidationError("Parent must be in the same run")
                        if parent is not None: self._decode(conn, parent)
                    tail = conn.execute("SELECT * FROM events ORDER BY sequence DESC LIMIT 1").fetchone()
                    if tail is not None: self._decode(conn, tail)
                    seq, prev = (tail['sequence'] + 1, tail['event_hash']) if tail else (1, GENESIS)
                    payload = canonical({**event.to_dict(), "sequence": seq, "previous_event_hash": prev})
                    hashed = digest(payload)
                    conn.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                        seq, event.event_id, event.audit_run_id, event.event_type, event.status,
                        event.timestamp, event.actor, event.project_id, event.batch_id,
                        event.parent_event_id, payload, prev, hashed,
                    ))
                    conn.executemany("INSERT INTO event_samples VALUES (?,?)", [(seq, s) for s in event.sample_ids])
                    stored = StoredAuditEvent(event, seq, prev, hashed)
                    appended[event.event_id] = stored
                    if event.event_type == 'run_completed': ended_runs.add(event.audit_run_id)
                self._commit(conn)
                return tuple(appended[event.event_id] for event in events)
        except sqlite3.Error as exc: raise AuditWriteError("Audit append rolled back") from exc

    @staticmethod
    def _decode(conn, row):
        try:
            data = json.loads(row['payload'])
            if canonical(data) != row['payload'] or digest(row['payload']) != row['event_hash']:
                raise AuditIntegrityError("Noncanonical payload or incorrect event hash")
            if data.pop('sequence') != row['sequence'] or data.pop('previous_event_hash') != row['previous_event_hash']:
                raise AuditIntegrityError("Stored chain fields conflict with payload")
            event = AuditEvent.from_dict(data)
            for name in ('event_id', 'audit_run_id', 'event_type', 'status', 'timestamp', 'actor',
                         'project_id', 'batch_id', 'parent_event_id'):
                if getattr(event, name) != row[name]:
                    raise AuditIntegrityError(f"Retrieval column mismatch: {name}")
            samples = tuple(r[0] for r in conn.execute(
                "SELECT sample_id FROM event_samples WHERE sequence=? ORDER BY sample_id", (row['sequence'],)))
            if samples != event.sample_ids: raise AuditIntegrityError("Sample index differs from payload")
            if canonical({**event.to_dict(), 'sequence': row['sequence'],
                          'previous_event_hash': row['previous_event_hash']}) != row['payload']:
                raise AuditIntegrityError("Payload normalization mismatch")
            return StoredAuditEvent(event, row['sequence'], row['previous_event_hash'], row['event_hash'])
        except (ValueError, TypeError, KeyError, AuditValidationError) as exc:
            raise AuditIntegrityError("Malformed stored event") from exc

    def _verify(self, conn):
        count, prev, seen, runs, ended, starts = 0, GENESIS, {}, set(), set(), {}
        for row in conn.execute("SELECT * FROM events ORDER BY sequence"):
            try:
                stored = self._decode(conn, row)
                if stored.sequence != count + 1 or stored.previous_event_hash != prev:
                    raise AuditIntegrityError("Sequence gap or predecessor mismatch")
                e = stored.event
                if e.parent_event_id and seen.get(e.parent_event_id) != e.audit_run_id:
                    raise AuditIntegrityError("Invalid historical parent")
                if e.event_type == 'run_started':
                    if e.audit_run_id in runs or e.parent_event_id is not None:
                        raise AuditIntegrityError("Duplicate run start or invalid start parent")
                    runs.add(e.audit_run_id)
                    starts[e.audit_run_id] = e.event_id
                elif e.audit_run_id not in runs or e.audit_run_id in ended:
                    raise AuditIntegrityError("Invalid run lifecycle")
                if e.event_type == 'run_completed':
                    if e.parent_event_id != starts.get(e.audit_run_id):
                        raise AuditIntegrityError("Run completion must reference its run_started event")
                    ended.add(e.audit_run_id)
                seen[e.event_id] = e.audit_run_id
                count, prev = count + 1, stored.event_hash
            except AuditIntegrityError as exc:
                return AuditVerificationResult(False, count, prev, row['sequence'], row['event_id'], str(exc))
        return AuditVerificationResult(True, count, prev)

    def verify_audit_chain(self):
        try:
            with self._connection() as conn:
                conn.execute("BEGIN")
                return self._verify(conn)
        except sqlite3.Error as exc: raise AuditQueryError("Cannot verify database") from exc

    @staticmethod
    def _require_valid(result):
        if not result.valid:
            raise AuditIntegrityError(f"sequence={result.sequence}, event_id={result.event_id}: {result.error}")

    def get_event(self, event_id):
        try:
            with self._connection() as conn:
                conn.execute("BEGIN")
                self._require_valid(self._verify(conn))
                row = conn.execute("SELECT * FROM events WHERE event_id=?", (event_id,)).fetchone()
                if row is None: raise AuditEventNotFound(event_id)
                return self._decode(conn, row)
        except sqlite3.Error as exc: raise AuditQueryError("Event lookup failed") from exc

    def _query(self, conn, *, project_id=None, batch_id=None, sample_id=None, event_type=None,
               start_time=None, end_time=None, audit_run_id=None, actor=None, limit=None):
        where, values = [], []
        for key, value in [('project_id', project_id), ('batch_id', batch_id), ('event_type', event_type),
                           ('audit_run_id', audit_run_id), ('actor', actor)]:
            if value is not None: where.append(f'e.{key}=?'); values.append(value)
        if start_time is not None: start_time = timestamp_text(start_time)
        if end_time is not None: end_time = timestamp_text(end_time)
        if start_time and end_time and start_time > end_time: raise AuditValidationError("Reversed time range")
        for op, value in [('>=', start_time), ('<=', end_time)]:
            if value: where.append(f'e.timestamp{op}?'); values.append(value)
        if sample_id is not None:
            where.append('e.sequence IN (SELECT sequence FROM event_samples WHERE sample_id=?)'); values.append(sample_id)
        sql = 'SELECT e.* FROM events e' + (' WHERE ' + ' AND '.join(where) if where else '') + ' ORDER BY e.sequence'
        if limit is not None:
            if type(limit) is not int or limit < 0: raise AuditValidationError("Invalid limit")
            sql += ' LIMIT ?'; values.append(limit)
        return tuple(self._decode(conn, row) for row in conn.execute(sql, values))

    def query_events(self, **filters):
        try:
            with self._connection() as conn:
                conn.execute("BEGIN")
                # Verify before filtering: tampering with an index column must not hide an event.
                self._require_valid(self._verify(conn))
                return self._query(conn, **filters)
        except sqlite3.Error as exc: raise AuditQueryError("Audit query failed") from exc

    def _external_path(self, path):
        p = Path(path).resolve()
        protected = [self.path, Path(str(self.path)+'-wal'), Path(str(self.path)+'-shm')]
        if p in protected or any(p.exists() and q.exists() and p.samefile(q) for q in protected):
            raise AuditValidationError("Output path must be separate from database/WAL/SHM")
        return p

    @staticmethod
    def _write_temp(path, content):
        fd, name = tempfile.mkstemp(prefix='.'+path.name+'.', suffix='.tmp', dir=path.parent)
        p = Path(name)
        try:
            with os.fdopen(fd, 'wb') as out:
                out.write(content); out.flush(); os.fsync(out.fileno())
            return p
        except BaseException:
            p.unlink(missing_ok=True)
            raise

    @staticmethod
    def _replace(source, target): os.replace(source, target)

    @staticmethod
    def _check_checkpoint_bytes(content):
        try:
            envelope = json.loads(content)
            payload = envelope['checkpoint']
            if set(envelope) != {'checkpoint', 'sha256'} or envelope['sha256'] != digest(canonical(payload)):
                raise AuditIntegrityError("Checkpoint digest mismatch")
            cp = AuditCheckpoint(**payload)
            uuid_text(cp.checkpoint_id); uuid_text(cp.database_id); hash_text(cp.head_hash); timestamp_text(cp.timestamp)
            if type(cp.sequence) is not int or type(cp.event_count) is not int or cp.sequence < 0 or cp.sequence != cp.event_count:
                raise AuditIntegrityError("Invalid checkpoint count/tail")
            if cp.full_export_sha256 is not None: hash_text(cp.full_export_sha256)
            return cp
        except (ValueError, TypeError, KeyError) as exc: raise AuditIntegrityError("Invalid checkpoint") from exc

    def _validate_temp(self, path, expected):
        content = path.read_bytes()
        self._check_checkpoint_bytes(content)
        if content != expected: raise AuditIntegrityError("Temporary checkpoint differs from expected snapshot")

    def _restore_checkpoint(self, path, old):
        if old is None:
            path.unlink(missing_ok=True)
        else:
            temp = self._write_temp(path, old)
            try:
                if temp.read_bytes() != old: raise AuditIntegrityError("Restoration copy differs")
                self._replace(temp, path)
            finally: temp.unlink(missing_ok=True)

    def create_checkpoint(self, path, *, full_export_path=None):
        path = self._external_path(path)
        temp, old, replaced = None, None, False
        try:
            with self._connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                result = self._verify(conn); self._require_valid(result)
                if path.exists():
                    old = path.read_bytes(); self._check_checkpoint_bytes(old)
                export_hash = None
                if full_export_path is not None:
                    export = self._external_path(full_export_path)
                    if export == path: raise AuditValidationError("Checkpoint cannot replace export")
                    export_bytes = export.read_bytes()
                    verified = _verify_export_content(export_bytes)
                    if verified.event_count != result.event_count or verified.head_hash != result.head_hash:
                        raise AuditIntegrityError('Full export does not match snapshot')
                    export_hash = hashlib.sha256(export_bytes).hexdigest()
                cp = AuditCheckpoint(str(uuid4()), self._database_id(conn), result.event_count,
                                     result.event_count, result.head_hash, utc_now(), export_hash)
                body = canonical(cp.to_dict())
                content = canonical({'checkpoint': cp.to_dict(), 'sha256': digest(body)}).encode('utf-8')
                # Receipt commits only after file replacement. No audit event is written.
                conn.execute('INSERT INTO checkpoint_receipts VALUES (?,?)', (cp.checkpoint_id, digest(body)))
                temp = self._write_temp(path, content)
                self._validate_temp(temp, content)
                self._replace(temp, path); replaced = True
                try:
                    self._commit(conn)
                except Exception as commit_error:
                    # Recover before releasing the writer lock, so a second creator cannot
                    # publish a newer checkpoint between this failure and our restoration.
                    recovery_error = None
                    try: self._restore_checkpoint(path, old)
                    except Exception as restore_error: recovery_error = restore_error
                    raise AuditCheckpointError(commit_error, recovery_error) from commit_error
                return cp
        except Exception as exc:
            if isinstance(exc, AuditCheckpointError): raise
            recovery = None
            if replaced:
                try: self._restore_checkpoint(path, old)
                except Exception as restore_exc: recovery = restore_exc
            if isinstance(exc, AuditIntegrityError) and not replaced: raise
            raise AuditCheckpointError(exc, recovery) from exc
        finally:
            if temp is not None: temp.unlink(missing_ok=True)

    def read_checkpoint(self, path):
        try: return self._check_checkpoint_bytes(self._external_path(path).read_bytes())
        except OSError as exc: raise AuditQueryError("Cannot read checkpoint") from exc

    def verify_checkpoint(self, path, *, full_export_path=None):
        cp = self.read_checkpoint(path)
        export_status = 'not_applicable' if cp.full_export_sha256 is None else 'not_supplied'
        if full_export_path is not None:
            try:
                export_path = Path(full_export_path).resolve()
                export_bytes = export_path.read_bytes()
                actual_hash = hashlib.sha256(export_bytes).hexdigest()
                export_result = _verify_export_content(export_bytes)
                export_status = ('matched' if cp.full_export_sha256 == actual_hash
                    and export_result.event_count == cp.event_count
                    and export_result.head_hash == cp.head_hash else 'mismatch')
            except OSError:
                export_status = 'missing'
            except AuditIntegrityError:
                export_status = 'mismatch'
        with self._connection() as conn:
            conn.execute('BEGIN')
            chain = self._verify(conn)
            receipt = conn.execute('SELECT payload_hash FROM checkpoint_receipts WHERE checkpoint_id=?',
                                   (cp.checkpoint_id,)).fetchone()
            if not chain.valid: status = 'invalid_chain'
            elif cp.database_id != self._database_id(conn): status = 'database_mismatch'
            elif receipt is None or receipt[0] != digest(canonical(cp.to_dict())): status = 'uncommitted_checkpoint'
            elif chain.event_count < cp.event_count: status = 'tail_truncated'
            else:
                row = conn.execute('SELECT event_hash FROM events WHERE sequence=?', (cp.sequence,)).fetchone()
                prefix = GENESIS if cp.sequence == 0 else (row[0] if row else None)
                status = ('mismatch' if prefix != cp.head_hash else
                          'stale' if chain.event_count > cp.event_count else 'matched')
            return CheckpointVerificationResult(status, cp, chain, export_status)

    def _export(self, path, filters, partial):
        path = self._external_path(path)
        with self._connection() as conn:
            conn.execute('BEGIN')
            chain = self._verify(conn); self._require_valid(chain)
            events = self._query(conn, **filters)
            header = {'format': 'hydrochem-audit-jsonl-v1', 'partial': partial,
                      'event_count': len(events), 'head_hash': chain.head_hash,
                      'filters': filters, 'database_id': self._database_id(conn)}
            content = ('\n'.join([canonical(header)] + [canonical(e.to_dict()) for e in events])+'\n').encode('utf-8')
        temp = None
        try:
            temp = self._write_temp(path, content); self._replace(temp, path)
        except OSError as exc: raise AuditWriteError('Export failed') from exc
        finally:
            if temp is not None: temp.unlink(missing_ok=True)
        sha = hashlib.sha256(content).hexdigest()
        if partial: return AuditExcerptResult(str(path), len(events), sha)
        return FullAuditExportResult(str(path), len(events), chain.head_hash, sha)

    def export_full_audit(self, path): return self._export(path, {}, False)
    def export_audit_excerpt(self, path, *, filters): return self._export(path, filters, True)

    def get_audit_summary(self, *, filters=None, checkpoint_path=None):
        with self._connection() as conn:
            conn.execute('BEGIN')
            chain = self._verify(conn); self._require_valid(chain)
            events = self._query(conn, **(filters or {}))
            runs = {}
            for event in events:
                if event.audit_run_id not in runs:
                    end = conn.execute("SELECT status FROM events WHERE audit_run_id=? AND event_type='run_completed'",
                                       (event.audit_run_id,)).fetchone()
                    runs[event.audit_run_id] = end[0] if end else 'unfinished'
            return {'event_count': len(events), 'database_event_count': chain.event_count,
                    'head_hash': chain.head_hash, 'runs': runs,
                    'checkpoint_status': self.verify_checkpoint(checkpoint_path).status if checkpoint_path else 'not_supplied'}

    def backup(self, path):
        path = self._external_path(path)
        if path.exists(): raise AuditValidationError('Backup destination must be new')
        with self._connection() as source:
            with sqlite3.connect(path) as dest: source.backup(dest)
        backup = AuditStore(path, busy_timeout_ms=self.busy_timeout_ms)
        self._require_valid(backup.verify_audit_chain())
        return path


def verify_full_export(path):
    """Independent verification: partial excerpts never satisfy this interface."""
    try: return _verify_export_content(Path(path).read_bytes())
    except OSError as exc: raise AuditIntegrityError('Cannot read full audit export') from exc


def _verify_export_content(content):
    try:
        lines = content.decode('utf-8').splitlines()
        header, records = json.loads(lines[0]), [json.loads(x) for x in lines[1:]]
        if header['format'] != 'hydrochem-audit-jsonl-v1' or header['partial'] is not False:
            raise AuditIntegrityError('Partial/unknown export cannot be verified as a full chain')
        prev, seen, runs, ended, starts = GENESIS, {}, set(), set(), {}
        for seq, value in enumerate(records, 1):
            data = dict(value); hashed = data.pop('event_hash')
            if data.pop('sequence') != seq or data.pop('previous_event_hash') != prev:
                raise AuditIntegrityError('Export chain discontinuity')
            e = AuditEvent.from_dict(data)
            if digest(canonical({**e.to_dict(), 'sequence': seq, 'previous_event_hash': prev})) != hashed:
                raise AuditIntegrityError('Export event digest mismatch')
            if e.event_id in seen or (e.parent_event_id and seen.get(e.parent_event_id) != e.audit_run_id):
                raise AuditIntegrityError('Invalid exported identity or parent')
            if e.event_type == 'run_started':
                if e.audit_run_id in runs or e.parent_event_id is not None:
                    raise AuditIntegrityError('Duplicate run or invalid start parent')
                runs.add(e.audit_run_id)
                starts[e.audit_run_id] = e.event_id
            elif e.audit_run_id not in runs or e.audit_run_id in ended: raise AuditIntegrityError('Invalid exported lifecycle')
            if e.event_type == 'run_completed':
                if e.parent_event_id != starts.get(e.audit_run_id):
                    raise AuditIntegrityError('Run completion parent is not its run start')
                ended.add(e.audit_run_id)
            seen[e.event_id] = e.audit_run_id; prev = hashed
        if len(records) != header['event_count'] or prev != header['head_hash']:
            raise AuditIntegrityError('Export manifest differs from chain')
        return AuditVerificationResult(True, len(records), prev)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        raise AuditIntegrityError('Malformed full audit export') from exc
