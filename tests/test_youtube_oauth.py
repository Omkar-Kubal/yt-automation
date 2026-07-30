from pathlib import Path

import pytest

import youtube


class FakeStorage:
    saved_credentials = None
    saved_path = None

    def __init__(self, path):
        self.path = path

    def get(self):
        return None

    def put(self, credentials):
        FakeStorage.saved_path = self.path
        FakeStorage.saved_credentials = credentials


class FakeFlow:
    def __init__(self):
        self.redirect_uri = None
        self.exchanged_code = None
        self.params = {}

    def step2_exchange(self, code):
        self.exchanged_code = code
        return {"access": "token"}

    def step1_get_authorize_url(self):
        return "https://accounts.google.com/o/oauth2/auth?test=1"


def test_exchange_oauth_callback_url_stores_credentials(monkeypatch, tmp_path):
    flow = FakeFlow()

    def fake_flow_from_clientsecrets(client_secret_file, scope, message=None):
        assert client_secret_file == str(tmp_path / "client_secret.json")
        assert scope == ["https://www.googleapis.com/auth/youtube.upload"]
        return flow

    monkeypatch.setattr(youtube, "flow_from_clientsecrets", fake_flow_from_clientsecrets)
    monkeypatch.setattr(youtube, "Storage", FakeStorage)
    FakeStorage.saved_credentials = None
    FakeStorage.saved_path = None

    token_path = youtube.exchange_oauth_callback_url(
        "http://localhost:8080/?code=abc123&scope=upload",
        token_path=tmp_path / "worker.py-oauth2.json",
        client_secrets_file=str(tmp_path / "client_secret.json"),
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )

    assert token_path == tmp_path / "worker.py-oauth2.json"
    assert flow.redirect_uri == "http://localhost:8080/"
    assert flow.exchanged_code == "abc123"
    assert FakeStorage.saved_credentials == {"access": "token"}
    assert FakeStorage.saved_path == str(token_path)


def test_exchange_oauth_callback_url_rejects_missing_code(tmp_path):
    with pytest.raises(ValueError, match="No OAuth authorization code"):
        youtube.exchange_oauth_callback_url(
            "http://localhost:8080/?scope=upload",
            token_path=tmp_path / "worker.py-oauth2.json",
            client_secrets_file=str(tmp_path / "client_secret.json"),
        )


def test_initialize_upload_sets_public_made_for_kids_status(monkeypatch):
    captured = {}

    class FakeVideos:
        def insert(self, **kwargs):
            captured.update(kwargs)
            return object()

    class FakeYoutube:
        def videos(self):
            return FakeVideos()

    monkeypatch.setattr(youtube, "MediaFileUpload", lambda *_args, **_kwargs: "media")
    monkeypatch.setattr(youtube, "resumable_upload", lambda _request: {"id": "video-id"})

    response = youtube.initialize_upload(
        FakeYoutube(),
        {
            "file": "clip.mp4",
            "title": "Clip title",
            "description": "Description",
            "category": "28",
            "keywords": "kids,shorts",
            "privacyStatus": "public",
            "madeForKids": True,
        },
    )

    assert response == {"id": "video-id"}
    assert captured["body"]["status"] == {
        "privacyStatus": "public",
        "madeForKids": True,
        "selfDeclaredMadeForKids": True,
    }


def test_default_scopes_include_readonly_analytics():
    assert "https://www.googleapis.com/auth/yt-analytics.readonly" in youtube.SCOPES


def test_create_oauth_authorization_url_forces_offline_reconsent(
    monkeypatch,
    tmp_path,
):
    flow = FakeFlow()
    monkeypatch.setattr(
        youtube,
        "flow_from_clientsecrets",
        lambda *_args, **_kwargs: flow,
    )

    url = youtube.create_oauth_authorization_url(
        redirect_uri="http://localhost:8080/",
        client_secrets_file=str(tmp_path / "client_secret.json"),
    )

    assert url.startswith("https://accounts.google.com/")
    assert flow.redirect_uri == "http://localhost:8080/"
    assert flow.params == {
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
    }
