import hashlib
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest import mock

from ps2launcher import ownership
from ps2launcher.models import LauncherError, OwnershipRecord


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "пс2 рекомпиляций"
        self.root.mkdir()
        self.iso = self.root / "моя игра.iso"
        self.data = b"SYNTHETIC-TEST-IMAGE-" * 100
        self.iso.write_bytes(self.data)
        self.store = self.root / "launcher-games" / "ownership.json"

    def verify(self, **kwargs):
        args = dict(iso=self.iso, serial="TEST_000.01", confirmed=True, store=self.store)
        args.update(kwargs)
        return ownership.verify_ownership(**args)

    def test_missing_store(self):
        self.assertEqual(ownership.load_records(self.store), [])
        self.assertFalse(self.store.parent.exists())

    def test_record_roundtrip_cyrillic(self):
        record = self.verify()
        self.assertIsInstance(record, OwnershipRecord)
        self.assertEqual(record.sha256, hashlib.sha256(self.data).hexdigest())
        self.assertEqual(record.size, len(self.data))
        self.assertEqual(record.iso_path, self.iso)
        self.assertEqual(record.serial, "TEST_000.01")
        self.assertIs(record.confirmed_by_user, True)
        self.assertIsNotNone(datetime.fromisoformat(record.timestamp).tzinfo)
        self.assertEqual(ownership.load_records(self.store), [record])
        text = self.store.read_text(encoding="utf-8")
        self.assertIn("моя игра.iso", text)
        self.assertNotIn("SYNTHETIC-TEST-IMAGE-", text)
        saved = json.loads(text)["records"][0]
        self.assertEqual(
            set(saved),
            {"iso_path", "sha256", "size", "serial", "confirmed_by_user", "timestamp"},
        )
        self.assertEqual(self.iso.read_bytes(), self.data)

    def test_refusal(self):
        for value in (False, None, 0, 1, "yes"):
            with self.subTest(value=value):
                with mock.patch.object(ownership, "_hash_image") as hasher:
                    with self.assertRaises(LauncherError) as ctx:
                        self.verify(confirmed=value)
                    hasher.assert_not_called()
                self.assertRegex(str(ctx.exception), "[А-Яа-я]")
        self.assertFalse(self.store.parent.exists())

    def test_refusal_preserves_existing(self):
        self.verify()
        before = self.store.read_bytes()
        with self.assertRaises(LauncherError):
            self.verify(confirmed=False)
        self.assertEqual(self.store.read_bytes(), before)

    def test_chunked_hash_and_progress(self):
        events = []
        read_sizes = []
        real_open = open

        class Reader:
            def __init__(self, f):
                self.f = f
            def __enter__(self):
                return self
            def __exit__(self, *args):
                self.f.close()
            def fileno(self):
                return self.f.fileno()
            def read(inner, size=-1):
                read_sizes.append(size)
                return inner.f.read(size)

        def tracking_open(path, mode="r", *args, **kwargs):
            f = real_open(path, mode, *args, **kwargs)
            if Path(path) == self.iso and mode == "rb":
                return Reader(f)
            return f

        with mock.patch.object(ownership, "CHUNK_SIZE", 64), mock.patch.object(
            ownership, "open", tracking_open, create=True
        ):
            record = self.verify(progress=lambda *event: events.append(event))
        self.assertEqual(record.sha256, hashlib.sha256(self.data).hexdigest())
        self.assertGreater(len(read_sizes), 1)
        self.assertTrue(all(size == 64 for size in read_sizes))
        self.assertEqual(events[0][1], 0.0)
        self.assertEqual(events[-1][1], 1.0)
        fractions = [event[1] for event in events]
        self.assertEqual(fractions, sorted(fractions))
        self.assertTrue(all(0 <= x <= 1 for x in fractions))
        self.assertTrue(all(step == "ownership" and isinstance(line, str) for step, _, line in events))

    def test_empty_file(self):
        self.iso.write_bytes(b"")
        events = []
        record = self.verify(progress=lambda *event: events.append(event))
        self.assertEqual(record.sha256, hashlib.sha256(b"").hexdigest())
        self.assertEqual(record.size, 0)
        self.assertEqual(events[-1][1], 1.0)

    def test_dedupe_by_content(self):
        first = self.verify()
        other = self.root / "другая.iso"
        other.write_bytes(b"different synthetic data")
        second = self.verify(iso=other, serial="TEST_000.02")
        moved = self.root / "перемещённая.iso"
        moved.write_bytes(self.data)
        updated = self.verify(iso=moved)
        self.assertEqual(first.sha256, updated.sha256)
        self.assertEqual(ownership.load_records(self.store), [updated, second])

    def test_changed_content_at_same_path_is_new_record(self):
        first = self.verify()
        self.iso.write_bytes(b"new synthetic content")
        second = self.verify()
        self.assertNotEqual(first.sha256, second.sha256)
        self.assertEqual(ownership.load_records(self.store), [first, second])

    def test_atomic_replace_and_failure(self):
        self.verify()
        before = self.store.read_bytes()
        other = self.root / "other.iso"
        other.write_bytes(b"other synthetic content")
        real_replace = os.replace
        calls = []

        def checking_replace(src, dst):
            calls.append((Path(src), Path(dst)))
            self.assertEqual(Path(src).parent, self.store.parent)
            self.assertEqual(self.store.read_bytes(), before)
            self.assertEqual(len(json.loads(Path(src).read_text(encoding="utf-8"))["records"]), 2)
            real_replace(src, dst)

        with mock.patch.object(ownership.os, "replace", checking_replace):
            self.verify(iso=other)
        self.assertEqual(len(calls), 1)

        before = self.store.read_bytes()
        with mock.patch.object(ownership.os, "replace", side_effect=OSError("disk error")):
            with self.assertRaises(LauncherError):
                self.verify()
        self.assertEqual(self.store.read_bytes(), before)
        self.assertEqual(list(self.store.parent.glob("*.tmp")), [])
        self.verify()  # lock was released

    def test_fsync_failure_keeps_store(self):
        self.verify()
        before = self.store.read_bytes()
        with mock.patch.object(ownership.os, "fsync", side_effect=OSError("sync error")):
            with self.assertRaises(LauncherError):
                self.verify()
        self.assertEqual(self.store.read_bytes(), before)
        self.assertEqual(list(self.store.parent.glob("*.tmp")), [])

    def test_corrupt_store_is_not_overwritten(self):
        record = self.verify()
        good = json.loads(self.store.read_text(encoding="utf-8"))
        bad_record = json.loads(json.dumps(good))
        bad_record["records"][0]["confirmed_by_user"] = False
        samples = [
            b"{broken",
            b"",
            b"\xff\xfe",
            b"[]",
            b'{"version": 99, "records": []}',
            b'{"version": 1, "records": [{}]}',
            json.dumps(bad_record).encode(),
        ]
        for sample in samples:
            with self.subTest(sample=sample):
                self.store.write_bytes(sample)
                with self.assertRaises(LauncherError):
                    ownership.load_records(self.store)
                with self.assertRaises(LauncherError):
                    self.verify()
                self.assertEqual(self.store.read_bytes(), sample)

    def test_invalid_inputs(self):
        for iso in (self.root / "нет.iso", self.root):
            with self.subTest(iso=iso), self.assertRaises(LauncherError):
                self.verify(iso=iso)
        for serial in ("", "  ", None):
            with self.subTest(serial=serial), self.assertRaises(LauncherError):
                self.verify(serial=serial)
        with self.assertRaises(LauncherError):
            self.verify(store=self.iso)
        with self.assertRaises(LauncherError):
            self.verify(store=self.store, iso=self.iso.with_name("missing"))
        lock = self.store.with_name(self.store.name + ".lock")
        lock.parent.mkdir(exist_ok=True)
        lock.write_bytes(self.data)
        with self.assertRaises(LauncherError):
            self.verify(iso=lock)
        self.assertEqual(lock.read_bytes(), self.data)
        self.assertEqual(self.iso.read_bytes(), self.data)
        self.assertFalse(self.store.exists())

    def test_image_changed_during_hashing(self):
        changed = False

        def progress(step, fraction, line):
            nonlocal changed
            if not changed:
                changed = True
                self.iso.write_bytes(self.data + b"more")

        with self.assertRaises(LauncherError):
            self.verify(progress=progress)
        self.assertFalse(self.store.exists())

        def truncate(step, fraction, line):
            self.iso.write_bytes(b"x")

        with self.assertRaises(LauncherError):
            self.verify(progress=truncate)
        self.assertFalse(self.store.exists())

    def test_callback_cancellation(self):
        class Cancelled(Exception):
            pass

        def cancel(*args):
            raise Cancelled()

        with self.assertRaises(Cancelled):
            self.verify(progress=cancel)
        self.assertFalse(self.store.exists())

    def test_concurrent_writes(self):
        images = []
        for i in range(8):
            path = self.root / f"игра-{i}.iso"
            path.write_bytes(f"synthetic-{i}".encode())
            images.append(path)
        with ThreadPoolExecutor(max_workers=4) as pool:
            records = list(pool.map(lambda p: self.verify(iso=p), images))
        self.assertCountEqual(
            [r.sha256 for r in ownership.load_records(self.store)],
            [r.sha256 for r in records],
        )

    def test_concurrent_processes(self):
        import subprocess
        import sys

        code = (
            "import sys; from pathlib import Path; "
            "from ps2launcher.ownership import verify_ownership; "
            "verify_ownership(Path(sys.argv[1]), 'TEST_000.01', True, Path(sys.argv[2]))"
        )
        processes = []
        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path(ownership.__file__).resolve().parents[1])
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            for i in range(4):
                path = self.root / f"процесс-{i}.iso"
                path.write_bytes(f"synthetic-process-{i}".encode())
                processes.append(subprocess.Popen(
                    [sys.executable, "-c", code, str(path), str(self.store)],
                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                ))
            for process in processes:
                _, err = process.communicate(timeout=30)
                self.assertEqual(process.returncode, 0, err.decode("utf-8", "replace"))
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
        self.assertEqual(len(ownership.load_records(self.store)), 4)

    def test_consent_text(self):
        text = ownership.CONSENT_TEXT_RU
        self.assertIsInstance(text, str)
        for word in ("оригинального диска", "личных целях", "не распространяет", "BIOS"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main()
