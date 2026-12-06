import pytest

import mudrelay
from mudrelay import cli


def test_env_file_parses_comments_export_and_quotes(tmp_path):
    f = tmp_path / "e.env"
    f.write_text('# c\n\nRELAY_GAME=127.0.0.1:4000\nexport A="x y"\nB=\'z\'\nC=ab#c\n')
    assert cli.load_env_file(str(f)) == {
        "RELAY_GAME": "127.0.0.1:4000",
        "A": "x y",
        "B": "z",
        "C": "ab#c",
    }


@pytest.mark.parametrize("cmd", ["serve", "check"])
def test_missing_env_file_is_a_configuration_error(cmd, capsys):
    assert cli.main([cmd, "--env-file", "/nonexistent/mudrelay.env"]) == 2
    err = capsys.readouterr().err
    assert "[relay] configuration error:" in err
    assert "/nonexistent/mudrelay.env" in err


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"mudrelay {mudrelay.__version__}"


def test_a_command_is_required():
    with pytest.raises(SystemExit) as exc:
        cli.main([])
    assert exc.value.code == 2
