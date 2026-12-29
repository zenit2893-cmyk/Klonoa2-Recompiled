import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from ps2launcher import learn
from ps2launcher.models import GameProject, LauncherError, Toolchain


def lookup(address: int) -> str:
    return (
        f"Error: No exact recompiled function for guest PC 0x{address:x}"
        " tableBase=0x100000 tableEnd=0x300000 codeRegion=yes"
        " trace=0x110000 -> 0x120000 -> 0x130000"
    )


def branch(address: int, op: str = "JAL") -> str:
    return (
        f"[guest-branch:missing-target] kind=IndirectCall op={op}"
        f" source=0x110000 target=0x{address:x} pc=0x{address:x}"
        " ra=0x110008 sp=0x1fffff0 gp=0x180000 a0=0x140000"
        " codeRegion=yes policy=1 trace=0x110000 -> 0x150000"
    )


def lines(*items: str) -> str:
    return "\n".join(items)


class ParseTests(unittest.TestCase):
    def test_both_formats_order_and_duplicates(self):
        log = lines(branch(0x180000), lookup(0x120000), branch(0x120000),
                    lookup(0x80180000), branch(0x100000))
        self.assertEqual(learn.parse_missing_functions(log), [0x180000, 0x120000, 0x100000])

    def test_operation_names_with_spaces(self):
        for op in ("EE scheduler", "JR $ra", "<unknown>", ""):
            with self.subTest(op=op):
                self.assertEqual(learn.parse_missing_functions(branch(0x123450, op)), [0x123450])

    def test_context_addresses_are_ignored(self):
        log = lines(lookup(0), branch(0), "trace=0x120000", "target=0x130000",
                    "[function-table] cannot replace guest PC 0x140000: outside generated dense table [0x100000, 0x130000)",
                    "[EeScheduler] thread 1 reached pc=0 from branch_pc=0x150000 ra=0x160000; treating as thread exit",
                    "[game_overrides] unresolved handler 'synthetic' for address 0x170000")
        self.assertEqual(learn.parse_missing_functions(log), [])

    def test_range_and_mirrors(self):
        valid = [0x100000, 0x1FFFFFC, 0x80100000, 0x81FFFFFC]
        invalid = [0, 0xFFFFC, 0x2000000, 0x80000000, 0x800FFFFC, 0x82000000,
                   0xA0100000, 0x70000000, 0x10010000, 0xBFC00000, 0xFFFFFFFF,
                   0x100001, 0x100002, 0x80100001]
        log = lines(*(lookup(a) for a in invalid + valid))
        self.assertEqual(learn.parse_missing_functions(log), [0x100000, 0x1FFFFFC])

    def test_crlf_ansi_prefixes_and_uppercase(self):
        esc = chr(27)
        log = ("12:00:00 " + esc + "[31m" + branch(0x1ABC00) + esc + "[0m\r\n"
               + "Error: No exact recompiled function for guest PC 0x001BC000\r\n")
        self.assertEqual(learn.parse_missing_functions(log), [0x1ABC00, 0x1BC000])

    def test_malformed_and_truncated(self):
        tokens = ["", "0x", "0x100000xyz", "-0x100000", "1048576",
                  "0x100100000", "0x" + "f" * 10000, "0x10_0000"]
        for token in tokens:
            with self.subTest(token=token[:30]):
                log = "Error: No exact recompiled function for guest PC " + token
                self.assertEqual(learn.parse_missing_functions(log), [])
        truncated = "[guest-branch:missing-target] kind=DirectJump op=J source=0x110000"
        self.assertEqual(learn.parse_missing_functions(truncated + " " + lookup(0x160000)),
                         [0x160000])
        self.assertEqual(learn.parse_missing_functions(""), [])

    def test_same_line_preserves_order(self):
        log = branch(0x190000) + " " + lookup(0x140000)
        self.assertEqual(learn.parse_missing_functions(log), [0x190000, 0x140000])

    def test_no_policy_environment_switch(self):
        self.assertEqual(learn.SUGGESTED_RUN_ENV, {})


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name) / "рекомпиляция" / "SCES_000.00"
        root.mkdir(parents=True)
        self.project = GameProject(serial="SCES_000.00", dir=root, config_toml=root / "config.toml")
        self.tc = Toolchain(root=root, ps2recomp_src=root, ps2_analyzer=root / "analyzer",
                            ps2_recomp=root / "recomp", cmake=root / "cmake",
                            ninja=root / "ninja", cc=root / "clang", cxx=root / "clang++")
        self.events = []
        self.sidecar = root / learn.SIDECAR_NAME

        def add(path, addresses):
            self.events.append(("add", path, list(addresses)))
            return len(addresses)

        module = types.ModuleType("ps2launcher.configgen")
        module.add_entry_points = add
        patcher = mock.patch.dict(sys.modules, {"ps2launcher.configgen": module})
        patcher.start()
        self.addCleanup(patcher.stop)

    def runner(self, logs):
        iterator = iter(logs)

        def run():
            self.events.append(("run",))
            return next(iterator)
        return run

    def rebuild(self):
        self.events.append(("rebuild",))

    def loop(self, logs, **kwargs):
        kwargs.setdefault("rebuild", self.rebuild)
        return learn.learn_loop(self.project, self.tc, run=self.runner(logs), **kwargs)

    def test_iterates_and_records(self):
        progress = []
        result = self.loop(
            [lines(lookup(0x120000), branch(0x130000)),
             branch(0x140000), ""],
            progress=lambda *args: progress.append(args),
        )
        cfg = self.project.config_toml
        self.assertEqual(result, [0x120000, 0x130000, 0x140000])
        self.assertEqual(self.project.learned_entry_points, result)
        self.assertEqual(self.events, [
            ("run",), ("add", cfg, [0x120000, 0x130000]), ("rebuild",),
            ("run",), ("add", cfg, [0x140000]), ("rebuild",), ("run",),
        ])
        self.assertFalse(self.sidecar.exists())
        self.assertTrue(progress)
        self.assertEqual(progress[-1][1], 1.0)
        for step, fraction, message in progress:
            self.assertEqual(step, "learn")
            self.assertTrue(0 <= fraction <= 1)
            self.assertRegex(message, "[А-Яа-я]")

    def test_limit_rebuilds_last_batch(self):
        result = self.loop([lookup(0x100000 + 4 * i) for i in range(5)])
        self.assertEqual(len(result), 5)
        self.assertEqual(sum(e[0] == "run" for e in self.events), 5)
        self.assertEqual(self.events[-1], ("rebuild",))

    def test_repeated_addresses_stop(self):
        self.project.learned_entry_points = [0x110000]
        progress = []
        result = self.loop(
            [lookup(0x120000), lines(branch(0x80120000), lookup(0x110000)), lookup(0x180000)],
            progress=lambda *args: progress.append(args),
        )
        self.assertEqual(result, [0x120000])
        self.assertEqual(self.project.learned_entry_points, [0x110000, 0x120000])
        self.assertEqual(sum(e[0] == "rebuild" for e in self.events), 1)
        self.assertIn("0x00120000", progress[-1][2])

    def test_no_valid_addresses(self):
        self.assertEqual(self.loop([lookup(0)]), [])
        self.assertEqual(self.events, [("run",)])

    def test_zero_and_negative_limits(self):
        self.assertEqual(self.loop([], max_iters=0), [])
        self.assertEqual(self.events, [])
        with self.assertRaises(LauncherError):
            self.loop([], max_iters=-1)

    def test_sidecar_fallback_accumulates(self):
        sys.modules["ps2launcher.configgen"] = None
        self.project.config_toml = None
        result = self.loop([lookup(0x120000), branch(0x130000), ""])
        self.assertEqual(result, [0x120000, 0x130000])
        self.assertEqual(json.loads(self.sidecar.read_text(encoding="utf-8")),
                         ["0x00120000", "0x00130000"])
        self.assertEqual(self.project.learned_entry_points, result)
        self.assertEqual(sum(e[0] == "rebuild" for e in self.events), 2)
        self.assertEqual(list(self.project.dir.glob("*.tmp")), [])

        self.project.learned_entry_points.clear()
        self.events.clear()
        self.assertEqual(self.loop([lookup(0x120000)]), [])
        self.assertEqual(self.events, [("run",)])

    def test_sidecar_migrates_when_configgen_returns(self):
        self.sidecar.write_text(json.dumps(["0x00120000"]), encoding="utf-8")
        self.project.learned_entry_points = [0x120000]
        self.assertEqual(self.loop([""]), [])
        self.assertEqual(self.events, [
            ("add", self.project.config_toml, [0x120000]), ("rebuild",), ("run",)
        ])
        self.assertFalse(self.sidecar.exists())

    def test_corrupt_sidecar_is_preserved(self):
        sys.modules["ps2launcher.configgen"] = None
        self.sidecar.write_text("{broken", encoding="utf-8")
        with self.assertRaises(LauncherError):
            self.loop([lookup(0x120000)])
        self.assertEqual(self.sidecar.read_text(encoding="utf-8"), "{broken")
        self.assertEqual(self.events, [])

    def test_missing_dependency_is_not_hidden(self):
        original = learn.importlib.import_module

        def fail(name, *args, **kwargs):
            if name == "ps2launcher.configgen":
                raise ModuleNotFoundError("No module named 'tomlkit'", name="tomlkit")
            return original(name, *args, **kwargs)

        with mock.patch.object(learn.importlib, "import_module", side_effect=fail):
            with self.assertRaises(LauncherError):
                self.loop([lookup(0x120000)])
        self.assertFalse(self.sidecar.exists())
        self.assertEqual(self.project.learned_entry_points, [])

    def test_failed_rebuild_can_be_retried(self):
        with self.assertRaises(LauncherError):
            self.loop([lookup(0x120000)], rebuild=lambda: False)
        self.assertEqual(self.project.learned_entry_points, [])
        self.assertEqual(self.loop([lookup(0x120000)], max_iters=1), [0x120000])

    def test_callback_exceptions_propagate(self):
        def run():
            raise RuntimeError("synthetic failure")
        with self.assertRaises(RuntimeError):
            learn.learn_loop(self.project, self.tc, self.rebuild, run)

    def test_missing_config(self):
        self.project.config_toml = None
        with self.assertRaises(LauncherError):
            self.loop([lookup(0x120000)])
        self.assertEqual(self.events, [("run",)])

    def test_invalid_run_result(self):
        with self.assertRaises(LauncherError):
            learn.learn_loop(self.project, self.tc, self.rebuild, lambda: 0)


if __name__ == "__main__":
    unittest.main()
