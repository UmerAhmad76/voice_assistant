"""Real browser + API + worker smoke on the local fake speech profile."""
import io
import os
import wave
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

buf = io.BytesIO()
with wave.open(buf, "wb") as audio:
    audio.setnchannels(1)
    audio.setsampwidth(2)
    audio.setframerate(16000)
    audio.writeframes(b"\x00\x00" * 16000)
wav = buf.getvalue()

with sync_playwright() as pw:
    args = ["--no-sandbox", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"]
    if os.getenv("CHROMIUM_PATH"):
        args.extend(["--disable-gpu", "--disable-software-rasterizer", "--no-zygote", "--single-process",
                     "--disable-features=Vulkan", "--use-gl=disabled"])
    browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None, args=args)
    context = browser.new_context(viewport={"width": 1280, "height": 900}, permissions=["microphone"])
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto("http://localhost:5173")
    page.get_by_role("button", name="Create an account").click()
    page.get_by_label("Your name").fill("Demo Tester")
    page.get_by_label("Email address").fill(f"{uuid4().hex[:12]}@example.com")
    page.get_by_label("Password").fill("not-a-real-password-123")
    page.get_by_role("button", name="Create account", exact=True).click()
    expect(page.get_by_role("button", name="Start a conversation")).to_be_visible(timeout=20000)
    page.get_by_role("button", name="Start a conversation").click()
    expect(page.get_by_role("button", name="Tap to speak")).to_be_visible()
    page.get_by_label("Listening for").select_option("en")
    page.locator('input[type="file"]').set_input_files({"name":"test.wav","mimeType":"audio/wav","buffer":wav})
    expect(page.locator(".turn-assistant")).to_contain_text("appointment", timeout=30000)
    expect(page.locator(".turn-user")).to_contain_text("book an appointment")
    expect(page.get_by_role("button", name="Listen to spoken reply")).to_be_visible()
    with page.expect_response(lambda response: "/audio" in response.url and response.request.method == "GET") as result:
        page.get_by_role("button", name="Listen to spoken reply").click()
    assert result.value.status == 200 and "audio/wav" in result.value.headers.get("content-type", "")
    # Record from Chromium's synthetic microphone (not physical hardware).
    page.get_by_role("button", name="Tap to speak").click()
    expect(page.get_by_role("button", name="Finish recording", exact=False)).to_be_visible(timeout=10000)
    page.wait_for_timeout(1200)
    page.get_by_role("button", name="Finish recording", exact=False).click()
    expect(page.locator(".turn-assistant")).to_have_count(2, timeout=30000)
    page.reload()
    expect(page.locator(".turn-assistant")).to_have_count(2, timeout=20000)
    page.get_by_role("button", name="End conversation").click()
    expect(page.get_by_role("button", name="Start a conversation")).to_be_visible()
    page.get_by_role("button", name="Sign out").click()
    expect(page.get_by_role("button", name="Sign in", exact=True)).to_be_visible()
    assert not errors, errors
    browser.close()
print("Browser smoke PASS: registration, domain, WAV upload, worker reply, audio download, synthetic microphone, reload session, end, logout.")
