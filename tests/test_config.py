import os

from app.config import load_env_file


def test_env_file_fills_missing_values_only(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("# comment\nRA_TEST_A=from_file   # trailing note\nRA_TEST_B=from_file\nRA_TEST_EMPTY=\n")
    monkeypatch.setenv("RA_TEST_B", "from_env")
    monkeypatch.delenv("RA_TEST_A", raising=False)
    load_env_file(f)
    assert os.environ["RA_TEST_A"] == "from_file"
    assert os.environ["RA_TEST_B"] == "from_env"
    assert "RA_TEST_EMPTY" not in os.environ
    monkeypatch.delenv("RA_TEST_A")
