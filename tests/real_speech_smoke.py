"""Real model browser acceptance test. Requires the running real-profile API/worker/UI.
Install backend requirements-ml.txt + playwright; install Chromium and eSpeak NG.
An optional human Urdu WAV can be supplied with URDU_TEST_WAV.
"""
import io
import os
import sys
from pathlib import Path
from uuid import uuid4
import wave

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.ml.providers.espeak import EspeakTts

tts = EspeakTts()
en = tts.synthesize("I would like to book an appointment.", language="en").audio_wav
ur = Path(os.environ["URDU_TEST_WAV"]).read_bytes() if os.getenv("URDU_TEST_WAV") else tts.synthesize(
    "مجھے ڈاکٹر سے ملاقات کرنی ہے۔", language="ur").audio_wav

with sync_playwright() as pw:
    args = ["--no-sandbox"]
    if os.getenv("CHROMIUM_PATH"):
        args.extend(["--disable-gpu", "--disable-software-rasterizer", "--no-zygote", "--single-process",
                     "--disable-features=Vulkan", "--use-gl=disabled"])
    browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None, args=args)
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto("http://localhost:5173")
    assert page.request.get("http://localhost:5173/health/speech").json() == {"mode": "real"}
    page.get_by_role("button", name="Create an account").click()
    page.get_by_label("Your name").fill("Real Speech Tester")
    page.get_by_label("Email address").fill(f"{uuid4().hex[:12]}@example.com")
    page.get_by_label("Password").fill("not-a-real-password-123")
    page.get_by_role("button", name="Create account", exact=True).click()
    expect(page.get_by_role("button", name="Start a conversation")).to_be_visible(timeout=20000)
    page.get_by_role("button", name="Start a conversation").click()
    expect(page.get_by_role("button", name="Tap to speak")).to_be_visible()
    expect(page.get_by_text("Real speech providers configured.", exact=False)).to_be_visible()
    for i, (lang, clip) in enumerate([("en", en), ("ur", ur)], 1):
        page.get_by_label("Listening for").select_option(lang if lang == "en" else "auto")
        page.locator('input[type="file"]').set_input_files({"name":f"{lang}.wav","mimeType":"audio/wav","buffer":clip})
        expect(page.locator(".turn-assistant")).to_have_count(i, timeout=180000)
        user = page.locator(".turn-user").last.inner_text()
        assistant = page.locator(".turn-assistant").last.inner_text()
        print(f"{lang} transcript: {user}\n{lang} reply: {assistant}", flush=True)
        if lang == "en":
            assert "appointment" in user.lower() and "appointment" in assistant.lower(), (user, assistant)
        else:
            assert any("\u0600" <= c <= "\u06ff" for c in user), user
        with page.expect_response(lambda r: "/audio" in r.url and r.request.method == "GET", timeout=15000) as response:
            page.get_by_role("button", name="Listen to spoken reply").last.click()
        r = response.value
        assert r.ok and "audio/wav" in r.headers.get("content-type", "")
        audio = r.body()
        with wave.open(io.BytesIO(audio)) as w:
            assert w.getframerate() == 22050 and w.getnframes() > 0
        assert audio != clip
    page.reload()
    expect(page.locator(".turn-assistant")).to_have_count(2, timeout=20000)
    page.get_by_role("button", name="End conversation").click()
    expect(page.get_by_role("button", name="Start a conversation")).to_be_visible()
    page.get_by_role("button", name="Sign out").click()
    expect(page.get_by_role("button", name="Sign in", exact=True)).to_be_visible()
    assert not errors, errors
    browser.close()
print("Real speech browser smoke PASS: two distinct audio inputs, actual transcripts, generated replies, actual WAV synthesis, restored session, logout.")
