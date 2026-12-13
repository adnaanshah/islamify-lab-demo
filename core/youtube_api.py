from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from core.api_simulator import APISimulatorHub
from core.quota_tracker import QuotaTracker

BASE_DIR = Path(__file__).resolve().parent.parent
CLIENT_SECRET = BASE_DIR / "client_secret.json"
TOKEN_FILE = BASE_DIR / "token.json"

SCOPES = [
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]

IST = timezone(timedelta(hours=5, minutes=30))


class YouTubeAPI:
    """Multi-channel YouTube Data API v3 wrapper with env-aware auth and quota tracking."""

    def __init__(self, channel: str = "studio") -> None:
        self.channel = channel
        self._service = None
        self.connected = False
        self.last_error = ""
        self._api_hub = APISimulatorHub()
        self._connect()

    @property
    def service(self) -> Any:
        """Public alias for _service so cross-run audit helpers can access YouTube Data API v3."""
        return self._service

    @staticmethod
    def _track_units(units: int) -> None:
        try:
            QuotaTracker().add_youtube_units(units)
        except Exception:
            pass

    def _connect(self) -> None:
        try:
            creds: Optional[Credentials] = None
            ch_creds = self._api_hub.youtube.get_credentials(self.channel)
            raw_token = ch_creds.get("token_json", "").strip()
            raw_secret = ch_creds.get("client_secret_json", "").strip()

            # 1. Prefer env / GitHub Secrets token JSON (multi-channel safe)
            if raw_token:
                try:
                    info = json.loads(raw_token)
                    creds = Credentials.from_authorized_user_info(info, SCOPES)
                except Exception:
                    creds = None

            # 2. Fallback to local token.json file
            if creds is None and TOKEN_FILE.exists():
                creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)

            if not creds or not creds.valid:
                if creds and creds.expired and creds.refresh_token:
                    creds.refresh(Request())
                    if TOKEN_FILE.exists() or not raw_token:
                        TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
                elif raw_secret:
                    flow = InstalledAppFlow.from_client_config(
                        json.loads(raw_secret), SCOPES
                    )
                    creds = flow.run_local_server(port=0)
                    TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
                elif CLIENT_SECRET.exists():
                    flow = InstalledAppFlow.from_client_secrets_file(
                        str(CLIENT_SECRET), SCOPES
                    )
                    creds = flow.run_local_server(port=0)
                    TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
                else:
                    self.last_error = "Missing YouTube OAuth token and client secret"
                    self.connected = False
                    return

            self._service = build(
                "youtube", "v3", credentials=creds, cache_discovery=False
            )
            self.connected = True
            self.last_error = ""
        except Exception as exc:
            self.connected = False
            self.last_error = str(exc)

    def ensure_connected(self) -> bool:
        if not self.connected or self._service is None:
            self._connect()
        return self.connected

    def get_channel_stats(self) -> Dict[str, Any]:
        default_stats = {
            "connected": False,
            "subscribers": 0,
            "views": 0,
            "videos": 0,
            "title": "Islamify",
        }
        if not self.ensure_connected():
            return default_stats
        try:
            resp = (
                self._service.channels()
                .list(part="snippet,statistics,contentDetails", mine=True)
                .execute()
            )
            self._track_units(1)
            items = resp.get("items", [])
            if not items:
                return default_stats
            ch = items[0]
            stats = ch.get("statistics", {})
            return {
                "connected": True,
                "title": ch.get("snippet", {}).get("title", "Islamify"),
                "subscribers": int(stats.get("subscriberCount", 0)),
                "views": int(stats.get("viewCount", 0)),
                "videos": int(stats.get("videoCount", 0)),
                "uploads_playlist": ch.get("contentDetails", {})
                .get("relatedPlaylists", {})
                .get("uploads", ""),
            }
        except Exception as exc:
            self.last_error = str(exc)
            return default_stats

    def list_videos(self, max_results: int = 50) -> List[Dict[str, Any]]:
        if not self.ensure_connected():
            return []
        stats = self.get_channel_stats()
        uploads_id = stats.get("uploads_playlist")
        if not uploads_id:
            return []
        try:
            pl = (
                self._service.playlistItems()
                .list(
                    part="contentDetails",
                    playlistId=uploads_id,
                    maxResults=min(50, max_results),
                )
                .execute()
            )
            self._track_units(1)
            video_ids = [i["contentDetails"]["videoId"] for i in pl.get("items", [])]
            if not video_ids:
                return []

            v_resp = (
                self._service.videos()
                .list(part="snippet,status,statistics", id=",".join(video_ids))
                .execute()
            )
            self._track_units(1)
            results: List[Dict[str, Any]] = []
            for v in v_resp.get("items", []):
                snippet = v.get("snippet", {})
                status = v.get("status", {})
                v_stats = v.get("statistics", {})
                publish_at = status.get("publishAt") or ""
                privacy = status.get("privacyStatus", "private")
                results.append(
                    {
                        "id": v["id"],
                        "title": snippet.get("title", ""),
                        "privacy": privacy,
                        "publish_at": publish_at,
                        "published_at": snippet.get("publishedAt", ""),
                        "views": int(v_stats.get("viewCount", 0)),
                        "likes": int(v_stats.get("likeCount", 0)),
                        "url": f"https://www.youtube.com/watch?v={v['id']}",
                        "thumbnail": snippet.get("thumbnails", {})
                        .get("medium", {})
                        .get("url", ""),
                        "is_scheduled": bool(publish_at and privacy == "private"),
                    }
                )
            return results
        except Exception as exc:
            self.last_error = str(exc)
            return []

    def audit_video_status(self, video_id: str) -> Dict[str, Any]:
        """Check status & contentDetails for a single video (used by the cross-run audit loop)."""
        if not self.ensure_connected():
            return {"ok": False, "error": self.last_error or "YouTube not connected"}
        try:
            resp = (
                self._service.videos()
                .list(part="status,contentDetails", id=video_id)
                .execute()
            )
            self._track_units(1)
            items = resp.get("items") or []
            if not items:
                return {"ok": False, "error": "Video not found"}
            info = items[0]
            status_obj = info.get("status", {})
            cd_obj = info.get("contentDetails", {})
            reasons: List[str] = []
            if cd_obj.get("licensedContent") is True:
                reasons.append("licensedContent=True (likely Content ID)")
            if status_obj.get("uploadStatus") in ("rejected", "failed"):
                reasons.append(f"uploadStatus={status_obj.get('uploadStatus')}")
            if status_obj.get("rejectionReason"):
                reasons.append(f"rejection={status_obj.get('rejectionReason')}")
            blocked = (cd_obj.get("regionRestriction") or {}).get("blocked")
            if blocked:
                reasons.append(f"regionBlocked={len(blocked)} regions")
            return {
                "ok": True,
                "video_id": video_id,
                "flagged": bool(reasons),
                "reasons": reasons,
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_or_create_playlist(
        self, title: str, description: str = ""
    ) -> Optional[str]:
        if not self.ensure_connected():
            return None
        try:
            resp = (
                self._service.playlists()
                .list(part="snippet", mine=True, maxResults=50)
                .execute()
            )
            self._track_units(1)
            for item in resp.get("items", []):
                if item["snippet"]["title"].strip().lower() == title.strip().lower():
                    return item["id"]
            created = (
                self._service.playlists()
                .insert(
                    part="snippet,status",
                    body={
                        "snippet": {
                            "title": title,
                            "description": description or f"{title} — Islamify",
                        },
                        "status": {"privacyStatus": "public"},
                    },
                )
                .execute()
            )
            self._track_units(50)
            return created["id"]
        except Exception as exc:
            self.last_error = str(exc)
            return None

    def add_to_playlist(self, playlist_id: str, video_id: str) -> bool:
        if not self.ensure_connected() or not playlist_id:
            return False
        try:
            self._service.playlistItems().insert(
                part="snippet",
                body={
                    "snippet": {
                        "playlistId": playlist_id,
                        "resourceId": {"kind": "youtube#video", "videoId": video_id},
                    }
                },
            ).execute()
            self._track_units(50)
            return True
        except Exception:
            return False

    def upload_video(
        self,
        video_path: Path,
        title: str,
        description: str,
        tags: List[str],
        mode: str = "unlisted",
        publish_at_ist: Optional[datetime] = None,
        playlist_title: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not self.ensure_connected():
            return {"ok": False, "error": self.last_error or "YouTube not connected"}

        status_body: Dict[str, Any] = {"selfDeclaredMadeForKids": False}
        if mode == "schedule" and publish_at_ist is not None:
            utc_dt = publish_at_ist.astimezone(timezone.utc)
            status_body["privacyStatus"] = "private"
            status_body["publishAt"] = utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        elif mode == "public":
            status_body["privacyStatus"] = "public"
        else:
            status_body["privacyStatus"] = "unlisted"

        body = {
            "snippet": {
                "title": title[:100],
                "description": description[:4900],
                "tags": tags[:30],
                "categoryId": "27",
                "defaultLanguage": "en",
            },
            "status": status_body,
        }

        try:
            media = MediaFileUpload(
                str(video_path),
                mimetype="video/mp4",
                chunksize=4 * 1024 * 1024,
                resumable=True,
            )
            req = self._service.videos().insert(
                part="snippet,status", body=body, media_body=media
            )
            resp = req.execute()
            self._track_units(1600)
            vid_id = resp.get("id", "")
            if playlist_title and vid_id:
                pl_id = self.get_or_create_playlist(playlist_title)
                if pl_id:
                    self.add_to_playlist(pl_id, vid_id)
            return {"ok": True, "video_id": vid_id, "url": f"https://youtu.be/{vid_id}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def set_video_status(
        self,
        video_id: str,
        privacy: str = "public",
        publish_at_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Flip a video straight to public (Go Live) or reschedule its UTC publishAt time."""
        if not self.ensure_connected():
            return {"ok": False, "error": self.last_error or "YouTube not connected"}
        try:
            body_status: Dict[str, Any] = {
                "privacyStatus": privacy,
                "selfDeclaredMadeForKids": False,
            }
            if privacy == "private" and publish_at_utc is not None:
                dt_utc = publish_at_utc.astimezone(timezone.utc)
                if dt_utc <= datetime.now(timezone.utc):
                    return {
                        "ok": False,
                        "error": "Schedule time must be in the future (UTC).",
                    }
                body_status["publishAt"] = dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

            resp = (
                self._service.videos()
                .update(part="status", body={"id": video_id, "status": body_status})
                .execute()
            )
            self._track_units(50)
            return {
                "ok": True,
                "id": resp.get("id", video_id),
                "status": resp.get("status", {}),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def delete_video(self, video_id: str) -> Dict[str, Any]:
        if not self.ensure_connected():
            return {"ok": False, "error": self.last_error or "YouTube not connected"}
        try:
            self._service.videos().delete(id=video_id).execute()
            self._track_units(50)
            return {"ok": True, "deleted": video_id}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
