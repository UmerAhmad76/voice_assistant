import { FormEvent, useEffect, useRef, useState } from "react";
import { ApiError, apiAudio, apiRequest } from "./api/client";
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
    apiRequest<AuthResponse>("/api/v1/auth/refresh", { method: "POST" })
      .then(async (result) => {
        if (!active) return;
        setAccessToken(result.access_token);
        setUser(result.user);
        const page = await apiRequest<ConversationPage>(
          "/api/v1/conversations?status=active&limit=1",
          { accessToken: result.access_token },
        );
        if (active && page.items.length > 0) setConversation(page.items[0]);
      })
      .catch((refreshError: unknown) => {
        if (refreshError instanceof ApiError && refreshError.status === 401) {
          return;
        }
        if (active) setError(explainError(refreshError));
      });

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
    apiRequest<TurnPage>(
      `/api/v1/conversations/${conversation.id}/turns?limit=100`,
      { accessToken },
    )
      .then((page) => {
        if (active) setTurns(page.items);
      })
      .catch((requestError: unknown) => {
        if (active) setError(explainError(requestError));
      });
    return () => {
      active = false;
    };
  }, [accessToken, conversation]);

  async function beginConversation(token: string): Promise<void> {
    setError("");
    setMessage("");
    try {
      const created = await apiRequest<Conversation>(
        "/api/v1/conversations",
        {
          method: "POST",
          accessToken: token,
          idempotencyKey: createIdempotencyKey(),
          body: JSON.stringify({ domain: "customer_support" }),
        },
      );
      setTurns([]);
      setConversation(created);
    } catch (requestError) {
      setError(explainError(requestError));
    }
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
      setAccessToken(result.access_token);
      setUser(result.user);
      await beginConversation(result.access_token);
    } catch (requestError) {
      setError(explainError(requestError));
    } finally {
      setBusy(false);
    }
  }

  async function refreshTurns(token: string, conversationId: string) {
    const page = await apiRequest<TurnPage>(
      `/api/v1/conversations/${conversationId}/turns?limit=100`,
      { accessToken: token },
    );
    setTurns(page.items);
  }

  async function sendRecording(audio: Blob): Promise<void> {
    if (!accessToken || !conversation) return;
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

      let currentJob = job;
      setMessage("Listening for your reply…");
      for (let attempt = 0; attempt < 60; attempt += 1) {
        if (currentJob.status === "succeeded" || currentJob.status === "failed") {
          break;
        }
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
        currentJob = await apiRequest<Job>(`/api/v1/jobs/${job.id}`, {
          accessToken,
        });
      }

      if (currentJob.status === "failed") {
        throw new Error(
          currentJob.error_code
            ? `The voice turn failed (${currentJob.error_code}). Please try again.`
            : "The voice turn failed. Please try again.",
        );
      }
      if (currentJob.status !== "succeeded") {
        throw new Error("The reply is taking longer than expected. Try again shortly.");
      }

      await refreshTurns(accessToken, conversation.id);
      setMessage("Your reply is ready.");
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

    setError("");
    setMessage("");
    try {
      recorderRef.current = await startWavRecording();
      setRecordingSeconds(0);
      setRecording(true);
    } catch (recordingError) {
      setError(explainError(recordingError));
    }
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
            <button className="text-button" onClick={signOut} type="button">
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
                  disabled={busy || recording}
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
                        {turn.speaker === "assistant" && (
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
                    disabled={busy}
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
                  <p className="recording-hint">
                    {recording
                      ? `Your microphone is on. Tap to finish · ${MAX_RECORDING_SECONDS}-second limit.`
                      : `Your voice is sent as a private audio turn · up to ${MAX_RECORDING_SECONDS} seconds.`}
                  </p>
                </div>
              </>
            ) : (
              <div className="new-conversation">
                <p>
                  Your last conversation has ended. Open a fresh room whenever
                  you’re ready.
                </p>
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
              Sada uses local demo speech models. Voice recordings are processed
              by the connected service.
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
              <button className="primary-button" disabled={busy} type="submit">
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
              This demo is for general support conversations, not medical advice.
            </p>
          </section>
        )}
      </section>
      <footer className="page-footer">
        <span>Sada / voice assistant</span>
        <span>For customer support conversations</span>
      </footer>
    </main>
  );
}

export default App;
