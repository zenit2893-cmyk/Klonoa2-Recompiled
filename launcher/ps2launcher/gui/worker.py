from __future__ import annotations

import traceback
from dataclasses import dataclass

from PySide6.QtCore import QThread, Signal


@dataclass
class Outcome:
    value: object = None
    error: BaseException | None = None
    details: str = ""


class Worker(QThread):
    """Runs a callable with a progress callback outside the GUI thread."""
    progress = Signal(str, object, str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn
        self.outcome = Outcome()

    def _progress(self, step, fraction=None, line=""):
        self.progress.emit(str(step or ""), fraction, "" if line is None else str(line))

    def run(self):
        try:
            self.outcome = Outcome(value=self.fn(self._progress))
        except Exception as exc:
            self.outcome = Outcome(error=exc, details=traceback.format_exc())
        except BaseException as exc:
            # Do not leave the UI permanently busy if a backend raises SystemExit.
            self.outcome = Outcome(
                error=RuntimeError(f"Фоновая операция прервана: {type(exc).__name__}: {exc}"),
                details=traceback.format_exc(),
            )
        finally:
            self.fn = None
