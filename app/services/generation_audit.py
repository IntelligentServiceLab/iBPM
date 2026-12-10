"""Content-free events by default; opt-in private debugging with retention."""
import json
import os
import re
import shutil
import stat
import threading
import time
from pathlib import Path

FIELDS = {'request_id', 'model', 'status', 'stage', 'latency_ms', 'prompt_tokens',
          'completion_tokens', 'total_tokens', 'max_output_tokens', 'error_code',
          'adapter_sha256', 'prompt_sha256', 'model_files_sha256',
          'repair_type', 'repair_reason', 'original_error_code', 'raw_output_sha256',
          'repaired_plan_sha256', 'repair_candidate_count', 'repair_policy'}
IDENTITY = re.compile(r'^[0-9a-f]{32}$')


def private_directory(path):
    if os.name != 'posix':
        raise RuntimeError('Detailed debugging requires enforceable POSIX private permissions')
    if path.is_symlink():
        raise RuntimeError('Debug directory must not be a symbolic link')
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)
    if stat.S_IMODE(path.stat().st_mode) != 0o700:
        raise RuntimeError('Cannot enforce private debugging permissions')


class GenerationAudit:
    def __init__(self, root, *, debug_content=False, retention_days=7):
        if not 1 <= retention_days <= 365:
            raise ValueError('Invalid debug retention')
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.debug = self.root / 'debug'
        self.debug_content = debug_content
        self.retention_days = retention_days
        self.lock = threading.Lock()
        if debug_content:
            private_directory(self.debug)
            self.cleanup()

    def cleanup(self):
        if not self.debug_content:
            return
        for child in self.debug.iterdir():
            if (IDENTITY.fullmatch(child.name) and not child.is_symlink() and child.is_dir()
                    and child.stat().st_mtime < time.time() - self.retention_days * 86400):
                if child.resolve().parent != self.debug.resolve():
                    raise RuntimeError('Invalid cleanup path')
                shutil.rmtree(child)

    def event(self, **fields):
        if set(fields) - FIELDS:
            raise ValueError('Business content forbidden in metadata events')
        data = (json.dumps({'timestamp_unix': time.time(), **fields}, ensure_ascii=True) + '\n').encode()
        with self.lock:
            fd = os.open(self.root / 'events.jsonl', os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, data)
            finally:
                os.close(fd)

    def content(self, request_id, filename, value):
        if not self.debug_content:
            return
        if not IDENTITY.fullmatch(request_id) or Path(filename).name != filename:
            raise ValueError('Invalid debug artifact path')
        case = self.debug / request_id
        private_directory(case)
        data = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
        fd = os.open(case / filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.fchmod(fd, 0o600)
            if stat.S_IMODE(os.fstat(fd).st_mode) != 0o600:
                raise RuntimeError('Cannot enforce private debug file permissions')
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                fd = -1
                stream.write(data)
        finally:
            if fd >= 0:
                os.close(fd)
