import time

import requests

from catalog import AVATAR_LIBRARY
from config import get_settings


class LiveAvatarClient:
    BASE_URL = "https://api.liveavatar.com"

    def __init__(self):
        settings = get_settings()
        self.api_key = settings.heygen_api_key
        self.avatar_id = settings.heygen_default_avatar_id

    def _headers(self):
        return {"X-API-KEY": self.api_key, "Content-Type": "application/json"}

    def _raise(self, resp):
        """Raise with the API response body included in the message."""
        try:
            resp.raise_for_status()
        except requests.HTTPError as e:
            raise requests.HTTPError(
                f"{e} — body: {resp.text[:300]}", response=resp
            ) from None

    def list_avatars(self) -> list[dict]:
        """
        The curated library of avatars an author can pick from at the
        Scenario step. These are real HeyGen avatar ids, so no fallback
        substitution is needed the way a live API call would require.
        """
        return AVATAR_LIBRARY

    def create_context(self, name: str, prompt: str, opening_text: str) -> str:
        """
        Return the ID of the named context, creating it if it doesn't exist
        yet. Callers name contexts by simulation id + a hash of the persona
        content (see store.context_name), so an edited persona always gets a
        fresh context instead of silently reusing the old prompt.
        """
        # Check for an existing context with the same name first
        list_resp = requests.get(
            f"{self.BASE_URL}/v1/contexts",
            headers=self._headers(),
            timeout=15,
        )
        self._raise(list_resp)
        for ctx in list_resp.json()["data"].get("results", []):
            if ctx["name"] == name:
                return ctx["id"]

        # Not found — create it
        resp = requests.post(
            f"{self.BASE_URL}/v1/contexts",
            json={
                "name": name,
                "prompt": prompt,
                "opening_text": opening_text,
            },
            headers=self._headers(),
            timeout=15,
        )
        self._raise(resp)
        return resp.json()["data"]["id"]

    def create_session_token(self, context_id: str, avatar_id: str | None = None) -> dict:
        """
        POST /v1/sessions/token
        Returns {session_id, session_token}.
        session_token is passed directly to the JS SDK (LiveAvatarSession).
        session_id is stored in Python to fetch the transcript later.
        avatar_id defaults to the one configured in secrets if not given.
        """
        resp = requests.post(
            f"{self.BASE_URL}/v1/sessions/token",
            json={
                "mode": "FULL",
                "avatar_id": avatar_id or self.avatar_id,
                "avatar_persona": {
                    "context_id": context_id,
                    "language": "en",
                },
                "interactivity_type": "CONVERSATIONAL",
                "max_session_duration": 120,
                "is_sandbox": False,
            },
            headers=self._headers(),
            timeout=15,
        )
        self._raise(resp)
        data = resp.json()["data"]
        return {
            "session_id": data["session_id"],
            "session_token": data["session_token"],
        }

    def stop_session(self, session_id: str):
        try:
            requests.post(
                f"{self.BASE_URL}/v1/sessions/stop",
                json={"session_id": session_id, "reason": "USER_CLOSED"},
                headers=self._headers(),
                timeout=10,
            )
        except Exception as e:
            print(f"Error stopping session: {e}")

    @staticmethod
    def _format_transcript(items, persona_name="Avatar") -> str:
        lines = [
            f"{persona_name if item['role'] == 'avatar' else 'You'}: {item['transcript']}"
            for item in items
        ]
        return "\n".join(lines)

    def get_transcript(self, session_id: str, persona_name="Avatar") -> str | None:
        """
        Poll GET /v1/sessions/{id}/transcript until the session is inactive.

        Returns None if the fetch fails or the session never finalizes within
        the polling window, so the caller can tell "couldn't get a
        transcript" apart from a real (if short) one — instead of treating
        an error message as if it were conversation content.
        """
        for attempt in range(8):
            try:
                resp = requests.get(
                    f"{self.BASE_URL}/v1/sessions/{session_id}/transcript",
                    headers={"X-API-KEY": self.api_key},
                    timeout=10,
                )
                resp.raise_for_status()
                data = resp.json()["data"]

                if data.get("session_active") and attempt < 7:
                    time.sleep(2)
                    continue

                lines = self._format_transcript(
                    data.get("transcript_data", []), persona_name
                )
                return lines if lines else "No transcript available."
            except Exception as e:
                print(f"Error fetching transcript: {e}")
                return None

        print("Transcript not yet available after waiting.")
        return None

    def peek_transcript(self, session_id: str, persona_name="Avatar") -> str | None:
        """
        Single non-blocking GET of the current transcript, regardless of
        whether the session is still active. Used to poll for coaching tips
        while the conversation is in progress.

        Returns "" if the call succeeded but no utterances exist yet,
        or None if the request itself failed (caller should keep showing
        the last known result rather than treating this as "no transcript").
        """
        try:
            resp = requests.get(
                f"{self.BASE_URL}/v1/sessions/{session_id}/transcript",
                headers={"X-API-KEY": self.api_key},
                timeout=5,
            )
            resp.raise_for_status()
            data = resp.json()["data"]
            return self._format_transcript(data.get("transcript_data", []), persona_name)
        except Exception as e:
            print(f"Error peeking transcript: {e}")
            return None
