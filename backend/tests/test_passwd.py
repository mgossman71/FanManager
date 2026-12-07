"""fanmanager-passwd: hash in config, generated password kept root-only for reference."""
import os
import stat

from fanmanager.web.auth import verify_password_hash
from fanmanager.web.passwd import main


def _hash(cfg):
    return next(l.split("=", 1)[1] for l in cfg.read_text().splitlines()
                if l.startswith("FANMANAGER_ADMIN_PASSWORD_HASH="))


def test_generate_saves_reference_copy_root_only(tmp_path, capsys):
    cfg, saved = tmp_path / "config.env", tmp_path / "saved"
    assert main(["--config", str(cfg), "--generate", "--save-file", str(saved)]) == 0
    text = saved.read_text()
    pw = next(l.split(": ", 1)[1] for l in text.splitlines() if l.startswith("password: "))
    assert verify_password_hash(pw, _hash(cfg))
    assert stat.S_IMODE(os.stat(saved).st_mode) == 0o600
    assert str(saved) in capsys.readouterr().out


def test_if_unset_keeps_existing(tmp_path):
    cfg, saved = tmp_path / "config.env", tmp_path / "saved"
    main(["--config", str(cfg), "--generate", "--save-file", str(saved)])
    before = (_hash(cfg), saved.read_text())
    main(["--config", str(cfg), "--generate", "--if-unset", "--save-file", str(saved)])
    assert (_hash(cfg), saved.read_text()) == before


def test_typed_password_removes_stale_saved_copy(tmp_path, monkeypatch):
    cfg, saved = tmp_path / "config.env", tmp_path / "saved"
    main(["--config", str(cfg), "--generate", "--save-file", str(saved)])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "my-own-password")
    assert main(["--config", str(cfg), "--save-file", str(saved)]) == 0
    assert not saved.exists()
    assert verify_password_hash("my-own-password", _hash(cfg))
