"""Members deleting their own account (App Store guideline 5.1.1(v)).

Covers the store (row + whole feed folder gone, owner refused), OAuth tokens
being purged, and both confirmation paths over HTTP: password, and Sign in
with Apple — which also revokes the app's Apple authorization.
"""
import re
from urllib.parse import parse_qs, urlparse

import pytest
from starlette.testclient import TestClient

from apple_workouts_mcp.account_http import AccountRoutes, _ticket
from apple_workouts_mcp.accounts import OWNER, AccountError, AccountStore
from apple_workouts_mcp.oauth import OAuthProvider, OAuthRoutes
from tests import test_apple_signin as apple_tests
from tests.test_apple_signin import BASE, CB, CHALLENGE, INVITE, VERIFIER, _to_apple_and_back

apple_fixture = apple_tests.apple   # the shared stand-in for Apple, as a fixture here

PW = "correct-horse-1"


def _app(tmp_path, signin=None):
    accounts = AccountStore(tmp_path, "owner-pw", invite_code=INVITE)
    provider = OAuthProvider(BASE, "owner-pw", tmp_path / "oauth.json", accounts=accounts)
    provider.apple = signin

    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 404, "headers": []})
        await send({"type": "http.response.body", "body": b""})
    app = OAuthRoutes(AccountRoutes(inner, provider, signin), provider)
    return TestClient(app, base_url=BASE, follow_redirects=False), provider


def _ticket_in(html: str) -> str:
    return re.search(r'name="ticket" value="([^"]+)"', html).group(1)


def _connector_token(c, provider, email, password):
    cid = c.post("/oauth/register", json={"redirect_uris": [CB]}).json()["client_id"]
    q = {"client_id": cid, "redirect_uri": CB, "response_type": "code", "state": "s",
         "code_challenge": CHALLENGE, "code_challenge_method": "S256"}
    r = c.post("/oauth/authorize", data={**q, "email": email, "password": password})
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    return {**c.post("/oauth/token", data={
        "grant_type": "authorization_code", "code": code, "client_id": cid,
        "redirect_uri": CB, "code_verifier": VERIFIER}).json(), "client_id": cid}


# ------------------------------------------------------------------ the store
def test_store_delete_removes_the_row_and_the_whole_feed_folder(tmp_path):
    s = AccountStore(tmp_path, "owner-pw", invite_code=INVITE)
    alice = s.create("a@example.com", PW, invite=INVITE)
    bob = s.create("b@example.com", PW, invite=INVITE)
    for who in (alice, bob):
        s.store_for(who.id).save({"workouts": []})
        (s.store_for(who.id).dir / "completed.json").write_text("{}")
    s.delete(alice.id)
    assert s.identity(alice.id) is None
    assert not (tmp_path / "users" / alice.id).exists()
    assert (tmp_path / "users" / bob.id / "completed.json").exists()   # others untouched
    with pytest.raises(AccountError) as gone:
        s.delete(alice.id)
    assert gone.value.status == 404


def test_store_delete_refuses_the_owner_and_junk_ids(tmp_path):
    s = AccountStore(tmp_path, "owner-pw", invite_code=INVITE)
    with pytest.raises(AccountError) as owner:
        s.delete(OWNER)
    assert owner.value.status == 403
    with pytest.raises(AccountError):
        s.delete("../../etc")


def test_revoke_user_drops_only_that_persons_tokens(tmp_path):
    c, provider = _app(tmp_path)
    alice = provider.accounts.create("a@example.com", PW, invite=INVITE)
    provider.accounts.create("b@example.com", PW, invite=INVITE)
    a = _connector_token(c, provider, "a@example.com", PW)
    b = _connector_token(c, provider, "b@example.com", PW)
    assert provider.revoke_user(alice.id) == 2                 # access + refresh
    assert provider.verify(a["access_token"]) is None
    assert provider.verify(b["access_token"]) is not None


