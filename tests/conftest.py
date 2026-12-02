import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import tcad_bootstrap  # noqa: E402

tcad_bootstrap.ensure_tcad()


@pytest.fixture(autouse=True)
def _data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("TCAD_DATA_DIR", str(tmp_path / "data"))


@pytest.fixture
def demo():
    from tcad.utils.demo_models import demo_assembly

    return demo_assembly()


@pytest.fixture
def plate():
    from tcad.utils.demo_models import test_plate

    return test_plate()
