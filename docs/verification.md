# Real speech upgrade and verification — 17 December 2026

## Implemented
- Real multilingual CTranslate2 Whisper Small (CPU, int8) and eSpeak NG English/Urdu voices are the default setup.
- Explicit real speech preflight before routing, no fake fallback in the real seed, local model cache, status endpoint and real-mode UI.
- Fixed a real incompatibility with PyAV 19 by decoding validated PCM into a mono 16 kHz float32 array using NumPy/SciPy. Supports 8/16/24/32-bit integer PCM, resampling, stereo downmix; rejects silence.
- Actual local VAD and speech recognition; honest support replies that do not claim to perform external bookings/refunds.
- Prior improvements: protected auth/refresh, audio limits and storage, worker recovery, DB integrity, frontend recording/session recovery, CI.

## Tests
- Final automated suite: **149 passed, 0 failed, 0 skipped**, real disposable PostgreSQL 16 (110.38 s; 1 dependency deprecation warning).
- All ten migrations and schema drift check passed in the prior audit. TypeScript + Vite production build passed after real-mode frontend changes.
- Actual multilingual Whisper Small weights loaded; real startup preflight passed English and Urdu synthesized audio.
- Real English audio through Chromium, FastAPI, PostgreSQL, a separate worker and actual Whisper Small: input "I would like to book an appointment." transcribed exactly. Actual eSpeak generated a WAV response and browser fetched it successfully. A later test of the complete two-language browser flow was interrupted; not reported as a full pass.
- Whisper Tiny also correctly recognized two distinct synthesized English clips and an authentic public-domain human audio sample (Whisper project JFK test clip); Urdu tiny-model recognition was imperfect.
- Prior deterministic browser test passed registration, recording with synthetic mic, WAV upload, job, audio, reload, end and logout.

## Scope and outstanding validation
Actual model weights and eSpeak were tested with local downloaded files. First-start automated model download and the native Windows helper scripts need validation on the target Windows computer. Physical microphone hardware, accuracy across diverse speakers/accents/noise and actual human listening quality are not guaranteed. eSpeak is robotic but spoken rather than tone-only output. The assistant uses rules rather than a general LLM, and does not integrate with external clinic/order systems. Do not deploy publicly before operational security, privacy, load testing and applicable compliance review. The model weights are not embedded in the ZIP.

An additional authentic Urdu recording test could not be completed: the execution environment blocked an unexpected external telemetry connection associated with the inference runtime. No successful human-Urdu inference result is claimed.

## Native-only packaging revision
Removed all container configuration, server proxy configuration specific to containers, and container-based CI services. Added setup-local.ps1 and start-local.ps1; updated the CI workflow to start native PostgreSQL. Application logic was unchanged from the 149-test revision.
