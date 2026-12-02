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


@pytest.fixture
def halo_rendered_html() -> str:
    return (FIXTURES / "halo_rendered.html").read_text(encoding="utf-8", errors="ignore")


@pytest.fixture
def zida_rendered_html() -> str:
    return (FIXTURES / "zida_rendered.html").read_text(encoding="utf-8", errors="ignore")


@pytest.fixture
def cityexpert_live_html() -> str:
    return (FIXTURES / "cityexpert_10221.html").read_text(encoding="utf-8", errors="ignore")


@pytest.fixture
def halo_live_html() -> str:
    return (FIXTURES / "halooglasi_5425645912090.html").read_text(encoding="utf-8", errors="ignore")
