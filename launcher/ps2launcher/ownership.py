"""Local record of the user's BYOG confirmation. Stores metadata only."""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import stat
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .models import LauncherError, OwnershipRecord, ProgressCb

CONSENT_TEXT_RU = (
    "Я подтверждаю, что являюсь владельцем оригинального диска с этой игрой и "
    "правомерно создал или получил его образ. Образ будет использоваться только "
    "в личных целях. Лаунчер не распространяет игровой контент, BIOS или "
    "программный код, защищённый авторским правом."
)

CHUNK_SIZE = 1024 * 1024
_LOCK_TIMEOUT = 30.0
_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")
_thread_lock = threading.Lock()

__all__ = ["CONSENT_TEXT_RU", "verify_ownership", "load_records"]


def _serialize(record: OwnershipRecord) -> dict:
    return {
        "iso_path": str(record.iso_path),
        "sha256": record.sha256,
        "size": record.size,
        "serial": record.serial,
        "confirmed_by_user": record.confirmed_by_user,
        "timestamp": record.timestamp,
    }


def _dedupe(records: list[OwnershipRecord]) -> list[OwnershipRecord]:
    result: dict[str, OwnershipRecord] = {}
    for record in records:
        result[record.sha256] = record
    return list(result.values())


def _parse_record(data: object) -> OwnershipRecord:
    if not isinstance(data, dict):
        raise ValueError("record is not an object")
    iso_path = data["iso_path"]
    digest = data["sha256"]
    size = data["size"]
    serial = data["serial"]
    confirmed = data["confirmed_by_user"]
    timestamp = data["timestamp"]
    if not isinstance(iso_path, str) or not iso_path:
        raise ValueError("invalid path")
    if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
        raise ValueError("invalid sha256")
    if type(size) is not int or size < 0:
        raise ValueError("invalid size")
    if not isinstance(serial, str) or not serial.strip():
        raise ValueError("invalid serial")
    if confirmed is not True:
        raise ValueError("missing confirmation")
    if not isinstance(timestamp, str):
        raise ValueError("invalid timestamp")
    datetime.fromisoformat(timestamp)
    return OwnershipRecord(Path(iso_path), digest.lower(), size, serial, True, timestamp)


def _replace(src: str, dst: Path) -> None:
    # Windows can briefly deny replacement while another process reads the file.
    for attempt in range(20):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or attempt == 19:
                raise
            time.sleep(0.05)


def load_records(store: Path) -> list[OwnershipRecord]:
    """Load saved confirmations. A missing store means there are no records."""
    store = Path(store)
    try:
        for attempt in range(20):
            try:
                text = store.read_text(encoding="utf-8-sig")
                break
            except PermissionError:
                if os.name != "nt" or attempt == 19:
                    raise
                time.sleep(0.05)
    except FileNotFoundError:
        return []
    except UnicodeError as exc:
        raise LauncherError(f"Файл подтверждений повреждён: {store}") from exc
    except OSError as exc:
        raise LauncherError(f"Не удалось прочитать файл подтверждений {store}: {exc}") from exc

    try:
        data = json.loads(text)
        if (
            not isinstance(data, dict)
            or type(data.get("version")) is not int
            or data["version"] != 1
            or not isinstance(data.get("records"), list)
        ):
            raise ValueError("unsupported format")
        return _dedupe([_parse_record(item) for item in data["records"]])
    except (KeyError, TypeError, ValueError) as exc:
        raise LauncherError(
            f"Файл подтверждений повреждён или имеет неподдерживаемый формат: {store}"
        ) from exc


def _lock_path(store: Path) -> Path:
    return store.with_name(store.name + ".lock")


@contextmanager
def _store_lock(store: Path):
    deadline = time.monotonic() + _LOCK_TIMEOUT
    timeout_message = f"Файл подтверждений занят другим процессом: {store}"
    if not _thread_lock.acquire(timeout=_LOCK_TIMEOUT):
        raise LauncherError(timeout_message)
    try:
        with open(_lock_path(store), "a+b") as lock:
            if os.name == "nt":
                import msvcrt

                def try_lock():
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)

                def unlock():
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                def try_lock():
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

                def unlock():
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

            while True:
                try:
                    try_lock()
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    if time.monotonic() >= deadline:
                        raise LauncherError(timeout_message) from exc
                    time.sleep(0.05)
            try:
                yield
            finally:
                unlock()
    finally:
        _thread_lock.release()


