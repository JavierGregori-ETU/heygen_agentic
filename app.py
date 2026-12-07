import base64
import html
import json
import random
import time
import uuid

import streamlit as st
import streamlit.components.v1 as components

from analysis import BedrockAnalyzer
from heygen_client import LiveAvatarClient
from service import ServiceError, SimulationService

st.set_page_config(
    page_title="Skillwell Simulation",
    page_icon="🎓",
    layout="wide",
    initial_sidebar_state="collapsed",
)


# ─────────────────────────────────────────────────────────────────────────────
# Which simulation? Authoring happens through the MCP/REST API (server.py);
# this app only plays simulations, addressed by URL:
#   ?sim=<id>                   published share link
#   ?sim=<id>&preview=<token>   author preview of a draft (a test run)
# Everything RESULTS needs is in the URL too, because the HeyGen component
# ends a session by reloading the whole page (?heygen_done=1&sid=<session>),
# which starts a fresh Streamlit session with empty session_state.
# ─────────────────────────────────────────────────────────────────────────────

service = SimulationService()

_ATTEMPT_KEYS = [
    "session_token", "session_id", "queue", "start_time", "transcript", "analysis_results",
    "coaching_tip", "coaching_rating", "_last_coaching_transcript", "attempt_id", "result_saved",
]

sim_id = st.query_params.get("sim")
preview_token = st.query_params.get("preview")

if st.session_state.get("sim_key") != (sim_id, preview_token) or st.session_state.get("page") == "INTRO":
    # (Re)load on a new link, and on every INTRO render so author edits show up
    # until the learner starts. Mid-attempt we keep the snapshot we started with.
    try:
        sim, is_test = service.open_for_learner(sim_id, preview_token)
    except ServiceError as e:
        st.image("assets/skillwell-green.webp", width=300)
        st.markdown("---")
        st.error(e.message)
        st.stop()
    if st.session_state.get("sim_key") != (sim_id, preview_token):
        for key in _ATTEMPT_KEYS:
            st.session_state.pop(key, None)
        st.session_state.page = "INTRO"
    st.session_state.sim_key = (sim_id, preview_token)
    st.session_state.simulation = sim
    st.session_state.is_test_run = is_test

# ── Session end signalled by the JS component ────────────────────────────────
if "heygen_done" in st.query_params:
    sid = st.query_params.get("sid")
    if sid:
        st.session_state.session_id = sid
        st.session_state.attempt_id = sid
    st.session_state.page = "RESULTS"
    for key in ("heygen_done", "sid"):
        if key in st.query_params:
            del st.query_params[key]

# ── Rejected/expired token signalled by the JS component ─────────────────────
# Discard the cached token so show_simulation() mints a fresh one instead of
# reloading the component with the same bad token.
if "heygen_retry" in st.query_params:
    for key in ("session_token", "session_id"):
        st.session_state.pop(key, None)
    st.session_state.page = "SIMULATION"
    del st.query_params["heygen_retry"]


def build_mock_transcript(persona_name: str) -> str:
    return (
        f"{persona_name}: I specifically booked a scenic-view room and I'm staring at a brick wall!\n"
        "You: I'm so sorry about that. Let me look into this right away.\n"
        f"{persona_name}: This is completely unacceptable. I want a refund or a new room NOW.\n"
        "You: Absolutely, I understand your frustration. I'm going to move you to a room "
        "on the 8th floor with a full harbour view at no extra charge.\n"
        f"{persona_name}: Well... that's more like it. Thank you."
    )


def _parse_transcript(transcript: str) -> list[dict]:
    """
    Splits a "{speaker}: {text}" transcript into turns, keeping each line's
    1-based line number so coaching moments (keyed by the same numbering
    the transcript was sent to Bedrock with) can be matched back up.
    """
    turns = []
    for line_no, raw_line in enumerate(transcript.splitlines(), start=1):
        line = raw_line.strip()
        if not line or ":" not in line:
            continue
        speaker, text = line.split(":", 1)
        turns.append({"line": line_no, "speaker": speaker.strip(), "text": text.strip()})
    return turns


