import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

FIXTURES = ROOT / "fixtures"


@pytest.fixture
def oglasi_html() -> str:
    return (FIXTURES / "oglasi_4014974.html").read_text(encoding="utf-8", errors="ignore")


@pytest.fixture
def cityexpert_html() -> str:
    return (FIXTURES / "cityexpert_45837.html").read_text(encoding="utf-8", errors="ignore")
