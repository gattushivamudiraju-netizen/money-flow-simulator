import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mfs import safety  # noqa: E402
from mfs.safety import guard  # noqa: E402


class FakeSt(types.ModuleType):
    def __init__(self):
        super().__init__("streamlit")
        self.warnings = []

    def warning(self, text):
        self.warnings.append(text)

    def expander(self, _label):
        class Ctx:
            def __enter__(self_):
                return self_

            def __exit__(self_, *a):
                return False
        return Ctx()

    def code(self, _text):
        pass


def test_guard_catches_errors_and_keeps_going(monkeypatch):
    fake = FakeSt()
    monkeypatch.setitem(sys.modules, "streamlit", fake)
    safety.ERRORS.clear()

    @guard("River")
    def broken():
        raise KeyError("sector")

    assert broken() is None                                   # no crash
    assert "River" in fake.warnings[0] and safety.ERRORS[-1]["where"] == "River"
    assert guard("Fine")(lambda x: x * 2)(21) == 42             # normal results pass through
    for _ in range(30):
        broken()
    assert len(safety.ERRORS) == safety.MAX_ERRORS              # the list stays small


def test_guard_lets_streamlit_page_controls_through():
    class RerunException(BaseException):                      # Streamlit's controls are BaseExceptions
        pass

    @guard("Page")
    def rerun():
        raise RerunException()

    with pytest.raises(RerunException):
        rerun()
