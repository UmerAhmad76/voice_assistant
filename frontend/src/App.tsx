import { FormEvent, useEffect, useRef, useState } from "react";
import { ApiError, apiAudio, apiRequest, refreshSession, setSessionToken } from "./api/client";
import { startWavRecording, WavRecorder } from "./utils/wavRecorder";

type User = {
  id: string;
  email: string;
  display_name: string;
  role: string;
  created_at: string;
};

type AuthResponse = {
  access_token: string;
  expires_in: number;
  user: User;
};

type Conversation = {
  id: string;
  domain: string;
  status: string;
  started_at: string;
};

type Turn = {
  id: string;
  seq: number;
  speaker: "user" | "assistant";
  text: string;
  language_code: string;
  is_code_switched: boolean;
  has_audio: boolean;
  created_at: string;
};

type Job = {
  id: string;
  status: "queued" | "running" | "succeeded" | "failed";
  error_code: string | null;
};

type TurnPage = {
  items: Turn[];
  next_after_seq: number | null;
};

type ConversationPage = {
  items: Conversation[];
};

type AuthMode = "login" | "register";
type LanguageHint = "auto" | "ur" | "en";

const MAX_RECORDING_SECONDS = 55;

const WAVE_HEIGHTS = [
  14, 21, 33, 18, 26, 42, 24, 35, 18, 29, 46, 22, 32, 16, 25, 39, 20, 31, 14,
  24, 38, 19, 30, 43, 22, 34, 17, 26, 40, 20, 31, 15, 23, 36, 18, 28, 42, 21,
  33, 16, 26, 38, 19, 30, 44, 23, 34, 17, 27, 40, 20, 32, 15, 24, 37, 19, 29,
  43, 22, 34, 16, 25, 39, 20, 31, 14, 24, 36, 18, 28, 41, 21, 32, 16, 25, 38,
  19, 30, 43, 22, 33, 17, 26, 39, 20, 31, 15, 23, 36, 18, 29, 42, 21, 32, 16,
  25, 38, 19, 30, 44, 23, 34, 17, 27, 40, 20, 32, 15, 24, 37, 19, 29, 43, 22,
  34, 16, 25, 39, 20, 31, 14,
];

function createIdempotencyKey(): string {
  return crypto.randomUUID();
}

function explainError(error: unknown): string {
  if (error instanceof Error) {
    if (error.message === "Failed to fetch") {
      return "The voice service is not responding. Check that the backend is running, then try again.";
    }
    return error.message;
  }
  return "Something went wrong. Please try again.";
}

