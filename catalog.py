"""
The curated avatar and background libraries, plus small JPEG thumbnails of
them for MCP tool results and the gallery page.

Moved out of heygen_client.py / app.py so the server process can use them
without Streamlit. Avatar ids are real HeyGen LiveAvatar ids; "industry" of
"any" means the avatar suits every industry.
"""

from io import BytesIO
from pathlib import Path

from config import ROOT

_AVATAR_SEEDS = [
    ("513fd1b7-7ef9-466d-9af2-344e51eeb833", "Ann", "any"),
    ("567e8371-f69f-49ec-9f2d-054083431165", "Ann", "healthcare"),
    ("7b888024-f8c9-4205-95e1-78ce01497bda", "Shawn", "any"),
    ("6e32f90a-f566-45be-9ec7-a5f6999ee606", "Judy", "legal"),
    ("dc2935cf-5863-4f08-943b-c7478aea59fb", "Silas", "tech"),
    ("64b526e4-741c-43b6-a918-4e40f3261c7a", "Bryan", "tech"),
    ("09919247-f4b2-45d8-a75e-86fc2fceaebf", "Katya", "any"),
    ("03f8332d-9046-42a1-bff3-3b2309f77b58", "Graham", "any"),
    ("bfed3e3e-7d44-4fdb-b2be-ce9a9fd0b9b5", "Amina", "any"),
    ("b4fc2d60-3b82-4694-b243-93e9d2bb0242", "Anastasia", "any"),
]

# Confirmed empirically in heygen_POC: these avatars stream on a green
# backdrop, so a background swap is visible. The others have a real scene
# baked into their video and ignore the background choice.
_GREEN_SCREEN = {"Katya", "Graham", "Amina", "Anastasia"}

AVATAR_LIBRARY = [
    {
        "id": id_,
        "name": name,
        "industry": industry,
        "green_screen": name in _GREEN_SCREEN,
        "image_path": f"assets/POC_avatar/{id_}.png",
    }
    for id_, name, industry in _AVATAR_SEEDS
]

BACKGROUNDS = [
    {"id": "none", "name": "Original (no swap)", "image_path": None},
    {"id": "office", "name": "Office", "image_path": "assets/POC_background/background_office.png"},
    {"id": "home_office", "name": "Home Office", "image_path": "assets/POC_background/background_home_office.png"},
    {"id": "hospital", "name": "Hospital", "image_path": "assets/POC_background/background_hospital.png"},
]


# Languages HeyGen LiveAvatar accepts for avatar_persona.language (GET /v1/languages,
# minus "multi"). The avatar speaks, and is briefed to speak, the simulation's language.
LANGUAGES = {
    "en": "English", "ar": "Arabic", "bn": "Bengali", "bg": "Bulgarian", "zh": "Chinese",
    "hr": "Croatian", "cs": "Czech", "da": "Danish", "nl": "Dutch", "fi": "Finnish",
    "fr": "French", "de": "German", "el": "Greek", "hi": "Hindi", "hu": "Hungarian",
    "id": "Indonesian", "it": "Italian", "ja": "Japanese", "ko": "Korean", "ms": "Malay",
    "mt": "Maltese", "no": "Norwegian", "pl": "Polish", "pt": "Portuguese", "ro": "Romanian",
    "ru": "Russian", "sk": "Slovak", "es": "Spanish", "sv": "Swedish", "tl": "Tagalog",
    "ta": "Tamil", "tr": "Turkish", "uk": "Ukrainian", "vi": "Vietnamese",
}


def language_name(code: str | None) -> str:
    return LANGUAGES.get(code or "en", "English")


def get_avatar(avatar_id: str) -> dict | None:
    return next((a for a in AVATAR_LIBRARY if a["id"] == avatar_id), None)


def get_background(background_id: str) -> dict | None:
    return next((b for b in BACKGROUNDS if b["id"] == background_id), None)


_THUMB_CACHE: dict[str, bytes] = {}


def thumbnail_jpeg(image_path: str, max_px: int = 320) -> bytes:
    """Small JPEG of an asset (backgrounds are ~8 MB PNGs). Cached in memory."""
    key = f"{image_path}:{max_px}"
    if key not in _THUMB_CACHE:
        from PIL import Image as PILImage

        with PILImage.open(Path(ROOT) / image_path) as img:
            img = img.convert("RGB")
            img.thumbnail((max_px, max_px))
            buf = BytesIO()
            img.save(buf, format="JPEG", quality=80)
            _THUMB_CACHE[key] = buf.getvalue()
    return _THUMB_CACHE[key]
