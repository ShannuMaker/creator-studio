import os
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
CLIENT_SECRETS_FILE = "client_secrets.json"
TOKEN_FILE = "youtube_token.json"


def get_youtube_service():
    creds = None
    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(CLIENT_SECRETS_FILE):
                raise FileNotFoundError(
                    "Missing client_secrets.json in ~/kids_whiteboard/. "
                    "Download it from Google Cloud Console (YouTube Data API v3)."
                )
            flow = InstalledAppFlow.from_client_secrets_file(CLIENT_SECRETS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)

        with open(TOKEN_FILE, "w") as token:
            token.write(creds.to_json())

    return build("youtube", "v3", credentials=creds)


def upload_short(video_path, title, description, tags=None, privacy_status="private", publish_at=None, made_for_kids=True):
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video file not found: {video_path}")

    youtube = get_youtube_service()
    body = {
        "snippet": {
            "title": title[:100],
            "description": description,
            "tags": tags or ["kids", "learning", "shorts", "animation"],
            "categoryId": "27",  # Education
        },
        "status": {
            "privacyStatus": privacy_status,  # "private", "unlisted", or "public"
            "selfDeclaredMadeForKids": bool(made_for_kids),
        **({"publishAt": publish_at, "privacyStatus": "private"} if publish_at else {}),
        },
    }

    media = MediaFileUpload(video_path, mimetype="video/mp4", resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        _, response = request.next_chunk()

    return response["id"]


if __name__ == "__main__":
    # Run once from terminal to authorize your YouTube account and create youtube_token.json
    get_youtube_service()
    print("YouTube authorization successful! Token saved to youtube_token.json")
