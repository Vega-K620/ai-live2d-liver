from __future__ import annotations

from pathlib import Path

from app.config import PROJECT_ROOT, load_settings


def test_config_falls_back_to_example_when_config_yaml_missing(tmp_path: Path) -> None:
    missing_config = tmp_path / "nonexistent_config.yaml"
    settings = load_settings(config_path=missing_config, project_root=PROJECT_ROOT)

    assert settings.using_example_fallback is True
    assert settings.config_source == "config/config.example.yaml"
    assert settings.config.server.port == 8000
    assert settings.config.live2d.lip_sync_mode == "vowel_hybrid"
    assert settings.persona.id == "geek_girl"
    assert settings.persona.name == "小星"
    assert "happy" in settings.persona.available_expressions


def test_config_prefers_explicit_yaml_when_present(tmp_path: Path) -> None:
    custom_cfg = tmp_path / "config.yaml"
    custom_cfg.write_text(
        """
server:
  host: "127.0.0.1"
  port: 9012
live2d:
  default_transparent: true
  lip_sync_mode: "volume_only"
persona:
  active_file: "config/personas/geek_girl.yaml"
""".strip(),
        encoding="utf-8",
    )

    settings = load_settings(config_path=custom_cfg, project_root=PROJECT_ROOT)

    assert settings.using_example_fallback is False
    assert settings.config.server.port == 9012
    assert settings.config.live2d.default_transparent is True
    assert settings.config.live2d.lip_sync_mode == "volume_only"
    assert settings.persona.id == "geek_girl"
