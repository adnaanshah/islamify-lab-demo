import re
from typing import Any, Dict, Optional, Pattern, Tuple
import requests

from core.api_simulator import get_secret

MASTER_PROMPT_TEMPLATE = """Write ONLY the spoken English voiceover line for a {duration}-second Quran reflection Short about Surah {surah_name} ({surah}:{ayah}).

Authentic Translation (Sahih International): "{english}"

STRICT RULES:
- Output ONLY the exact words the narrator should say out loud (15 to 22 words max).
- Do NOT include timestamps (like 0-3s), visual directions, colors, camera notes, headings, bullet points, or labels like "Voiceover:" or "Blueprint:".
- Do NOT repeat the Surah name or verse number.
- Stay calm, warm, gentle, and faithful to the authentic meaning above.
- Use peaceful modern English (e.g., say "heart" instead of "breast" or "bosom", omit bracketed translator notes like [O Muhammad]).
- Output plain text only, with no quotes around it."""

# Pre-compiled ordered phrase replacements (case-insensitive)
_COMPILED_REPLACEMENTS: Tuple[Tuple[Pattern[str], str], ...] = (
    (re.compile(r"\[\s*O\s+Muhammad\s*\]\s*,?\s*", re.IGNORECASE), ""),
    (re.compile(r"\[\s*O\s+Prophet\s*\]\s*,?\s*", re.IGNORECASE), ""),
    (re.compile(r"\byour\s+breast\b", re.IGNORECASE), "your heart"),
    (re.compile(r"\btheir\s+breasts\b", re.IGNORECASE), "their hearts"),
    (re.compile(r"\bthe\s+breasts\b", re.IGNORECASE), "the hearts"),
    (re.compile(r"\bbreasts\b", re.IGNORECASE), "hearts"),
    (re.compile(r"\bbreast\b", re.IGNORECASE), "heart"),
    (re.compile(r"\bbosoms\b", re.IGNORECASE), "hearts"),
    (re.compile(r"\bbosom\b", re.IGNORECASE), "heart"),
    (re.compile(r"\bloins\b", re.IGNORECASE), "lineage"),
    (re.compile(r"\bwrath\b", re.IGNORECASE), "displeasure"),
    (re.compile(r"\bvengeance\b", re.IGNORECASE), "justice"),
)
_COMMA_CLEAN_RE = re.compile(r"\s*,\s*,+")
_PUNCT_SPACE_RE = re.compile(r"\s+([,.;:?!])")
_MULTI_SPACE_RE = re.compile(r"\s{2,}")
_LEAD_MARKER_RE = re.compile(r"^\s*[-*•\d.]+\s*")

_BAD_MARKERS = (
    "0–3s",
    "0-3s",
    "3–9s",
    "3-9s",
    "blueprint",
    "obsidian black",
    "voiceover:",
    "no music or instruments",
)


def soften_translation(text: str) -> str:
    """Clean bracketed notes and replace archaic/sensitive words with peaceful modern equivalents."""
    if not text:
        return ""
    cleaned = text
    for pattern, repl in _COMPILED_REPLACEMENTS:
        cleaned = pattern.sub(repl, cleaned)
    cleaned = _COMMA_CLEAN_RE.sub(", ", cleaned)
    cleaned = _PUNCT_SPACE_RE.sub(r"\1", cleaned)
    return _MULTI_SPACE_RE.sub(" ", cleaned).strip()


class ScriptEngine:
    """Script generator using local Duck.ai worker, env-aware Gemini API, or authentic offline fallback."""

    def __init__(self, duck_assistant: Optional[Any] = None) -> None:
        self.duck_assistant = duck_assistant
        self.gemini_key = get_secret("GEMINI_API_KEY")

    def attach_duck(self, duck_assistant: Any) -> None:
        """Attach the running OnlineStudioAssistant (Duck.ai) instance after startup."""
        self.duck_assistant = duck_assistant

    def build_master_prompt(self, ayah_data: Dict[str, Any], duration: int = 15) -> str:
        safe_english = soften_translation(ayah_data.get("english", ""))
        return MASTER_PROMPT_TEMPLATE.format(
            surah_name=ayah_data["surah_name"],
            surah=ayah_data["surah"],
            ayah=ayah_data["ayah"],
            english=safe_english,
            duration=duration,
        )

    @staticmethod
    def _sanitize_spoken_line(text: str, fallback: str) -> str:
        if not text:
            return fallback
        lower = text.lower()
        if any(bad in lower for bad in _BAD_MARKERS):
            return fallback
        cleaned = _LEAD_MARKER_RE.sub("", text.strip())
        cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip(" \"'")
        cleaned = soften_translation(cleaned)
        return cleaned[:280] if len(cleaned) > 10 else fallback

    def generate_narration(
        self, ayah_data: Dict[str, Any], duration: int = 15
    ) -> Dict[str, str]:
        safe_english = soften_translation(ayah_data.get("english", ""))
        if "english" in ayah_data:
            ayah_data["english"] = safe_english

        prompt = self.build_master_prompt(ayah_data, duration)
        clean_intro = "Take a moment for a calm reminder from the Quran."
        fallback_line = safe_english

        # 1. Local Duck.ai (free, zero API key) when attached and warm
        if self.duck_assistant is not None and hasattr(self.duck_assistant, "ask_raw"):
            try:
                duck_text = self.duck_assistant.ask_raw(prompt, timeout=35.0)
                spoken = self._sanitize_spoken_line(duck_text, fallback_line)
                if spoken != fallback_line:
                    return {
                        "prompt": prompt,
                        "intro_text": clean_intro,
                        "english_text": spoken,
                        "source": "duck-ai-free",
                    }
            except Exception:
                pass

        # 2. Optional Gemini REST API (env-aware: GH Secrets in CI, .env locally)
        if self.gemini_key:
            try:
                url = (
                    "https://generativelanguage.googleapis.com/v1beta/models/"
                    f"gemini-2.0-flash:generateContent?key={self.gemini_key}"
                )
                resp = requests.post(
                    url,
                    json={"contents": [{"parts": [{"text": prompt}]}]},
                    timeout=12,
                )
                if resp.ok:
                    text = (
                        resp.json()
                        .get("candidates", [{}])[0]
                        .get("content", {})
                        .get("parts", [{}])[0]
                        .get("text", "")
                    )
                    spoken = self._sanitize_spoken_line(text, fallback_line)
                    return {
                        "prompt": prompt,
                        "intro_text": clean_intro,
                        "english_text": spoken,
                        "source": "gemini-api",
                    }
            except Exception:
                pass

        # 3. Deterministic offline fallback (GitHub Actions safe)
        return {
            "prompt": prompt,
            "intro_text": clean_intro,
            "english_text": fallback_line,
            "source": "authentic-direct",
        }