function App() {
  const [speechMode, setSpeechMode] = useState<"real" | "test" | "unconfigured" | "unknown">("unknown");
  const [user, setUser] = useState<User | null>(null);
  const [accessToken, setAccessToken] = useState("");
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [authMode, setAuthMode] = useState<AuthMode>("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [languageHint, setLanguageHint] = useState<LanguageHint>("auto");
  const [busy, setBusy] = useState(false);
  const [restoringSession, setRestoringSession] = useState(true);
  const [domain, setDomain] = useState<"healthcare" | "customer_support">("healthcare");
  const [pendingJob, setPendingJob] = useState<Job | null>(null);
  const startingRecorder = useRef(false);
  const [recording, setRecording] = useState(false);
  const [recordingSeconds, setRecordingSeconds] = useState(0);
  const [playingTurnId, setPlayingTurnId] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const recorderRef = useRef<WavRecorder | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioUrlRef = useRef<string | null>(null);

  useEffect(() => {
    let active = true;
    const refreshMode = () => apiRequest<{mode: "real" | "test" | "unconfigured"}>("/health/speech")
      .then(result => { if (active) setSpeechMode(result.mode); })
      .catch(() => { if (active) setSpeechMode("unknown"); });
    void refreshMode();
    const timer = window.setInterval(refreshMode, 30000);
    return () => { active = false; window.clearInterval(timer); };
  }, []);

  useEffect(() => {
    let active = true;
    refreshSession<AuthResponse>()
      .then(async (result) => {
        if (!active) return;
        setAccessToken(result.access_token);
        setUser(result.user);
        const page = await apiRequest<ConversationPage>(
          "/api/v1/conversations?status=active&limit=1&mine=true",
          { accessToken: result.access_token },
        );
        if (active && page.items.length > 0) setConversation(page.items[0]);
      })
      .catch((refreshError: unknown) => {
        if (refreshError instanceof ApiError && refreshError.status === 401) {
          return;
        }
        if (active) setError(explainError(refreshError));
      }).finally(() => { if (active) setRestoringSession(false); });

    return () => {
      active = false;
      void recorderRef.current?.cancel();
      audioRef.current?.pause();
      if (audioUrlRef.current) URL.revokeObjectURL(audioUrlRef.current);
    };
  }, []);

  useEffect(() => {
    if (!recording) return;
    const timer = window.setInterval(
      () =>
        setRecordingSeconds((seconds) =>
          Math.min(seconds + 1, MAX_RECORDING_SECONDS),
        ),
      1000,
    );
    return () => window.clearInterval(timer);
  }, [recording]);

  useEffect(() => {
    if (recording && recordingSeconds >= MAX_RECORDING_SECONDS) {
      void toggleRecording();
    }
  }, [recording, recordingSeconds]);

  useEffect(() => {
    if (!accessToken || !conversation) return;
    let active = true;
    fetchAllTurns(accessToken, conversation.id)
      .then((items) => {
        if (active) setTurns(items);
      })
      .catch((requestError: unknown) => {
        if (active) setError(explainError(requestError));
      });
    return () => {
      active = false;
    };
  }, [accessToken, conversation]);

  async function beginConversation(token: string): Promise<void> {
    if (busy) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const created = await apiRequest<Conversation>(
        "/api/v1/conversations",
        {
          method: "POST",
          accessToken: token,
          idempotencyKey: createIdempotencyKey(),
          body: JSON.stringify({ domain }),
        },
      );
      setTurns([]);
      setConversation(created);
    } catch (requestError) {
      setError(explainError(requestError));
    } finally { setBusy(false); }
  }

  async function submitAuth(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setBusy(true);
    setError("");
    setMessage("");

    try {
      if (authMode === "register") {
        await apiRequest<User>("/api/v1/auth/register", {
          method: "POST",
          body: JSON.stringify({
            email,
            password,
            display_name: displayName,
          }),
        });
      }

      const result = await apiRequest<AuthResponse>("/api/v1/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      setSessionToken(result.access_token);
      setAccessToken(result.access_token);
      setUser(result.user);
      setPassword("");
      const page = await apiRequest<ConversationPage>("/api/v1/conversations?status=active&limit=1&mine=true", {accessToken: result.access_token});
      if (page.items.length) setConversation(page.items[0]);
    } catch (requestError) {
      setError(explainError(requestError));
    } finally {
      setBusy(false);
    }
  }

  async function fetchAllTurns(token: string, conversationId: string): Promise<Turn[]> {
    const items: Turn[] = [];
    let after = 0;
    for (let i = 0; i < 5; i++) {
      const page: TurnPage = await apiRequest<TurnPage>(
        `/api/v1/conversations/${conversationId}/turns?limit=200&after_seq=${after}`, {accessToken: token});
      items.push(...page.items);
      if (page.next_after_seq === null) break;
      after = page.next_after_seq;
    }
    return items;
  }

  async function refreshTurns(token: string, conversationId: string) {
    setTurns(await fetchAllTurns(token, conversationId));
  }

  async function pollJob(job: Job): Promise<void> {
    if (!conversation) return;
    let currentJob = job;
    setPendingJob(job);
    setMessage("Waiting for the worker…");
    for (let attempt = 0; attempt < 120; attempt += 1) {
      if (currentJob.status === "succeeded" || currentJob.status === "failed") break;
      await new Promise(resolve => window.setTimeout(resolve, 1000));
      currentJob = await apiRequest<Job>(`/api/v1/jobs/${job.id}`, {accessToken});
    }
    if (currentJob.status === "failed") {
      setPendingJob(null);
      const code = currentJob.error_code;
      if (code === "PROVIDER_REJECTED" || code === "EMPTY_TRANSCRIPT") {
        throw new Error("No usable speech was detected. Please speak clearly and try again.");
      }
      throw new Error(`Voice turn failed (${code || "unknown"}). Please try again.`);
    }
    if (currentJob.status !== "succeeded") {
      setPendingJob(currentJob);
      setMessage("Still processing. Check the existing job rather than resending your audio.");
      return;
    }
    setPendingJob(null);
    await refreshTurns(accessToken, conversation.id);
    setMessage("Your reply is ready.");
  }

  async function resumeJob() {
    if (!pendingJob) return;
    setBusy(true);
    setError("");
    try { await pollJob(pendingJob); }
    catch (e) { setError(explainError(e)); }
    finally { setBusy(false); }
  }

  async function sendRecording(audio: Blob): Promise<void> {
    if (!accessToken || !conversation || pendingJob) return;
    if (audio.size > 12000000) { setError("WAV files must be no larger than 12 MB."); return; }
    setBusy(true);
    setError("");
    setMessage("Sending your voice…");

    try {
      const formData = new FormData();
      formData.append("audio", audio, "voice-turn.wav");
      if (languageHint !== "auto") {
        formData.append("language_hint", languageHint);
      }

      const job = await apiRequest<Job>(
        `/api/v1/conversations/${conversation.id}/audio-turns`,
        {
          method: "POST",
          accessToken,
          idempotencyKey: createIdempotencyKey(),
          body: formData,
        },
      );

      await pollJob(job);
    } catch (requestError) {
      setMessage("");
      setError(explainError(requestError));
    } finally {
      setBusy(false);
    }
  }

  async function toggleRecording(): Promise<void> {
    if (recording && recorderRef.current) {
      const recorder = recorderRef.current;
      recorderRef.current = null;
      setRecording(false);
      setRecordingSeconds(0);
      try {
        const audio = await recorder.stop();
        await sendRecording(audio);
      } catch (recordingError) {
        setError(explainError(recordingError));
        setMessage("");
      }
      return;
    }

    if (startingRecorder.current || busy || pendingJob) return;
    startingRecorder.current = true;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      recorderRef.current = await startWavRecording();
      setRecordingSeconds(0);
      setRecording(true);
    } catch (recordingError) {
      setError(explainError(recordingError));
    } finally { startingRecorder.current = false; setBusy(false); }
  }

  async function endConversation(): Promise<void> {
    if (!accessToken || !conversation) return;
    setBusy(true);
    setError("");
    try {
      await apiRequest<Conversation>(`/api/v1/conversations/${conversation.id}/end`, {
        method: "POST",
        accessToken,
        body: JSON.stringify({ outcome: "completed" }),
      });
      setConversation(null);
      setTurns([]);
      setMessage("Conversation ended.");
    } catch (requestError) {
      setError(explainError(requestError));
    } finally {
      setBusy(false);
    }
  }

  async function playReply(turn: Turn): Promise<void> {
    if (!accessToken || !conversation) return;
    setError("");
    setPlayingTurnId(turn.id);

    try {
      audioRef.current?.pause();
      if (audioUrlRef.current) URL.revokeObjectURL(audioUrlRef.current);
      const audio = await apiAudio(
        `/api/v1/conversations/${conversation.id}/turns/${turn.id}/audio`,
        accessToken,
      );
      const audioUrl = URL.createObjectURL(audio);
      const player = new Audio(audioUrl);
      audioRef.current = player;
      audioUrlRef.current = audioUrl;
      player.onended = () => {
        URL.revokeObjectURL(audioUrl);
        audioRef.current = null;
        audioUrlRef.current = null;
        setPlayingTurnId("");
      };
      await player.play();
    } catch (playError) {
      audioRef.current?.pause();
      if (audioUrlRef.current) URL.revokeObjectURL(audioUrlRef.current);
      audioRef.current = null;
      audioUrlRef.current = null;
      setPlayingTurnId("");
      setError(explainError(playError));
    }
  }

  async function signOut(): Promise<void> {
    try {
      await apiRequest<void>("/api/v1/auth/logout", { method: "POST" });
    } catch (requestError) {
      setError(explainError(requestError));
      return;
    }
    await recorderRef.current?.cancel();
    recorderRef.current = null;
    setRecording(false);
    setRecordingSeconds(0);
    audioRef.current?.pause();
    if (audioUrlRef.current) URL.revokeObjectURL(audioUrlRef.current);
    setPlayingTurnId("");
    setPendingJob(null);
    setSessionToken("");
    setAccessToken("");
    setUser(null);
    setConversation(null);
    setTurns([]);
    setMessage("");
    setPassword("");
  }

  function showAuth(mode: AuthMode): void {
    setAuthMode(mode);
    setError("");
    setMessage("");
  }

  const formattedTime = `${String(Math.floor(recordingSeconds / 60)).padStart(2, "0")}:${String(recordingSeconds % 60).padStart(2, "0")}`;

  return (
    <main className="page-shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="Sada home">
          <span className="brand-mark" aria-hidden="true">
            <span />
            <span />
            <span />
          </span>
          <span>Sada</span>
        </a>
        <div className="topbar-note">
          <span className="availability-dot" aria-hidden="true" />
          Urdu and English, naturally
        </div>
        {user ? (
          <div className="account">
            <span className="account-name">{user.display_name}</span>
            <button className="text-button" disabled={busy || recording} onClick={signOut} type="button">
              Sign out
            </button>
          </div>
        ) : (
          <span className="topbar-promise">A voice room for both</span>
        )}
      </header>

      <section className={user ? "workspace" : "entry-layout"}>
        <div className="story-panel">
          <div className="story-copy">
            <p className="section-kicker">A conversation that keeps up</p>
            <h1>
              Say it the way
              <br />
              it comes to you.
            </h1>
            <p className="story-description">
              Start in Urdu, finish in English—or move between them mid-thought.
              Sada is ready to listen.
            </p>
          </div>

          <div
            className={`wave-art${recording ? " wave-art-live" : ""}`}
            aria-hidden="true"
          >
            <div className="wave-caption">
              <span>{recording ? "Listening" : "One thought, two languages"}</span>
              <span className="wave-caption-script" lang="ur" dir="rtl">
                آپ کی آواز
              </span>
            </div>
            <div className="waveform">
              {WAVE_HEIGHTS.map((height, index) => (
                <span
                  className="wave-bar"
                  key={index}
                  style={{
                    height: `${height}px`,
                    animationDelay: `${index * -19}ms`,
                  }}
                />
              ))}
            </div>
            <div className="wave-base">
              <span>English</span>
              <span className="wave-base-line" />
              <span lang="ur" dir="rtl">
                اردو
              </span>
            </div>
          </div>

          <p className="story-footnote">
            Built for everyday questions, in the language that feels right.
          </p>
        </div>

        {user ? (
          <section className="conversation-panel" aria-label="Voice conversation">
            <div className="panel-heading">
              <div>
                <p className="section-kicker">Listening room</p>
                <h2>{conversation ? "Your conversation" : "Ready when you are"}</h2>
              </div>
              {conversation && (
                <button
                  className="quiet-button"
                  disabled={busy || recording || !!pendingJob}
                  onClick={endConversation}
                  type="button"
                >
                  End conversation
                </button>
              )}
            </div>

            {conversation ? (
              <>
                <div className="transcript" aria-live="polite">
                  {turns.length === 0 ? (
                    <div className="empty-transcript">
                      <span className="empty-mark" aria-hidden="true">
                        “
                      </span>
                      <p>
                        Your words will appear here after you speak. Take your
                        time; switching languages is welcome.
                      </p>
                    </div>
                  ) : (
                    turns.map((turn) => (
                      <article
                        className={`turn turn-${turn.speaker}`}
                        key={turn.id}
                      >
                        <div className="turn-meta">
                          <span>
                            {turn.speaker === "user" ? "You" : "Sada"}
                          </span>
                          <span>
                            {turn.language_code.toUpperCase()}
                            {turn.is_code_switched ? " / MIXED" : ""}
                          </span>
                        </div>
                        <p
                          dir={turn.language_code === "ur" ? "rtl" : "auto"}
                          lang={turn.language_code}
                        >
                          {turn.text}
                        </p>
                        {turn.speaker === "assistant" && turn.has_audio && (
                          <button
                            className="listen-button"
                            disabled={busy || recording || playingTurnId !== ""}
                            onClick={() => playReply(turn)}
                            type="button"
                          >
                            {playingTurnId === turn.id
                              ? "Loading or playing reply…"
                              : "Listen to spoken reply"}
                          </button>
                        )}
                      </article>
                    ))
                  )}
                  {busy && (
                    <div className="reply-pending" role="status">
                      <span className="pending-pulse" aria-hidden="true" />
                      {message || "Working on your reply…"}
                    </div>
                  )}
                </div>

                <div className="recording-console">
                  <div className="recording-options">
                    <label htmlFor="language-hint">Listening for</label>
                    <select
                      id="language-hint"
                      disabled={busy || recording}
                      onChange={(event) =>
                        setLanguageHint(event.target.value as LanguageHint)
                      }
                      value={languageHint}
                    >
                      <option value="auto">Either language</option>
                      <option value="ur">Mostly Urdu</option>
                      <option value="en">Mostly English</option>
                    </select>
                  </div>
                  <button
                    className={`record-button${recording ? " record-button-live" : ""}`}
                    disabled={busy || !!pendingJob}
                    onClick={toggleRecording}
                    type="button"
                  >
                    <span className="record-icon" aria-hidden="true">
                      {recording ? <span className="stop-square" /> : <span />}
                    </span>
                    <span>
                      {recording
                        ? `Finish recording · ${formattedTime}`
                        : "Tap to speak"}
                    </span>
                  </button>
                  <label className="field">
                    <span>Or upload a PCM WAV recording</span>
                    <input type="file" accept=".wav,audio/wav" disabled={busy || recording || !!pendingJob}
                      onChange={event => {
                        const file = event.target.files?.[0]; event.target.value = "";
                        if (file) void sendRecording(file);
                      }} />
                  </label>
                  {pendingJob && !busy && <button className="quiet-button" type="button" onClick={resumeJob}>
                    Check pending reply
                  </button>}
                  <p className="recording-hint">
                    {recording
                      ? `Your microphone is on. Tap to finish · ${MAX_RECORDING_SECONDS}-second limit.`
                      : `Your recording is stored by the service · up to ${MAX_RECORDING_SECONDS} seconds.`}
                  </p>
                </div>
              </>
            ) : (
              <div className="new-conversation">
                <p>
                  Choose a support domain to open your voice room.
                </p>
                <label className="field">
                  <span>Conversation domain</span>
                  <select value={domain} onChange={event => setDomain(event.target.value as typeof domain)}>
                    <option value="healthcare">Appointment support</option>
                    <option value="customer_support">Customer support</option>
                  </select>
                </label>
                <button
                  className="primary-button"
                  disabled={busy}
                  onClick={() => beginConversation(accessToken)}
                  type="button"
                >
                  Start a conversation
                </button>
              </div>
            )}
            {error && <p className="feedback feedback-error" role="alert">{error}</p>}
            {!error && message && !busy && (
              <p className="feedback" role="status">{message}</p>
            )}
            <p className="privacy-note">
              {speechMode === "test"
                ? "Test providers are active: preset transcripts and tone audio, not actual speech."
                : speechMode === "real"
                  ? "Real speech providers configured. Audio is processed by the service; do not submit sensitive information."
                  : "Speech provider status unavailable or unconfigured. Check the backend setup."}
            </p>
          </section>
        ) : (
          <section className="auth-panel" aria-labelledby="auth-heading">
            <div className="auth-heading">
              <p className="section-kicker">Your listening room</p>
              <h2 id="auth-heading">
                {authMode === "login" ? "Come on in." : "Make it yours."}
              </h2>
              <p>
                {authMode === "login"
                  ? "Sign in to begin a private conversation."
                  : "Create an account to start talking."}
              </p>
            </div>

            <form className="auth-form" onSubmit={submitAuth}>
              {authMode === "register" && (
                <label className="field">
                  <span>Your name</span>
                  <input
                    autoComplete="name"
                    maxLength={80}
                    onChange={(event) => setDisplayName(event.target.value)}
                    required
                    value={displayName}
                  />
                </label>
              )}
              <label className="field">
                <span>Email address</span>
                <input
                  autoComplete="email"
                  onChange={(event) => setEmail(event.target.value)}
                  required
                  type="email"
                  value={email}
                />
              </label>
              <label className="field">
                <span>Password</span>
                <input
                  autoComplete={
                    authMode === "login" ? "current-password" : "new-password"
                  }
                  minLength={authMode === "register" ? 12 : undefined}
                  onChange={(event) => setPassword(event.target.value)}
                  required
                  type="password"
                  value={password}
                />
                {authMode === "register" && (
                  <small>Use at least 12 characters.</small>
                )}
              </label>
              {error && <p className="feedback feedback-error" role="alert">{error}</p>}
              <button className="primary-button" disabled={busy || restoringSession} type="submit">
                {busy
                  ? "Opening your room…"
                  : authMode === "login"
                    ? "Sign in"
                    : "Create account"}
              </button>
            </form>

            <p className="auth-switch">
              {authMode === "login" ? "New to Sada?" : "Already have an account?"}{" "}
              <button
                className="text-button"
                onClick={() =>
                  showAuth(authMode === "login" ? "register" : "login")
                }
                type="button"
              >
                {authMode === "login" ? "Create an account" : "Sign in"}
              </button>
            </p>
            <p className="auth-safety">
              For general support conversations, not medical advice or emergency assistance.
            </p>
          </section>
        )}
      </section>
      <footer className="page-footer">
        <span>Sada / voice assistant</span>
        <span>Appointment and customer support</span>
      </footer>
    </main>
  );
}

export default App;
