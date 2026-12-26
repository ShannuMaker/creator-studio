import os
from pathlib import Path
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from app import db

os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"  # Required for http://localhost:8000

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.readonly",
]

CLIENT_SECRETS_FILE = Path("client_secrets.json")
TOKENS_DIR = Path("data/yt_tokens")
TOKENS_DIR.mkdir(parents=True, exist_ok=True)
REDIRECT_URI = "http://localhost:8000/api/youtube/callback"


def build_auth_url(studio_type: str) -> str:
    if studio_type not in ("kids", "devotional"):
        raise ValueError("studio_type must be 'kids' or 'devotional'")
    if not CLIENT_SECRETS_FILE.exists():
        raise FileNotFoundError("client_secrets.json not found in ~/kids_whiteboard/")

    flow = Flow.from_client_secrets_file(
        str(CLIENT_SECRETS_FILE),
        scopes=SCOPES,
        redirect_uri=REDIRECT_URI,
        autogenerate_code_verifier=False,
    )
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        prompt="consent",
        state=studio_type,
    )
    return auth_url


def complete_oauth_callback(code: str, studio_type: str) -> dict:
    if studio_type not in ("kids", "devotional"):
        raise ValueError("Invalid studio_type in OAuth state")

    flow = Flow.from_client_secrets_file(
        str(CLIENT_SECRETS_FILE),
        scopes=SCOPES,
        redirect_uri=REDIRECT_URI,
        autogenerate_code_verifier=False,
    )
    flow.fetch_token(code=code)
    creds = flow.credentials

    yt = build("youtube", "v3", credentials=creds)
    resp = yt.channels().list(part="snippet", mine=True).execute()
    items = resp.get("items") or []
    if not items:
        raise RuntimeError("No YouTube channel found on the selected Google account.")

    ch = items[0]
    yt_channel_id = ch["id"]
    channel_title = ch["snippet"]["title"]

    token_path = TOKENS_DIR / f"{studio_type}_{yt_channel_id}.json"
    token_path.write_text(creds.to_json(), encoding="utf-8")

    default_kids = studio_type == "kids"
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO youtube_channels (studio_type, yt_channel_id, channel_title, token_path, default_made_for_kids)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (studio_type, yt_channel_id)
            DO UPDATE SET channel_title = EXCLUDED.channel_title, token_path = EXCLUDED.token_path
            RETURNING id, studio_type, yt_channel_id, channel_title, default_made_for_kids
            """,
            (studio_type, yt_channel_id, channel_title, str(token_path), default_kids),
        )
        row = dict(cur.fetchone())
        conn.commit()
    return row


def list_channels(studio_type: str) -> list[dict]:
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, studio_type, yt_channel_id, channel_title, default_made_for_kids, created_at
            FROM youtube_channels
            WHERE studio_type = %s
            ORDER BY id ASC
            """,
            (studio_type,),
        )
        return [dict(r) for r in cur.fetchall()]


def delete_channel(channel_db_id: int) -> None:
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM youtube_channels WHERE id = %s RETURNING token_path", (channel_db_id,))
        row = cur.fetchone()
        conn.commit()
    if row and row.get("token_path"):
        Path(row["token_path"]).unlink(missing_ok=True)


def get_credentials_for_channel(channel_db_id: int) -> Credentials:
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT token_path FROM youtube_channels WHERE id = %s", (channel_db_id,))
        row = cur.fetchone()
    if not row:
        raise ValueError(f"YouTube channel #{channel_db_id} not found.")

    token_path = Path(row["token_path"])
    creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        token_path.write_text(creds.to_json(), encoding="utf-8")
    return creds


def upload_video_to_channel(
    channel_db_id: int,
    video_path: str,
    title: str,
    description: str,
    tags: list[str] | None = None,
    made_for_kids: bool = False,
    privacy_status: str = "private",
    publish_at: str | None = None,
    language: str = "en",
    category_id: str | None = None,
) -> dict:
    creds = get_credentials_for_channel(channel_db_id)
    yt = build("youtube", "v3", credentials=creds)

    status_body = {
        "privacyStatus": "private" if publish_at else privacy_status,
        "selfDeclaredMadeForKids": bool(made_for_kids),
    }
    if publish_at:
        status_body["publishAt"] = publish_at

    resolved_cat = category_id or ("27" if made_for_kids else "22")
    lang_code = (language or "en").strip() or "en"
    snippet = {
        "title": title[:100],
        "description": description[:5000],
        "tags": tags or (["kids learning", "preschool", "toddler learning", "educational shorts"] if made_for_kids else []),
        "categoryId": resolved_cat,
        "defaultLanguage": lang_code,
        "defaultAudioLanguage": lang_code,
    }

    body = {
        "snippet": snippet,
        "status": status_body,
    }

    media = MediaFileUpload(video_path, chunksize=-1, resumable=True, mimetype="video/mp4")
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = req.execute()
    return {"video_id": resp.get("id"), "url": f"https://youtube.com/shorts/{resp.get('id')}"}
