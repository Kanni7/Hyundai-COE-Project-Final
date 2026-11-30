"""MYRA car architecture endpoints: the car LLM (/car/understand), the cloud/local ASR switch, saved profiles."""
from fastapi.testclient import TestClient

from bhashadrive.api.server import create_app
from bhashadrive.config import AppConfig
from bhashadrive.tests.fakes_v2 import make_pipeline


class FakeCarLLM:
    name = "fake-car-llm"

    def interpret(self, text, state=None):
        if "capital" in text:
            return [], "Canberra.", 0.01
        return [{"type": "climate.setTemp", "value": 22}], "", 0.01


def _client(tmp_path, car_llm=None):
    cfg = AppConfig()
    cfg.speaker.store_path = tmp_path / "voiceprints.json"  # never touch the real saved profiles
    return TestClient(create_app(cfg, make_pipeline(), car_llm=car_llm))


def test_understand_returns_commands_or_a_reply(tmp_path):
    c = _client(tmp_path, FakeCarLLM())
    h = c.get("/api/health").json()
    assert h["car_llm_ready"] is True and h["car_llm"] == "fake-car-llm"
    j = c.post("/api/car/understand", json={"text": "set AC to 22", "state": {"climate": {"temp": 24}}}).json()
    assert j["commands"] == [{"type": "climate.setTemp", "value": 22}] and j["reply"] == ""
    assert c.post("/api/car/understand", json={"text": "capital of Australia"}).json()["reply"] == "Canberra."
    assert c.post("/api/interpret", json={"text": "set AC to 22"}).json()["intents"][0]["type"] == "climate.setTemp"


def test_understand_without_the_car_llm_is_503(tmp_path):
    c = _client(tmp_path)
    assert c.get("/api/health").json()["car_llm_ready"] is False
    assert c.post("/api/car/understand", json={"text": "x"}).status_code == 503


def test_profiles_survive_a_restart(tmp_path):
    p = {"parvesh": {"id": "parvesh", "name": "Parvesh", "heightCm": 175}}
    assert _client(tmp_path).put("/api/profiles", json={"profiles": p}).status_code == 200
    assert _client(tmp_path).get("/api/profiles").json()["profiles"] == p  # a new app = backend restarted
    assert _client(tmp_path).put("/api/profiles", json={"profiles": ["x"]}).status_code == 400