def _dedent_html(s: str) -> str:
    """
    Strips leading whitespace from every line of generated HTML.

    Markdown treats any line indented 4+ spaces as a preformatted code
    block, so the natural Python-indentation-level leading whitespace in
    these f-strings makes st.markdown(..., unsafe_allow_html=True) render
    literal HTML text instead of parsing it — this avoids that.
    """
    return "\n".join(line.strip() for line in s.strip().splitlines())


_COACHING_STYLES = {
    "good": {"dot": "🟢", "color": "#1e7e34", "bg": "#e6f4ea"},
    "neutral": {"dot": "⚪", "color": "#555", "bg": "#f0f0f0"},
    "poor": {"dot": "🔴", "color": "#b3261e", "bg": "#fdecea"},
}


def _render_coaching_tip(tip: str, rating: str) -> str:
    style = _COACHING_STYLES.get(rating, _COACHING_STYLES["neutral"])
    return _dedent_html(f"""
    <div style="border-left:4px solid {style['color']};background:{style['bg']};
                border-radius:6px;padding:10px 12px;">
      <span style="font-size:13px;">{style['dot']}</span>
      <span style="font-size:14px;color:#222;">{html.escape(tip)}</span>
    </div>
    """)


_RATING_STYLES = {
    "good": {"icon": "✅", "label": "Good", "color": "#1e7e34", "bg": "#e6f4ea"},
    "average": {"icon": "⚠️", "label": "Average", "color": "#8a6d00", "bg": "#fff8e1"},
    "poor": {"icon": "❌", "label": "Needs work", "color": "#b3261e", "bg": "#fdecea"},
}


def _render_chat_bubbles(turns: list[dict], moments: list[dict] | None = None, learner_label: str = "You") -> str:
    """
    Renders the transcript as chat bubbles, with each coaching moment
    inlined directly under the learner bubble it comments on (same side of
    the chat, same color language as the moment's rating) — keeping the
    remark next to the message it's about instead of in a separate list
    that loses that context.
    """
    moments_by_line = {}
    for moment in moments or []:
        moments_by_line.setdefault(moment.get("line"), []).append(moment)

    rows = []
    for turn in turns:
        is_learner = turn["speaker"].lower() == learner_label.lower()
        align = "flex-end" if is_learner else "flex-start"
        text_align = "right" if is_learner else "left"
        bubble_bg = "#005e8d" if is_learner else "#f0f0f0"
        bubble_color = "#fff" if is_learner else "#111"
        rows.append(
            f"""
            <div style="display:flex;justify-content:{align};margin:6px 0;">
              <div style="max-width:75%;">
                <div style="font-size:11px;color:#888;margin-bottom:2px;text-align:{text_align};">
                  {html.escape(turn['speaker'])}
                </div>
                <div style="background:{bubble_bg};color:{bubble_color};padding:8px 12px;
                            border-radius:14px;font-size:14px;line-height:1.4;">
                  {html.escape(turn['text'])}
                </div>
              </div>
            </div>
            """
        )
        for moment in moments_by_line.get(turn["line"], []):
            style = _RATING_STYLES.get(str(moment.get("rating", "")).lower(), _RATING_STYLES["average"])
            rows.append(
                f"""
                <div style="margin:0 0 10px;border-left:4px solid {style['color']};
                            background:{style['bg']};border-radius:6px;padding:6px 10px;">
                  <div style="font-size:11px;font-weight:600;color:{style['color']};">
                    {style['icon']} {style['label']} · {html.escape(str(moment.get('skill', '')))}
                  </div>
                  <div style="font-size:12px;margin-top:2px;color:#333;">
                    {html.escape(str(moment.get('remark', '')))}
                  </div>
                </div>
                """
            )
    return _dedent_html(f"""
    <div style="max-height:600px;overflow-y:auto;padding:14px;background:#fafafa;
                border:1px solid #eee;border-radius:10px;">
      {''.join(rows)}
    </div>
    """)


# ─────────────────────────────────────────────────────────────────────────────
# CSS & layout
# ─────────────────────────────────────────────────────────────────────────────

