import json

import pytest
from google.auth.exceptions import RefreshError

from owae import youtube


def expired_token(tmp_path):
    tok = tmp_path / "tok.json"
    tok.write_text(json.dumps({"token": "old", "refresh_token": "r", "client_id": "c", "client_secret": "s",
                               "token_uri": "https://oauth2.googleapis.com/token",
                               "scopes": youtube.SCOPES, "expiry": "2020-01-01T00:00:00Z"}))
    return tok


def test_a_revoked_sign_in_signs_you_out(tmp_path, monkeypatch):
    tok = expired_token(tmp_path)

    def refused(self, request):
        raise RefreshError("invalid_grant: Token has been expired or revoked.",
                           {"error": "invalid_grant", "error_description": "Token has been expired or revoked."})

    monkeypatch.setattr("google.oauth2.credentials.Credentials.refresh", refused)
    with pytest.raises(youtube.YouTubeSignInExpired) as err:
        youtube._credentials(tmp_path / "cs.json", tok)
    assert not tok.exists()                       # the app now shows "Connect YouTube" again
    assert not youtube.is_signed_in(tok)
    assert "Connect YouTube" in youtube.friendly_error(err.value)


def test_friendly_error_explains_invalid_grant():
    e = RuntimeError("('invalid_grant: Token has been expired or revoked.', {'error': 'invalid_grant'})")
    assert "Connect YouTube" in youtube.friendly_error(e)
