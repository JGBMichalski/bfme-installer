import pytest

from bfme_wizard.engine.errors import SetupError
from bfme_wizard.engine.game_options import GameOptions
from bfme_wizard.engine.games import GAMES
from bfme_wizard.engine.paths import Paths

BFME1 = GAMES[0]


def options(tmp_path):
    return GameOptions(Paths(tmp_path), BFME1)


def test_set_makes_the_file(tmp_path):
    options(tmp_path).set("TextureReduction", "100")

    assert options(tmp_path).read() == {"TextureReduction": "100"}


def test_set_changes_one_entry_and_keeps_the_rest(tmp_path):
    target = options(tmp_path)
    target.file.parent.mkdir(parents=True)
    target.file.write_text("Brightness = 50\nMaxParticleCount = 0\nResolution = 1920 1200\n")

    target.set("maxparticlecount", "100")

    assert target.read() == {"Brightness": "50", "MaxParticleCount": "100", "Resolution": "1920 1200"}


@pytest.mark.parametrize(("name", "value"), [("bad name", "1"), ("", "1"), ("Resolution", ""), ("Resolution", "a\nb")])
def test_set_refuses_bad_input(tmp_path, name, value):
    with pytest.raises(SetupError):
        options(tmp_path).set(name, value)
