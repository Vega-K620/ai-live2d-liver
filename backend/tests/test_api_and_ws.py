from __future__ import annotations

import io
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import PROJECT_ROOT
from app.main import create_app


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    app = create_app(
        config_path=tmp_path / "absent_config.yaml",
        project_root=PROJECT_ROOT,
    )
    return TestClient(app)


def test_health_model_assets_and_static_mounts(client: TestClient) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    health_data = health.json()
    assert health_data["status"] == "ok"
    assert health_data["using_example_fallback"] is True
    assert health_data["persona_id"] == "geek_girl"

    summary = client.get("/api/config/summary")
    assert summary.status_code == 200
    assert summary.json()["persona"]["name"] == "小星"

    model = client.get("/api/model")
    assert model.status_code == 200
    model_data = model.json()
    assert model_data["cubism_core_url"] == "/static/cubism/live2dcubismcore.min.js"
    assert model_data["cubism_core_exists"] is True
    assert model_data["model_json_url"] == "/static/models/gemini/gemini.model3.json"
    assert model_data["model_json_exists"] is True
    assert model_data["has_physics"] is True
    assert model_data["has_motions"] is False
    assert len(model_data["expressions"]) == 9
    assert {"ParamMouthOpenY", "ParamA", "ParamI", "ParamU", "ParamE", "ParamO", "ParamSilence"}.issubset(
        set(model_data["vowel_params"])
    )

    assets = client.get("/api/assets")
    assert assets.status_code == 200
    assert set(assets.json()["categories"].keys()) == {"backgrounds", "bgm", "sfx", "voices"}

    # Verify read-only static mounts actually serve workspace assets
    cubism_resp = client.get("/static/cubism/live2dcubismcore.min.js")
    assert cubism_resp.status_code == 200
    assert "Live2DCubismCore" in cubism_resp.text[:500]

    model_json_resp = client.get("/static/models/gemini/gemini.model3.json")
    assert model_json_resp.status_code == 200
    assert model_json_resp.json()["FileReferences"]["Moc"] == "gemini.moc3"


def test_debug_sample_audio_and_upload_roundtrip(client: TestClient) -> None:
    sample_resp = client.get("/api/debug/sample-audio")
    assert sample_resp.status_code == 200
    assert sample_resp.headers["content-type"].startswith("audio/wav")
    with wave.open(io.BytesIO(sample_resp.content), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 22050
        assert wf.getnframes() > 22050 * 3

    upload_resp = client.post(
        "/api/debug/audio",
        files={"file": ("clip.wav", sample_resp.content[:4096], "audio/wav")},
    )
    assert upload_resp.status_code == 200
    meta = upload_resp.json()
    assert meta["audio_url"].startswith("/api/debug/audio/")

    fetch_resp = client.get(meta["audio_url"])
    assert fetch_resp.status_code == 200
    assert fetch_resp.content == sample_resp.content[:4096]


def test_ws_stage_and_control_event_forwarding(client: TestClient) -> None:
    with client.websocket_connect("/ws/stage") as ws_stage:
        initial_stage = ws_stage.receive_json()
        assert initial_stage["type"] == "stage.snapshot"
        assert initial_stage["payload"]["expression"] == "normal"
        assert initial_stage["payload"]["camera"]["preset"] == "bust"
        assert initial_stage["payload"]["transparent"] is False

        with client.websocket_connect("/ws/control") as ws_control:
            ctrl_snapshot = ws_control.receive_json()
            assert ctrl_snapshot["type"] == "stage.snapshot"
            ctrl_telemetry = ws_control.receive_json()
            assert ctrl_telemetry["type"] == "control.telemetry"
            assert ctrl_telemetry["payload"]["stage_clients"] == 1

            # 1. Expression change
            ws_control.send_json({"type": "live2d.expression", "payload": {"expression": "happy"}})
            stage_expr = ws_stage.receive_json()
            assert stage_expr["type"] == "live2d.expression"
            assert stage_expr["payload"]["expression"] == "happy"

            # 2. Motion trigger via control.manual_stage wrapper
            ws_control.send_json(
                {
                    "type": "control.manual_stage",
                    "payload": {"action": "motion", "motion": "celebrate", "intensity": 1.2},
                }
            )
            stage_motion = ws_stage.receive_json()
            assert stage_motion["type"] == "live2d.motion"
            assert stage_motion["payload"]["motion"] == "celebrate"
            assert stage_motion["payload"]["intensity"] == 1.2

            # 3. Camera preset
            ws_control.send_json(
                {"type": "live2d.camera", "payload": {"preset": "corner_right", "duration_ms": 500}}
            )
            stage_cam = ws_stage.receive_json()
            assert stage_cam["type"] == "live2d.camera"
            assert stage_cam["payload"]["preset"] == "corner_right"
            assert stage_cam["payload"]["duration_ms"] == 500

            # 4. Transparent toggle
            ws_control.send_json({"type": "stage.transparent", "payload": {"transparent": True}})
            stage_trans = ws_stage.receive_json()
            assert stage_trans["type"] == "stage.transparent"
            assert stage_trans["payload"]["transparent"] is True

            # 5. Speech audio enqueue & stage receipt
            ws_control.send_json(
                {
                    "type": "speech.enqueue",
                    "payload": {
                        "utterance_id": "test_utt_1",
                        "text": "五元音口型测试",
                        "audio_url": "/api/debug/sample-audio",
                    },
                }
            )
            stage_speech = ws_stage.receive_json()
            assert stage_speech["type"] == "speech.enqueue"
            assert stage_speech["payload"]["utterance_id"] == "test_utt_1"

            ws_stage.send_json({"type": "speech.started", "payload": {"utterance_id": "test_utt_1"}})
            state_resp = client.get("/api/stage/state").json()
            assert state_resp["speaking"] is True
            assert state_resp["expression"] == "happy"
            assert state_resp["transparent"] is True
            assert state_resp["camera"]["preset"] == "corner_right"

            ws_stage.send_json({"type": "speech.finished", "payload": {"utterance_id": "test_utt_1"}})
            assert client.get("/api/stage/state").json()["speaking"] is False

            # 6. Invalid expression yields control.error without dropping connection
            ws_control.send_json({"type": "live2d.expression", "payload": {"expression": "nonexistent"}})
            seen_error = False
            for _ in range(40):
                msg = ws_control.receive_json()
                if msg["type"] == "control.error":
                    seen_error = True
                    break
            assert seen_error is True

            # 7. Emergency mute / interrupt still works on the same connection
            ws_control.send_json({"type": "speech.interrupt", "payload": {}})
            stage_interrupt = ws_stage.receive_json()
            assert stage_interrupt["type"] == "speech.interrupt"
