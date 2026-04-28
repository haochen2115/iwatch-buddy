"""Tests for config.py."""

from iwatch_buddy import config


def test_load_default(tmp_home_env):
    """Test loading default config when file doesn't exist."""
    cfg = config.load(tmp_home_env / "config.toml")
    assert cfg.ntfy.server == "https://ntfy.sh"
    assert cfg.ntfy.prompt_topic == ""
    assert cfg.ntfy.response_topic == ""


def test_save_and_load(tmp_home_env):
    """Test saving and loading config."""
    path = tmp_home_env / "config.toml"

    cfg = config.Config()
    cfg.ntfy.server = "https://ntfy.sh"
    cfg.ntfy.prompt_topic = "prompt-abc"
    cfg.ntfy.response_topic = "resp-abc"

    config.save(cfg, path)
    assert path.exists()

    cfg2 = config.load(path)
    assert cfg2.ntfy.server == "https://ntfy.sh"
    assert cfg2.ntfy.prompt_topic == "prompt-abc"
    assert cfg2.ntfy.response_topic == "resp-abc"


def test_save_permissions(tmp_home_env):
    """Test config is saved with mode 0600."""
    path = tmp_home_env / "config.toml"

    cfg = config.Config()
    config.save(cfg, path)

    mode = path.stat().st_mode & 0o777
    assert mode == 0o600


def test_config_dict(tmp_home_env):
    """Test config.to_dict()."""
    cfg = config.Config()
    cfg.ntfy.prompt_topic = "p"
    cfg.ntfy.response_topic = "r"

    d = cfg.to_dict()
    assert d["ntfy"]["prompt_topic"] == "p"
    assert d["ntfy"]["response_topic"] == "r"
    assert d["ntfy"]["server"] == "https://ntfy.sh"
