import pytest


@pytest.fixture(autouse=True)
def _no_live_model(monkeypatch):
    """Keep tests off the live model, even when a key is configured."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr("briefing.env.load_env", lambda **_kwargs: None)
