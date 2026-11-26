"""engine.config: reads and writes config.env."""

import re

import pytest

from bfme_wizard.engine.config import DEFAULT_PROTONPATH, Config, ConfigError, ConfigFile


@pytest.fixture
def path(tmp_path):
    return tmp_path / "config.env"


def test_no_file_and_no_environment_means_the_defaults(path):
    assert ConfigFile(path).load({}) == Config("vulkan", False, DEFAULT_PROTONPATH, {})


def test_the_environment_is_used(path):
    config = ConfigFile(path).load({"BFME_GRAPHICS": "opengl", "BFME_PROTONPATH": "GE-Proton10-1"})
    assert (config.graphics, config.graphics_chosen, config.protonpath) == ("opengl", True, "GE-Proton10-1")


def test_the_file_wins_over_the_environment(path):
    path.write_text("BFME_GRAPHICS=opengl\n")
    assert ConfigFile(path).load({"BFME_GRAPHICS": "vulkan"}).graphics == "opengl"


def test_an_empty_value_is_not_a_choice(path):
    path.write_text("BFME_GRAPHICS=\nBFME_PROTONPATH=\n")
    config = ConfigFile(path).load({})
    assert (config.graphics, config.graphics_chosen, config.protonpath) == ("vulkan", False, DEFAULT_PROTONPATH)


def test_an_unknown_backend_is_refused(path):
    path.write_text("BFME_GRAPHICS=direct3d\n")
    with pytest.raises(ConfigError, match='BFME_GRAPHICS must be vulkan or opengl, not "direct3d".'):
        ConfigFile(path).load({})


def test_extra_env_is_split_into_variables(path):
    path.write_text('BFME_EXTRA_ENV="DXVK_HUD=fps WINEDEBUG=-all NOEQUALS"\n')
    assert ConfigFile(path).load({}).extra_env == {"DXVK_HUD": "fps", "WINEDEBUG": "-all"}


def test_the_file_syntax(path):
    path.write_text("# a comment\n\nexport BFME_A=1\n  BFME_B='two words'\nBFME_C=\"3\"\nnot a line\nBFME_D=x=y\n")
    assert ConfigFile(path).read() == {"BFME_A": "1", "BFME_B": "two words", "BFME_C": "3", "BFME_D": "x=y"}


def test_save_replaces_the_key_and_keeps_everything_else(path):
    path.write_text("BFME_NVIDIA=1\n# keep me\nBFME_GRAPHICS=vulkan\nexport BFME_GRAPHICS=vulkan\n")
    ConfigFile(path).save("BFME_GRAPHICS", "opengl")
    assert path.read_text() == "BFME_NVIDIA=1\n# keep me\nBFME_GRAPHICS=opengl\n"
    assert [p.name for p in path.parent.iterdir()] == ["config.env"]


def test_save_makes_the_folder_and_file(tmp_path):
    path = tmp_path / "new" / "config.env"
    ConfigFile(path).save("BFME_GRAPHICS", "opengl")
    assert path.read_text() == "BFME_GRAPHICS=opengl\n"


# Saving and reading back


def test_a_saved_choice_is_read_back(path):
    path.write_text("BFME_NVIDIA=1\n# keep me\n")

    ConfigFile(path).save("BFME_GRAPHICS", "opengl")

    assert path.read_text() == "BFME_NVIDIA=1\n# keep me\nBFME_GRAPHICS=opengl\n"
    config = ConfigFile(path).load({})
    assert (config.graphics, config.graphics_chosen) == ("opengl", True)
    assert ConfigFile(path).read()["BFME_NVIDIA"] == "1"

    ConfigFile(path).save("BFME_GRAPHICS", "vulkan")

    assert ConfigFile(path).load({}).graphics == "vulkan"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("BFME_GRAPHICS=opengl\n", "opengl"),
        ("export BFME_GRAPHICS=opengl\n", "opengl"),
        ("BFME_GRAPHICS='opengl'\n", "opengl"),
        ('BFME_GRAPHICS="opengl"\n', "opengl"),
        ("  BFME_GRAPHICS=opengl\n", "opengl"),
        ("BFME_GRAPHICS=\n", "vulkan"),
    ],
)
def test_the_backend_in_each_file_syntax(path, text, expected):
    path.write_text(text)
    assert ConfigFile(path).load({}).graphics == expected


# The graphics card


def test_the_other_graphics_settings_default_to_today(path):
    config = ConfigFile(path).load({})

    assert config.gpu == "auto"


def test_the_other_graphics_settings_are_read(path):
    path.write_text("BFME_GPU=integrated\n")
    config = ConfigFile(path).load({})

    assert config.gpu == "integrated"


@pytest.mark.parametrize(
    "text, message",
    [
        ("BFME_GPU=nvidia\n", 'BFME_GPU must be auto, dedicated or integrated, not "nvidia".'),
    ],
)
def test_a_wrong_value_is_refused(path, text, message):
    path.write_text(text)

    with pytest.raises(ConfigError, match=re.escape(message)):
        ConfigFile(path).load({})


def test_storage_dir_is_loaded_saved_with_spaces_and_deleted(path):
    target = "/run/media/alice/My External SSD/BFME"
    ConfigFile(path).save("BFME_GRAPHICS", "opengl")
    ConfigFile(path).save("BFME_STORAGE_DIR", target)

    config = ConfigFile(path).load({})
    assert str(config.storage_dir) == target

    ConfigFile(path).delete("BFME_STORAGE_DIR")
    config = ConfigFile(path).load({})
    assert config.storage_dir is None
    assert config.graphics == "opengl"


def test_relative_storage_dir_is_refused(path):
    path.write_text("BFME_STORAGE_DIR=relative/folder\n")

    with pytest.raises(ConfigError, match='BFME_STORAGE_DIR must be an absolute path, not "relative/folder".'):
        ConfigFile(path).load({})


def test_save_refuses_newlines(path):
    with pytest.raises(ConfigError, match="cannot contain a newline"):
        ConfigFile(path).save("BFME_STORAGE_DIR", "/a\n/b")
