"""Uploads an approved video to the user's YouTube channel (YouTube Data API v3)."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


class YouTubeNotConfigured(RuntimeError):
    pass


SIGNED_OUT = ("Your YouTube sign-in has expired. Press Connect YouTube to sign in again, then upload. "
              "(Google ends sign-ins after 7 days while your Google Cloud app is in Testing mode.)")


class YouTubeSignInExpired(RuntimeError):
    """Google refused the saved sign-in (expired or revoked)."""


def _credentials(client_secret: Path, token: Path):
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    creds = None
    if token.exists():
        creds = Credentials.from_authorized_user_file(str(token), SCOPES)
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError as e:   # expired or revoked: forget it, so the app offers Connect YouTube again
            token.unlink(missing_ok=True)
            raise YouTubeSignInExpired(SIGNED_OUT) from e
    else:
        if not client_secret.exists():
            raise YouTubeNotConfigured(
                f"Missing {client_secret}. Create an OAuth client (Desktop app) in Google Cloud "
                "Console with the YouTube Data API v3 enabled, and save its JSON there. See README.")
        flow = InstalledAppFlow.from_client_secrets_file(str(client_secret), SCOPES)
        creds = flow.run_local_server(port=0, prompt="consent",
                                      success_message="Signed in. You can close this tab and go back to OW AutoEditor.")
    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text(creds.to_json(), encoding="utf-8")
    return creds


def friendly_error(e: Exception) -> str:
    """What to show for a failed upload: plain words for the daily quota, else the error itself."""
    text = str(e)
    if "quotaExceeded" in text or "uploadLimitExceeded" in text:
        return "YouTube's daily upload limit is used up. Try again tomorrow."
    if isinstance(e, YouTubeSignInExpired) or "invalid_grant" in text:
        return SIGNED_OUT
    return text


def is_signed_in(token: Path) -> bool:
    return token.exists()


def sign_in(client_secret: Path, token: Path) -> None:
    _credentials(client_secret, token)


def upload(video_path: Path, title: str, description: str, tags: list[str], privacy: str,
           category_id: str, client_secret: Path, token: Path,
           progress: Callable[[float], None] | None = None) -> str:
    """Upload and return the YouTube video id."""
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = _credentials(client_secret, token)
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    body = {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": tags[:30],
            "categoryId": category_id,
        },
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    media = MediaFileUpload(str(video_path), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        status, resp = req.next_chunk()
        if status and progress:
            progress(status.progress())
    vid = resp["id"]
    log.info("uploaded %s -> https://youtube.com/shorts/%s", video_path.name, vid)
    return vid


def set_thumbnail(video_id: str, path: Path, client_secret: Path, token: Path) -> None:
    """Set a video's custom thumbnail (needs a phone-verified channel). Works with the upload scope."""
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = _credentials(client_secret, token)
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    yt.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(path), mimetype="image/jpeg")).execute()
