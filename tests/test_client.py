"""McpApiClient against a local stand-in for the MCP's HTTP API."""
import errno
import json
import ssl
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mcp_api import McpApiClient

USERS = [
    {"userID": 1, "email": "ada@example.org", "nfcID": "04AB"},
    {"userID": 2, "email": "alan@example.org", "nfcID": "04CD"},
]
GROUPS = [{"groupID": 10, "name": "Laser"}, {"groupID": 11, "name": "Lathe"}]
USER_GROUPS = {
    "1": [{"name": "Laser", "enrolled": True}, {"name": "Lathe", "enrolled": False}],
    "2": [],
}


@pytest.fixture(autouse=True)
def keep_ssl_defaults(monkeypatch):
    # The client switches the process-wide HTTPS default; undo it after each test.
    monkeypatch.setattr(ssl, "_create_default_https_context", ssl._create_default_https_context)


@pytest.fixture
def mcp():
    state = {"requests": [], "status": {}}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _reply(self, status, payload, headers=()):
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _record(self):
            length = int(self.headers.get("content-length") or 0)
            state["requests"].append(
                {
                    "method": self.command,
                    "path": self.path,
                    "cookie": self.headers.get("Cookie"),
                    "content_type": self.headers.get("ContentType"),
                    "body": self.rfile.read(length).decode() if length else None,
                }
            )

        def do_POST(self):
            self._record()
            if self.path == "/api/login":
                self._reply(200, {"ok": True}, [("Set-Cookie", "session=abc123")])
            else:
                self._route()

        def do_GET(self):
            self._record()
            self._route()

        def _route(self):
            if self.path in state["status"]:
                status, body = state["status"][self.path]
                self._reply(status, body)
            elif self.path == "/api/users?q":
                self._reply(200, {"users": USERS})
            elif self.path == "/api/groups":
                self._reply(200, {"groups": GROUPS})
            elif self.path.startswith("/api/users/") and self.path.endswith("/groups"):
                self._reply(200, {"groups": USER_GROUPS[self.path.split("/")[3]]})
            else:
                self._reply(200, [1, 2])

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    client = McpApiClient("mcp.example.org")
    client.auth_endpoint = base + "/api/login"
    client.api_endpoint = base + "/api"
    state["client"] = client
    yield state
    server.shutdown()
    server.server_close()


def test_endpoints_are_on_the_given_server():
    client = McpApiClient("mcp.example.org")
    assert client.auth_endpoint == "https://mcp.example.org/api/login"
    assert client.api_endpoint == "https://mcp.example.org/api"
    assert client.session_cookie is None


def test_login_keeps_the_session_cookie_for_later_requests(mcp, capsys):
    client = mcp["client"]
    client.authenticate_with_contact_credentials("ada@example.org", "s3cret")
    login = mcp["requests"][0]
    assert login["method"] == "POST"
    assert login["body"] == "email=ada%40example.org&password=s3cret"
    assert login["content_type"] == "application/x-www-form-urlencoded"
    assert client.session_cookie == "session=abc123"
    assert "AUTH RESPONSE:" in capsys.readouterr().out
    client.get_groups()
    assert mcp["requests"][1]["cookie"] == "session=abc123"


def test_login_failures(monkeypatch, capsys):
    client = McpApiClient("mcp.example.org")

    def fail(error):
        def urlopen(request):
            raise error

        return urlopen

    monkeypatch.setattr(urllib.request, "urlopen", fail(urllib.error.URLError("no route")))
    client.authenticate_with_contact_credentials("a", "b")
    monkeypatch.setattr(urllib.request, "urlopen", fail(OSError(errno.ENETUNREACH, "unreachable")))
    client.authenticate_with_contact_credentials("a", "b")
    assert capsys.readouterr().out == "URLError\nNetwork is unreachable\n"
    monkeypatch.setattr(urllib.request, "urlopen", fail(OSError(errno.EACCES, "denied")))
    with pytest.raises(OSError, match="denied"):
        client.authenticate_with_contact_credentials("a", "b")
    assert client.session_cookie is None


def test_single_key_responses_are_unwrapped(mcp):
    client = mcp["client"]
    assert client.get_users() == USERS
    assert client.get_groups() == GROUPS
    assert client.get_user_groups(1) == USER_GROUPS["1"]
    assert mcp["requests"][-1]["path"] == "/api/users/1/groups"
    assert client.execute_request("/other") == [1, 2]


def test_request_method_follows_the_body(mcp):
    client = mcp["client"]
    client.execute_request("/things", {"name": "x"})
    client.execute_request(client.api_endpoint + "/things", method="GET")
    post, get = mcp["requests"]
    assert (post["method"], post["path"], post["body"]) == ("POST", "/api/things", '{"name": "x"}')
    assert (get["method"], get["body"]) == ("GET", None)
    # Not logged in yet: no Cookie header at all.
    assert get["cookie"] is None


def test_bad_request_raises_with_the_servers_message(mcp):
    mcp["status"]["/api/bad"] = (400, b"missing field")
    with pytest.raises(Exception, match="missing field"):
        mcp["client"].execute_request("/bad")


def test_other_http_errors_are_raised(mcp):
    mcp["status"]["/api/gone"] = (404, b"not here")
    with pytest.raises(urllib.error.HTTPError) as raised:
        mcp["client"].execute_request("/gone")
    assert raised.value.code == 404


def test_make_api_request_reports_errors_and_returns_false(mcp, monkeypatch, capsys):
    client = mcp["client"]
    mcp["status"]["/api/gone"] = (404, b"not here")
    assert client._make_api_request("/gone") is False
    assert client._make_api_request("/other") == [1, 2]

    def unreachable(request):
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(urllib.request, "urlopen", unreachable)
    assert client._make_api_request("/other") is False
    out = capsys.readouterr().out
    assert "Error code:  404" in out
    assert "Reason:  refused" in out


@pytest.mark.parametrize(
    ("lookup", "key", "found", "missing"),
    [("get_user_by_nfc", "04CD", USERS[1], "FFFF"), ("get_user_by_email", "ada@example.org", USERS[0], "x@y")],
)
def test_user_lookups(mcp, lookup, key, found, missing):
    find = getattr(mcp["client"], lookup)
    assert find(key) == found
    assert find(missing) is None


def test_group_membership_needs_enrolment(mcp):
    client = mcp["client"]
    assert client.is_user_in_group(1, 10) is True
    assert client.is_user_in_group(1, 11) is False
    assert client.is_user_in_group(1, 99) is False
    assert client.is_user_in_group(2, 10) is False


def test_check_authorization_by_nfc_tag(mcp):
    client = mcp["client"]
    assert client.check_authorization("04AB", 10) is True
    assert client.check_authorization("04AB", 11) is False
    assert client.check_authorization("FFFF", 10) is False