def load_css():
    st.markdown(
        """
        <style>
            .stApp { background-color: #FFFFFF; }
            .stButton > button {
                background-color: #005e8d; color: #FFFFFF;
                border: none; border-radius: 5px;
                padding: 0.5rem 1rem; font-weight: bold;
            }
            .stButton > button:hover { background-color: #004a70; color: #FFFFFF; }
            .footer {
                position: fixed; left: 0; bottom: 0; width: 100%;
                background-color: #005e8d; color: #FFFFFF;
                text-align: center; padding: 10px; font-size: 0.8rem;
            }
        </style>
        """,
        unsafe_allow_html=True,
    )


def show_footer():
    st.markdown(
        '<div class="footer"><p>&copy; 2026 Skillwell. All rights reserved.</p></div>',
        unsafe_allow_html=True,
    )


# ─────────────────────────────────────────────────────────────────────────────
# HeyGen LiveAvatar HTML component
# ─────────────────────────────────────────────────────────────────────────────

def build_heygen_html(
    session_token: str,
    session_id: str,
    avatar_name: str = "Avatar",
    background_image_path: str | None = None,
) -> str:
    """
    Self-contained HTML page that:
      • Loads @heygen/liveavatar-web-sdk from esm.sh
      • Starts a WebRTC session using session_token (LiveAvatarSession)
      • Runs a 2-minute countdown timer
      • Collects a live transcript via SDK events
      • On end: navigates window.top to the current URL + heygen_done=1&sid=<session_id>
        (keeping ?sim/&preview) so Python transitions to RESULTS and fetches the
        transcript via API even though the reload empties session_state
      • On a session.start() failure (e.g. a rejected/expired token): shows
        a "Retry with a new session" button that navigates to
        ?heygen_retry=1, so Python discards the cached session_token/
        session_id and mints fresh ones on the next render
        instead of reloading this component with the same bad token

    background_image_path: the LiveAvatarSession SDK has no background API
    at all (confirmed against its published .d.ts — attach() just hands you
    the raw remote video track). Some avatars in AVATAR_LIBRARY render on an
    actual green-screen backdrop (confirmed empirically), others have a
    real scene baked into their video and can't be swapped. When a
    background is provided, this draws the raw video to an offscreen
    canvas every frame, keys out near-green pixels, and composites the
    result over the chosen background image on a visible canvas in place
    of the <video> element — this only has a visible effect for avatars
    that are actually on a green screen.
    """
    token_js = json.dumps(session_token)
    session_id_js = json.dumps(session_id)
    avatar_name_js = json.dumps(avatar_name)

    background_data_uri_js = "null"
    if background_image_path:
        try:
            with open(background_image_path, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("ascii")
            ext = background_image_path.rsplit(".", 1)[-1].lower()
            mime = "image/png" if ext == "png" else f"image/{ext}"
            background_data_uri_js = json.dumps(f"data:{mime};base64,{b64}")
        except Exception as e:
            print(f"Error loading background image: {e}")

    return (
        """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  /* Palette matches .streamlit/config.toml + load_css() in app.py:
     primary #005e8d / hover #004a70 / page bg #FFFFFF /
     secondary bg #F0F2F6 / text #262730 */
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: sans-serif; background: #FFFFFF; color: #262730;
    height: 100vh; display: flex; flex-direction: column; overflow: hidden;
  }
  /* Video letterbox stays dark — standard video-player convention,
     kept independent of the page theme so the feed doesn't look washed out. */
  #avatar-wrap { position: relative; flex: 1; background: #111; min-height: 0; overflow: hidden; }
  #avatarVideo {
    position: absolute; top: 0; left: 0;
    width: 100%; height: 100%;
    object-fit: contain;
    background: #111;
  }
  #compositeCanvas {
    position: absolute; top: 0; left: 0;
    width: 100%; height: 100%;
    object-fit: contain;
    background: #111;
    display: none;
  }
  #status {
    position: absolute; top: 10px; left: 10px;
    background: rgba(0,94,141,.85); color: #fff;
    padding: 4px 12px;
    border-radius: 20px; font-size: 12px;
  }
  #timer-bar {
    background: #005e8d; color: #fff; padding: 8px 16px;
    display: flex; justify-content: space-between; align-items: center;
    flex-shrink: 0;
  }
  #timer { font-size: 20px; font-weight: bold; font-family: monospace; color: #fff; }
  .urgent { color: #ff6b6b !important; }
  /* End Session stays semantic red (a stop/destructive action) rather than
     matching the brand blue — same convention as Streamlit's own st.error. */
  #endBtn {
    background: #c0392b; color: #fff; border: none;
    padding: 8px 20px; border-radius: 5px; cursor: pointer; font-weight: bold;
  }
  #endBtn:disabled { opacity: .5; cursor: not-allowed; }
  #retryBtn {
    background: #005e8d; color: #fff; border: none;
    padding: 8px 20px; border-radius: 5px; cursor: pointer; font-weight: bold;
    margin-right: 8px; display: none;
  }
  #retryBtn:hover { background: #004a70; }
  #transcript-wrap {
    height: 150px; overflow-y: auto;
    background: #F0F2F6; padding: 8px 12px; flex-shrink: 0;
  }
  .msg { margin: 3px 0; font-size: 12px; line-height: 1.5; }
  .msg.user   { color: #005e8d; font-weight: 600; }
  .msg.avatar { color: #1a7f37; font-weight: 600; }
  #error-bar {
    background: #fdecea; color: #c0392b;
    padding: 6px 12px; font-size: 12px; display: none; flex-shrink: 0;
  }
</style>
</head>
<body>
<div id="avatar-wrap">
  <video id="avatarVideo" autoplay playsinline></video>
  <canvas id="compositeCanvas"></canvas>
  <div id="status">⟳ Initializing…</div>
</div>
<div id="timer-bar">
  <span>Time remaining: <span id="timer">2:00</span></span>
  <span>
    <button id="retryBtn">Retry with a new session</button>
    <button id="endBtn" disabled>End Session</button>
  </span>
</div>
<div id="transcript-wrap"><div id="transcript"></div></div>
<div id="error-bar"></div>

<script type="module">
  import { LiveAvatarSession } from 'https://esm.sh/@heygen/liveavatar-web-sdk';

  const SESSION_TOKEN = """
        + token_js
        + """;
  const SESSION_ID = """
        + session_id_js
        + """;
  const AVATAR_NAME = """
        + avatar_name_js
        + """;
  const BACKGROUND_DATA_URI = """
        + background_data_uri_js
        + """;

  const videoEl        = document.getElementById('avatarVideo');
  const canvasEl       = document.getElementById('compositeCanvas');
  const statusEl       = document.getElementById('status');
  const timerEl        = document.getElementById('timer');
  const endBtn         = document.getElementById('endBtn');
  const retryBtn       = document.getElementById('retryBtn');
  const transcriptEl   = document.getElementById('transcript');
  const transcriptWrap = document.getElementById('transcript-wrap');
  const errorBar       = document.getElementById('error-bar');

  let timerInterval = null;
  let timeLeft = 120;
  let session = null;

  // ── Client-side green-screen compositing ──────────────────────────────
  // The SDK exposes no background API at all — attach() just hands you the
  // raw remote video track. Some avatars are actually on a green-screen
  // backdrop; others have a real scene baked into their video. This only
  // has a visible effect for the former — for the latter nothing gets
  // keyed out, so the video just displays normally underneath.
  function startBackgroundCompositing() {
    if (!BACKGROUND_DATA_URI) return;

    const bgImage = new Image();
    bgImage.src = BACKGROUND_DATA_URI;

    const ctx = canvasEl.getContext('2d');
    const offscreen = document.createElement('canvas');
    const offCtx = offscreen.getContext('2d', { willReadFrequently: true });

    function drawCover(targetCtx, img, w, h) {
      const imgRatio = img.width / img.height;
      const boxRatio = w / h;
      let sw, sh, sx, sy;
      if (imgRatio > boxRatio) {
        sh = img.height; sw = sh * boxRatio; sx = (img.width - sw) / 2; sy = 0;
      } else {
        sw = img.width; sh = sw / boxRatio; sx = 0; sy = (img.height - sh) / 2;
      }
      targetCtx.drawImage(img, sx, sy, sw, sh, 0, 0, w, h);
    }

    videoEl.style.visibility = 'hidden';
    canvasEl.style.display = 'block';

    function renderFrame() {
      const w = videoEl.videoWidth, h = videoEl.videoHeight;
      if (w && h) {
        if (canvasEl.width !== w || canvasEl.height !== h) {
          canvasEl.width = w; canvasEl.height = h;
          offscreen.width = w; offscreen.height = h;
        }
        if (bgImage.complete) {
          drawCover(ctx, bgImage, w, h);
        } else {
          ctx.clearRect(0, 0, w, h);
        }
        offCtx.drawImage(videoEl, 0, 0, w, h);
        const frame = offCtx.getImageData(0, 0, w, h);
        const d = frame.data;
        for (let i = 0; i < d.length; i += 4) {
          const r = d[i], g = d[i + 1], b = d[i + 2];
          if (g > 80 && g > r * 1.3 && g > b * 1.3) {
            d[i + 3] = 0;
          }
        }
        offCtx.putImageData(frame, 0, 0);
        ctx.drawImage(offscreen, 0, 0);
      }
      requestAnimationFrame(renderFrame);
    }
    requestAnimationFrame(renderFrame);
  }

  function addMsg(role, text) {
    if (!text.trim()) return;
    const d = document.createElement('div');
    d.className = 'msg ' + (role === 'You' ? 'user' : 'avatar');
    d.textContent = role + ': ' + text;
    transcriptEl.appendChild(d);
    transcriptWrap.scrollTop = transcriptWrap.scrollHeight;
  }

  function startTimer() {
    timerInterval = setInterval(() => {
      timeLeft--;
      const m = Math.floor(timeLeft / 60);
      const s = timeLeft % 60;
      timerEl.textContent = m + ':' + String(s).padStart(2, '0');
      if (timeLeft <= 30) timerEl.classList.add('urgent');
      if (timeLeft <= 0) { clearInterval(timerInterval); endSession(); }
    }, 1000);
  }

  async function endSession() {
    if (timerInterval) { clearInterval(timerInterval); timerInterval = null; }
    endBtn.disabled = true;
    statusEl.textContent = '✓ Session ended — loading results…';
    try { if (session) await session.stop(); } catch (_) {}
    const url = new URL(window.top.location.href);
    url.searchParams.set('heygen_done', '1');
    url.searchParams.set('sid', SESSION_ID);
    window.top.location.href = url.toString();
  }

  endBtn.addEventListener('click', endSession);

  retryBtn.addEventListener('click', () => {
    // A rejected/expired token is cached in st.session_state — signal
    // Python to discard it so the next render mints a genuinely fresh one,
    // rather than reloading the component with the same bad token.
    const url = new URL(window.top.location.href);
    url.searchParams.set('heygen_retry', '1');
    window.top.location.href = url.toString();
  });

  async function init() {
    try {
      session = new LiveAvatarSession(SESSION_TOKEN);

      session.on('session.stream_ready', async () => {
        session.attach(videoEl);
        startBackgroundCompositing();
        statusEl.textContent = '● Live';
        endBtn.disabled = false;
        startTimer();
        try {
          await session.voiceChat.start({
            defaultMuted: false,
            mode: 'CONVERSATIONAL',
          });
        } catch (e) {
          // Voice chat optional — avatar still displays
          console.warn('voiceChat.start error:', e);
        }
      });

      session.on('user.transcription', (payload) => {
        addMsg('You', payload?.text || payload?.transcript || '');
      });

      session.on('avatar.transcription', (payload) => {
        addMsg(AVATAR_NAME, payload?.text || payload?.transcript || '');
      });

      session.on('session.disconnected', () => {
        statusEl.textContent = '✗ Disconnected';
      });

      session.on('session.state_changed', (state) => {
        if (state === 'ERROR') {
          statusEl.textContent = '✗ Session error';
          endBtn.disabled = false;
        }
      });

      await session.start();

    } catch (err) {
      statusEl.textContent = '✗ Connection error';
      errorBar.style.display = 'block';
      errorBar.textContent = 'Error: ' + err.message;
      endBtn.disabled = false;
      endBtn.textContent = 'Exit';
      retryBtn.style.display = 'inline-block';
    }
  }

  init();
</script>
</body>
</html>"""
    )



# ─────────────────────────────────────────────────────────────────────────────
# Learner flow: Intro → Simulation → Results
# ─────────────────────────────────────────────────────────────────────────────

def show_intro():
    sim = st.session_state.simulation
    if st.session_state.get("is_test_run"):
        st.warning("🧪 Preview — a test run of a simulation. It's tagged as a test and kept out of learner results.")

    st.markdown(f"# {sim['simulation_name']}")
    img_col, overview_col = st.columns([1, 2])
    with img_col:
        image_path = sim.get("avatar_image_path")
        if image_path:
            st.image(image_path, width="stretch")
    with overview_col:
        st.write(
            sim.get("learner_overview")
            or f"You are a **{sim['learner_role']}**. **{sim['avatar_name']}** wants to talk to you about: {sim['topic']}."
        )
        st.write("Click **Start Simulation** when ready.")

    col1, col2, col3 = st.columns([1, 1, 1])
    with col2:
        if st.button("Start Simulation", width="stretch"):
            st.session_state.attempt_id = uuid.uuid4().hex[:16]
            # HeyGen sessions are a limited resource — simulate that some
            # learners land in a short queue before their session starts.
            # Whether a queue shows up at all is random; when it does, the
            # queue depth is 2-10 learners, but the wait is always capped
            # at 60s regardless of depth so nobody waits a long time.
            if random.random() < 0.5:
                queue_size = random.randint(2, 10)
                st.session_state.queue = {
                    "initial_size": queue_size,
                    "total_wait": min(60, queue_size * 6),
                    "start_time": time.time(),
                }
                st.session_state.page = "QUEUE"
            else:
                st.session_state.page = "SIMULATION"
                st.session_state.start_time = time.time()
            st.rerun()


def show_queue():
    sim = st.session_state.simulation
    st.markdown(f"# {sim['simulation_name']}")
    st.info("HeyGen avatar sessions are limited — you're in a short queue before your simulation starts.")
    _queue_fragment()


@st.fragment(run_every=1)
def _queue_fragment():
    q = st.session_state.queue
    elapsed = time.time() - q["start_time"]
    remaining = max(0, q["total_wait"] - elapsed)
    position = round(q["initial_size"] * remaining / q["total_wait"]) if q["total_wait"] else 0

    st.markdown("### You're in the queue")
    st.metric("Learners ahead of you", max(0, position))
    st.progress(1 - (remaining / q["total_wait"]) if q["total_wait"] else 1.0)
    minutes, seconds = divmod(int(remaining), 60)
    st.caption(f"Estimated wait: {minutes}:{seconds:02d}")

    if remaining <= 0:
        st.session_state.pop("queue", None)
        st.session_state.page = "SIMULATION"
        st.session_state.start_time = time.time()
        st.rerun()


@st.fragment(run_every=1)
def _mock_timer():
    if "start_time" not in st.session_state:
        return
    remaining = max(0, 120 - (time.time() - st.session_state.start_time))
    minutes = int(remaining) // 60
    seconds = int(remaining) % 60
    st.markdown("### Time Remaining")
    st.metric("", f"{minutes}:{seconds:02d}")
    if remaining <= 0:
        avatar_name = st.session_state.simulation.get("avatar_name", "Avatar")
        st.session_state.transcript = build_mock_transcript(avatar_name)
        st.session_state.page = "RESULTS"
        st.rerun()


@st.fragment(run_every=8)
def _coaching_fragment():
    sim = st.session_state.simulation
    avatar_name = sim.get("avatar_name", "Avatar")

    with st.container(border=True):
        st.markdown("#### 🧭 Coaching")
        st.toggle("Live tips", value=True, key="coaching_enabled")
        if not st.session_state.coaching_enabled:
            return

        session_id = st.session_state.get("session_id")
        if session_id:
            transcript = LiveAvatarClient().peek_transcript(session_id, avatar_name)
        else:
            # Mock/demo mode: the mock transcript is static, so simulate a live
            # conversation by revealing one more line every ~20s (line 1 is
            # pre-revealed at t=0, mirroring the avatar's opening line in live mode).
            lines = build_mock_transcript(avatar_name).split("\n")
            elapsed = time.time() - st.session_state.get("start_time", time.time())
            n = min(len(lines), 1 + int(elapsed // 20))
            transcript = "\n".join(lines[:n])

        if transcript is None:
            # peek failed — keep showing the last known tip, don't error out
            if st.session_state.get("coaching_tip"):
                st.markdown(
                    _render_coaching_tip(
                        st.session_state.coaching_tip, st.session_state.get("coaching_rating", "neutral")
                    ),
                    unsafe_allow_html=True,
                )
            return

        if transcript != st.session_state.get("_last_coaching_transcript"):
            st.session_state._last_coaching_transcript = transcript
            result = BedrockAnalyzer().get_coaching_tip(transcript, avatar_name, sim.get("skills"))
            if result.get("tip"):
                st.session_state.coaching_tip = result["tip"]
                st.session_state.coaching_rating = result.get("rating", "neutral")

        if st.session_state.get("coaching_tip"):
            st.markdown(
                _render_coaching_tip(
                    st.session_state.coaching_tip, st.session_state.get("coaching_rating", "neutral")
                ),
                unsafe_allow_html=True,
            )


def show_simulation():
    st.markdown("## Live Simulation")
    sim = st.session_state.simulation

    # ── Bootstrap session once ───────────────────────────────────────────────
    if "session_token" not in st.session_state:
        with st.spinner("Connecting to HeyGen LiveAvatar…"):
            client = LiveAvatarClient()

            if not client.api_key:
                st.session_state.session_token = None
            else:
                if st.session_state.get("is_test_run"):
                    try:
                        service.consume_preview_session(sim)
                    except ServiceError as e:
                        st.error(e.message)
                        st.stop()
                try:
                    # Step 1: context (system prompt) for the sim's *current* persona.
                    context_id = service.ensure_heygen_context(sim, client)

                    # Step 2: create session token for the chosen avatar.
                    result = client.create_session_token(context_id, avatar_id=sim.get("avatar_id"))
                    st.session_state.session_token = result["session_token"]
                    st.session_state.session_id = result["session_id"]

                except Exception as e:
                    st.error(f"Could not start HeyGen session: {e}")
                    st.session_state.session_token = None

    token = st.session_state.session_token
    is_mock = token is None

    if is_mock:
        # ── Demo / mock mode ─────────────────────────────────────────────────
        st.info(
            "**Demo mode** — HeyGen API key not configured or session failed. "
            "Add `[heygen]` credentials to `.streamlit/secrets.toml` to enable the live avatar."
        )
        col1, col2 = st.columns([3, 1])
        with col1:
            st.markdown(
                f"""
                <div style="background:#1a1a2e;border-radius:10px;padding:40px;
                            text-align:center;height:420px;display:flex;
                            flex-direction:column;align-items:center;justify-content:center;">
                    <p style="font-size:56px;">🎭</p>
                    <p style="color:#fff;font-size:20px;margin:10px 0;">{sim['avatar_name']} — Demo Mode</p>
                    <p style="color:#888;font-size:13px;">Live avatar requires HeyGen API credentials</p>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with col2:
            _mock_timer()
            _coaching_fragment()

        if st.button("End Demo Simulation"):
            st.session_state.transcript = build_mock_transcript(sim["avatar_name"])
            st.session_state.page = "RESULTS"
            st.rerun()

    else:
        # ── Live HeyGen WebRTC session ────────────────────────────────────────
        col1, col2 = st.columns([3, 1])
        with col1:
            components.html(
                build_heygen_html(
                    token, st.session_state.session_id, sim["avatar_name"], sim.get("background_image_path")
                ),
                height=720,
                scrolling=False,
            )
        with col2:
            _coaching_fragment()

        st.markdown("---")
        st.caption(
            "Click **End Session** inside the avatar window when finished. "
            "The transcript is fetched automatically from HeyGen after the session ends."
        )
        if st.button("Skip to results (no transcript)", type="secondary"):
            client = LiveAvatarClient()
            if sid := st.session_state.get("session_id"):
                client.stop_session(sid)
            st.session_state.page = "RESULTS"
            st.rerun()


def show_results():
    sim = st.session_state.simulation
    st.markdown("## Simulation Results")
    if st.session_state.get("is_test_run"):
        st.warning("🧪 Preview — saved as a test run, kept out of learner results.")

    # ── Fetch transcript from API if we have a session_id ────────────────────
    if "transcript" not in st.session_state:
        session_id = st.session_state.get("session_id")
        transcript = None
        if session_id:
            with st.spinner("Collecting transcript from HeyGen…"):
                client = LiveAvatarClient()
                transcript = client.get_transcript(session_id, sim["avatar_name"])
            if transcript is None:
                st.error(
                    "Couldn't fetch the transcript from HeyGen — the session may not have "
                    "finalized in time. Paste it below if you have one."
                )

        if transcript is None:
            if not session_id:
                st.warning("No transcript captured. Paste it below if you have one.")
            transcript = st.text_area(
                "Paste conversation transcript (optional):",
                height=150,
                placeholder=f"{sim['avatar_name']}: …\nYou: …",
            )
            if not st.button("Analyse Performance"):
                st.stop()

        st.session_state.transcript = transcript

    # ── Run Bedrock analysis (once per session) ───────────────────────────────
    if "analysis_results" not in st.session_state:
        with st.spinner("Analysing your performance…"):
            analyzer = BedrockAnalyzer()
            st.session_state.analysis_results = analyzer.analyze_performance(
                st.session_state.transcript,
                skills=sim.get("skills"),
                persona_name=sim.get("avatar_name", "the character"),
                situation=sim.get("topic", ""),
            )

    results = st.session_state.analysis_results

    # ── Record the attempt once (results feed the get_results tool) ───────────
    if not st.session_state.get("result_saved"):
        if str(results.get("feedback", "")).startswith("Error calling Bedrock"):
            st.caption("Scoring failed, so this attempt wasn't saved.")
        else:
            attempt_id = (
                st.session_state.get("session_id")
                or st.session_state.get("attempt_id")
                or st.session_state.setdefault("attempt_id", uuid.uuid4().hex[:16])
            )
            service.record_attempt(
                sim,
                attempt_id=attempt_id,
                is_test=bool(st.session_state.get("is_test_run")),
                transcript=st.session_state.get("transcript", ""),
                analysis=results,
                heygen_session_id=st.session_state.get("session_id"),
            )
        st.session_state.result_saved = True

    st.markdown(f"### Overall Score: {results.get('score', 0)}/100")
    st.progress(results.get("score", 0) / 100)

    if sim.get("pass_fail"):
        threshold = sim.get("pass_threshold", 70)
        passed = results.get("score", 0) >= threshold
        st.markdown(f"### {'✅ Passed' if passed else '❌ Failed'} (threshold: {threshold}%)")

    st.markdown("### Skill Breakdown")
    skills = results.get("skills", {})
    if skills:
        cols = st.columns(len(skills))
        for idx, (skill, score) in enumerate(skills.items()):
            with cols[idx]:
                st.metric(label=skill, value=f"{score}%")

    st.markdown("### Coach Feedback")
    st.info(results.get("feedback", "No feedback available."))

    st.markdown("### Conversation Replay")
    turns = _parse_transcript(st.session_state.get("transcript", ""))
    st.markdown(_render_chat_bubbles(turns, results.get("moments", [])), unsafe_allow_html=True)

    st.markdown("---")
    if st.button("Try this simulation again"):
        for key in _ATTEMPT_KEYS:
            st.session_state.pop(key, None)
        st.session_state.page = "INTRO"
        st.rerun()


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

def main():
    load_css()
    st.image("assets/skillwell-green.webp", width=300)
    st.markdown("---")

    page = st.session_state.page
    if page == "INTRO":
        show_intro()
    elif page == "QUEUE":
        show_queue()
    elif page == "SIMULATION":
        show_simulation()
    elif page == "RESULTS":
        show_results()

    show_footer()


if __name__ == "__main__":
    main()
