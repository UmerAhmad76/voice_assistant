import concurrent.futures
import math
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.core.rate_limit import SlidingWindowLimiter
from app.ml.providers.espeak import EspeakTts
from app.ml.providers.faster_whisper import FasterWhisperStt
from app.ml.types import ProviderNotConfigured
from app.services.pipeline import r3
from app.storage.base import audio_key, validate_key
from app.storage.local import LocalAudioStorage
from conftest import wav_bytes


def test_concurrent_content_addressed_writes(tmp_path):
    store = LocalAudioStorage(tmp_path)
    key = audio_key("a" * 64)
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        assert all(uri == "local://" + key for uri in pool.map(lambda _: store.put(key, b"sample"), range(30)))
    assert store.get(key) == b"sample"
    assert not list(tmp_path.rglob("*.tmp"))
    with pytest.raises(ValueError):
        validate_key(key + "\n")


def test_rate_limit_eviction(monkeypatch):
    clock = iter([1.0, 62.0])
    monkeypatch.setattr("app.core.rate_limit.time.monotonic", lambda: next(clock))
    limiter = SlidingWindowLimiter(2)
    limiter.check("old")
    limiter.check("new")
    assert set(limiter._hits) == {"new"}


def test_production_configuration_rejects_placeholder():
    with pytest.raises(ValueError):
        Settings(database_url="postgresql+psycopg://localhost/test", jwt_secret="CHANGE_ME_" * 4, app_env="production")


def test_nan_confidence_fails_closed():
    assert r3(math.nan) == 0.0
    assert r3(math.inf) == 0.0


def test_whisper_instances_use_their_own_model_configuration(monkeypatch):
    loaded = []
    def init(size, **kwargs):
        loaded.append((size, kwargs))
        return object()
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=init))
    small, medium = FasterWhisperStt({"model_size": "small"}), FasterWhisperStt({"model_size": "medium"})
    assert small._load() is small._load()
    assert small._load() is not medium._load()
    assert [s for s, _ in loaded] == ["small", "medium"]


def test_espeak_adapter_uses_stdin_and_validates_output(monkeypatch):
    wav = wav_bytes(seed=42)
    def run(args, **kwargs):
        assert args[0] == "espeak-ng"
        assert "hello" not in args and kwargs["input"] == b"hello"
        Path(args[args.index("-w") + 1]).write_bytes(wav)
    monkeypatch.delenv("ESPEAK_NG_PATH", raising=False)
    monkeypatch.setattr(subprocess, "run", run)
    result = EspeakTts().synthesize("hello", language="en")
    assert (result.sample_rate_hz, result.duration_ms, result.audio_wav) == (16000, 1000, wav)
    with pytest.raises(ProviderNotConfigured):
        EspeakTts({"speed": "--help"}).synthesize("hello", language="en")


def test_my_conversations_filter_and_has_audio(venv):
    owner, other = venv.user("operator"), venv.user()
    mine = venv.conversation(owner)
    foreign = venv.conversation(other)
    items = venv.client.get("/api/v1/conversations?mine=true", headers=owner.headers).json()["items"]
    assert [row["id"] for row in items] == [mine]
    assert foreign not in [row["id"] for row in items]
    result = venv.talk(owner, mine, "I want an appointment")
    assert result["status"] == "succeeded"
    assert all(t["has_audio"] for t in venv.turns(owner, mine))


def test_real_seed_removes_fake_routes(venv):
    from app.services.models_service import seed_demo_models, seed_real_models
    from app.repositories.model_registry import active_routes, active_language_id
    with venv.Session() as db:
        try:
            seed_real_models(db)
            assert all(spec.provider != "fake" for specs in active_routes(db).values() for spec in specs)
            assert active_language_id(db) is None
        finally:
            seed_demo_models(db)


def test_chunked_over_limit_returns_413(client):
    def chunks():
        yield b"{" + b" " * 7_000_000
        yield b" " * 7_000_000 + b"}"
    response = client.post("/api/v1/auth/register", content=chunks(), headers={"content-type": "application/json"})
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_pcm_decoder_resamples_stereo_and_rejects_silence():
    np = pytest.importorskip("numpy")
    pytest.importorskip("scipy")
    import io
    import wave
    from app.ml.providers.faster_whisper import pcm_to_float
    from app.ml.types import ProviderRejected

    def make(samples, rate):
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(samples.astype("<i2").tobytes())
        return out.getvalue()

    data = np.tile([8000, 16000], (22050, 1))
    audio, duration = pcm_to_float(make(data, 22050))
    assert audio.shape == (16000,) and audio.dtype == np.float32 and duration == 1000
    assert np.isclose(np.median(audio), 12000 / 32768, atol=0.002)
    with pytest.raises(ProviderRejected):
        pcm_to_float(make(np.zeros((8000, 2)), 8000))


def test_speech_mode_reflects_actual_routes(venv):
    from app.services.models_service import seed_demo_models, seed_real_models
    assert venv.client.get("/health/speech").json() == {"mode": "test"}
    with venv.Session() as db:
        try:
            seed_real_models(db)
            assert venv.client.get("/health/speech").json() == {"mode": "real"}
        finally:
            seed_demo_models(db)
