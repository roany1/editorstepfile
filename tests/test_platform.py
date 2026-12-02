"""Platform / environment checks (run on every CI runner)."""
import platform
import struct
import sys

from tcad.utils.paths import autosave_dir, user_data_dir


def test_64bit_interpreter():
    assert struct.calcsize("P") * 8 == 64


def test_native_architecture_reported():
    # on Apple Silicon this must be arm64 (no Rosetta); recorded in CI logs
    print("machine:", platform.machine(), "platform:", sys.platform)
    assert platform.machine().lower() in ("x86_64", "amd64", "arm64", "aarch64")


def test_user_dirs_writable(tmp_path):
    p = user_data_dir() / "probe.txt"
    p.write_text("ok")
    assert p.read_text() == "ok" and autosave_dir().is_dir()


def test_occt_and_qt_import():
    import OCP  # noqa: F401
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing  # noqa: F401
    import PySide6  # noqa: F401
