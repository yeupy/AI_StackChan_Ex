import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import stress_logger  # noqa: E402


def test_build_stream_config_payload_omits_resolution():
    payload = stress_logger.build_stream_config_payload(fps=10, quality=80)
    assert payload == {"fps": 10, "quality": 80}
    assert "resolution" not in payload


def test_suggest_fallback_steps():
    assert "-> 10" in stress_logger.suggest_fallback(fps=12, quality=80)
    assert "-> 8" in stress_logger.suggest_fallback(fps=10, quality=80)
    assert "-> 75" in stress_logger.suggest_fallback(fps=8, quality=80)
    assert "-> 65" in stress_logger.suggest_fallback(fps=8, quality=75)
    assert "lowest fallback tier" in stress_logger.suggest_fallback(fps=8, quality=65)