# ------------------------------------------------------------ over HTTP: password
def test_password_member_deletes_their_account(tmp_path):
    c, provider = _app(tmp_path)
    alice = provider.accounts.create("a@example.com", PW, invite=INVITE)
    provider.accounts.store_for(alice.id).save({"workouts": []})
    tokens = _connector_token(c, provider, "a@example.com", PW)

    page = c.post("/account", data={"email": "a@example.com", "password": PW})
    assert "Delete account" in page.text
    confirm = c.post("/account", data={"ticket": _ticket_in(page.text),
                                       "action": "delete_confirm"})
    assert confirm.status_code == 200 and "Type DELETE" in confirm.text
    ticket = _ticket_in(confirm.text)

    nope = c.post("/account", data={"ticket": ticket, "action": "delete",
                                    "password": PW, "confirm": "yes"})
    assert nope.status_code == 400 and provider.accounts.identity(alice.id)
    wrong = c.post("/account", data={"ticket": ticket, "action": "delete",
                                     "password": "not-my-password", "confirm": "DELETE"})
    assert wrong.status_code == 401 and provider.accounts.identity(alice.id)

    done = c.post("/account", data={"ticket": ticket, "action": "delete",
                                    "password": PW, "confirm": "delete"})
    assert done.status_code == 200 and "Your account is deleted" in done.text
    assert provider.accounts.identity(alice.id) is None
    assert not (tmp_path / "users" / alice.id).exists()
    assert provider.verify(tokens["access_token"]) is None
    refreshed = c.post("/oauth/token", data={"grant_type": "refresh_token",
                                             "refresh_token": tokens["refresh_token"],
                                             "client_id": tokens["client_id"]})
    assert refreshed.status_code == 400                     # refresh token purged too
    # the old ticket now points at nobody
    again = c.post("/account", data={"ticket": ticket, "action": "delete_confirm"})
    assert again.status_code == 401


def test_owner_has_no_delete_button_and_cannot_post_one(tmp_path):
    c, provider = _app(tmp_path)
    page = c.post("/account", data={"password": "owner-pw"})
    assert page.status_code == 200 and "Delete account" not in page.text
    r = c.post("/account", data={"ticket": _ticket(OWNER), "action": "delete",
                                 "password": "owner-pw", "confirm": "DELETE"})
    assert r.status_code == 403


# --------------------------------------------------------- over HTTP: Apple
def _apple_member(c, provider, fake):
    page = _to_apple_and_back(c, fake)
    pending = page.text.split('name="pending" value="')[1].split('"')[0]
    c.post("/oauth/apple/finish", data={"pending": pending, "invite": INVITE})
    return provider.accounts.members()[0]["id"]


def _confirm_with_apple(c, fake, user_id):
    r = c.post("/account", data={"ticket": _ticket(user_id), "action": "delete",
                                 "confirm": "DELETE"})
    assert r.status_code == 302 and r.headers["location"].startswith(
        "https://appleid.apple.com/auth/authorize?")
    q = parse_qs(urlparse(r.headers["location"]).query)
    fake.claims["nonce"] = q["nonce"][0]
    return c.post("/oauth/apple/callback", data={"state": q["state"][0], "code": "good-code"})


def test_apple_member_confirms_with_apple_and_the_app_is_revoked(tmp_path, apple_fixture):
    signin, fake = apple_fixture
    c, provider = _app(tmp_path, signin)
    uid = _apple_member(c, provider, fake)
    confirm = c.post("/account", data={"ticket": _ticket(uid), "action": "delete_confirm"})
    assert "Confirm with Apple" in confirm.text and 'name="password"' not in confirm.text

    done = _confirm_with_apple(c, fake, uid)
    assert done.status_code == 200 and "Your account is deleted" in done.text
    assert "removed from your Apple ID" in done.text
    assert fake.revoked == [("apple-refresh", "refresh_token")]
    assert provider.accounts.identity(uid) is None


def test_a_different_apple_id_cannot_delete_the_account(tmp_path, apple_fixture):
    signin, fake = apple_fixture
    c, provider = _app(tmp_path, signin)
    uid = _apple_member(c, provider, fake)
    fake.claims["sub"] = "999999.someone-else"
    r = _confirm_with_apple(c, fake, uid)
    assert r.status_code == 403 and provider.accounts.identity(uid)
    assert fake.revoked == []


def test_apple_revoke_failure_still_deletes_and_says_so(tmp_path, apple_fixture):
    signin, fake = apple_fixture
    c, provider = _app(tmp_path, signin)
    uid = _apple_member(c, provider, fake)
    fake.revoke_status = 400
    done = _confirm_with_apple(c, fake, uid)
    assert done.status_code == 200 and "didn't confirm" in done.text
    assert provider.accounts.identity(uid) is None