def _write_records(store: Path, records: list[OwnershipRecord]) -> None:
    payload = json.dumps(
        {"version": 1, "records": [_serialize(r) for r in _dedupe(records)]},
        ensure_ascii=False,
        indent=2,
    ) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=f".{store.name}.", suffix=".tmp", dir=store.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
        _replace(tmp, store)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def _same_file(a: Path, b: Path) -> bool:
    try:
        if a.exists() and b.exists() and os.path.samefile(a, b):
            return True
    except OSError:
        pass
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _fingerprint(st: os.stat_result) -> tuple:
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _hash_image(iso: Path, progress: ProgressCb | None) -> tuple[str, int]:
    changed = LauncherError(f"Образ изменился во время проверки: {iso}. Повторите проверку.")
    try:
        if not stat.S_ISREG(iso.stat().st_mode):
            raise LauncherError(f"Указанный путь не является файлом образа: {iso}")
        with open(iso, "rb") as source:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise LauncherError(f"Указанный путь не является файлом образа: {iso}")
            total = before.st_size
            digest = hashlib.sha256()
            done = 0
            last_percent = 0
            if progress is not None:
                progress("ownership", 0.0, "Проверка образа…")
            while True:
                chunk = source.read(CHUNK_SIZE)
                if not chunk:
                    break
                digest.update(chunk)
                done += len(chunk)
                if done > total:
                    raise LauncherError(str(changed))
                if progress is not None and total:
                    percent = min(99, done * 100 // total)
                    if percent > last_percent:
                        progress("ownership", percent / 100, "")
                        last_percent = percent
            after = os.fstat(source.fileno())
            current = iso.stat()
        # On Windows, ctime handling can differ between fstat and stat.
        if os.name == "nt":
            consistent = (
                _fingerprint(before)[:4] == _fingerprint(after)[:4]
                == _fingerprint(current)[:4]
                and before.st_ctime_ns == after.st_ctime_ns
            )
        else:
            consistent = _fingerprint(before) == _fingerprint(after) == _fingerprint(current)
        if done != total or not consistent:
            raise LauncherError(str(changed))
    except FileNotFoundError as exc:
        raise LauncherError(f"Файл образа не найден: {iso}") from exc
    except OSError as exc:
        raise LauncherError(f"Не удалось прочитать образ {iso}: {exc}") from exc

    if progress is not None:
        progress("ownership", 1.0, "Контрольная сумма образа вычислена.")
    return digest.hexdigest(), done


def verify_ownership(
    iso: Path,
    serial: str,
    confirmed: bool,
    store: Path,
    progress: ProgressCb | None = None,
) -> OwnershipRecord:
    """Hash a user-supplied image and save the user's explicit confirmation.

    This is a local declaration by the user, not a DRM or online license check.
    If the same image was recorded before, its record is replaced by the new one.
    """
    if confirmed is not True:
        raise LauncherError(
            "Необходимо подтвердить, что вы владеете оригинальным диском и "
            "правомерно создали или получили образ игры."
        )
    if not isinstance(serial, str) or not serial.strip():
        raise LauncherError("Не указан серийный номер игры.")

    iso = Path(iso)
    store = Path(store)
    if _same_file(iso, store) or _same_file(iso, _lock_path(store)):
        raise LauncherError("Файл подтверждений должен отличаться от файла образа игры.")

    digest, size = _hash_image(iso, progress)
    record = OwnershipRecord(
        iso_path=Path(os.path.abspath(iso)),
        sha256=digest,
        size=size,
        serial=serial,
        confirmed_by_user=True,
        timestamp=datetime.now(timezone.utc).isoformat(),
    )
    try:
        store.parent.mkdir(parents=True, exist_ok=True)
        with _store_lock(store):
            records = load_records(store)
            for index, existing in enumerate(records):
                if existing.sha256 == record.sha256:
                    records[index] = record
                    break
            else:
                records.append(record)
            _write_records(store, records)
    except (OSError, UnicodeError) as exc:
        raise LauncherError(f"Не удалось сохранить файл подтверждений {store}: {exc}") from exc
    return record
