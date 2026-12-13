from typing import Any, Dict, List
from core.seo_engine import SEOEngine


class StudioIntelEngine:
    """Unified embedded YouTube Studio intelligence (SEO, Hooks, Auto-Tags, dynamic channel signature)."""

    def __init__(self, seo_engine: SEOEngine) -> None:
        self.seo_engine = seo_engine
        self.module_status: str = "active"

    def analyze_and_optimize(
        self,
        title: str,
        description: str,
        tags: List[str],
        content_type: str = "short",
    ) -> Dict[str, Any]:
        """Auto-apply dynamic channel signature, verify hook/retention cues, and score 0-100."""
        sig = (self.seo_engine.SIGNATURE_TAG or "#islamify-ai").strip()
        sig_plain = sig.lstrip("#")
        signed_title = self.seo_engine.ensure_signature(
            title, content_type=content_type, signature_tag=sig
        )

        clean_tags = [t.strip() for t in tags if t.strip()]
        tag_set = {t.lower() for t in clean_tags}
        if sig_plain.lower() not in tag_set:
            clean_tags.append(sig_plain)
            tag_set.add(sig_plain.lower())
        if content_type == "short" and "shorts" not in tag_set:
            clean_tags.insert(0, "Shorts")

        score_data = self.seo_engine.score(
            title=signed_title,
            description=description,
            tags=clean_tags,
            content_type=content_type,
        )

        hooks_ok: List[str] = []
        if any(sep in signed_title for sep in ("|", "—", ":")):
            hooks_ok.append("Separator Hook")
        if len(signed_title) <= 78:
            hooks_ok.append("Mobile CTR Fit")
        if sig.lower() in signed_title.lower():
            hooks_ok.append("Stealth Tag Verified")
        if len(clean_tags) >= 8:
            hooks_ok.append("Tag Density OK")

        return {
            "signed_title": signed_title,
            "tags": clean_tags,
            "score": score_data["score"],
            "notes": score_data["notes"],
            "breakdown": score_data["breakdown"],
            "hooks_ok": hooks_ok,
        }
