import pytest

from app.worker import main


def test_cli_requires_explicit_inference_opt_in_before_constructing_resources(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", "invalid-private-url")
    with pytest.raises(SystemExit) as error:
        main(["--once"])
    assert error.value.code == 2
    output = capsys.readouterr().err
    assert "inference is disabled" in output
    assert "private" not in output
