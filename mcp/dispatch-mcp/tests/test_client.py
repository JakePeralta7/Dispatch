"""HTTP seam: client construction, request routing and pagination envelopes."""

from __future__ import annotations

import httpx
import pytest
import respx

import dispatch_mcp.server as server
from dispatch_mcp import operations, runtime
from dispatch_mcp.client import (
    DispatchClient,
    json_body,
    pagination_params,
    validate_page,
)
from dispatch_mcp.helpers import _shared
from dispatch_mcp.results import json_value
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response, make_settings

BASE = "https://dispatch.invalid/api/v1"


def _task_read_payload() -> dict:
    """A valid TaskRead body for the default-table write success test."""
    from dispatch_client.models import TaskRead

    return TaskRead(
        assignee=None,
        assignee_id=None,
        assignees=[],
        attachment_count=0,
        board_id=None,
        completed_at=None,
        created_at="2026-01-01T00:00:00Z",
        creator_id=1,
        custom_fields=None,
        description_json=None,
        description_text="",
        due_date=None,
        estimate=None,
        id=1,
        key="DSP-1",
        parent_task_id=None,
        position_key="a",
        priority="none",
        reminder_lead_minutes=None,
        project_id=11,
        start_date=None,
        status={
            "category": "todo",
            "color": None,
            "id": 1,
            "is_default": True,
            "name": "Todo",
            "position_key": "a",
            "wip_limit": None,
        },
        status_id=1,
        subtask_done=0,
        subtask_total=0,
        tag_ids=[],
        task_number=1,
        title="Fix",
        updated_at="2026-01-01T00:00:00Z",
        version=1,
        watching=False,
        workspace_id=7,
    ).model_dump(mode="json")


def make_client(**kwargs) -> DispatchClient:
    kwargs.setdefault("api_token", "secret-token")
    return DispatchClient("https://dispatch.invalid", **kwargs)


def _make_test_ca_pem(tmp_path) -> str:
    import subprocess

    key = tmp_path / "key.pem"
    cert = tmp_path / "ca.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-days",
            "1",
            "-nodes",
            "-subj",
            "/CN=dispatch-test-ca",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return str(cert)


class TestCreateClient:
    def test_create_client_wiring(self, monkeypatch):
        captured: dict[str, object] = {}

        def fake_transport(*, verify=True, limits=None, ca_bundle=None):
            captured["verify"] = verify
            captured["ca_bundle"] = ca_bundle
            return "transport-sentinel"

        class FakeDispatchClient:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        monkeypatch.setattr(server, "create_transport", fake_transport)
        monkeypatch.setattr(server, "DispatchClient", FakeDispatchClient)

        server.create_client(make_settings(ca_bundle="/etc/mcp-gateway/ca-bundle.pem"))

        assert captured["base_url"] == "https://dispatch.invalid/api/v1"
        assert captured["api_token"] == "secret-token"
        assert captured["timeout"] == 30.0
        assert captured["transport"] == "transport-sentinel"
        assert captured["verify"] is True
        assert captured["ca_bundle"] == "/etc/mcp-gateway/ca-bundle.pem"

    def test_create_client_wiring_default_no_ca_bundle(self, monkeypatch):
        """Wires no custom CA bundle by default.

        Behavior: create_client passes ca_bundle=None to create_transport when
        settings omit a CA bundle.
        Failure: a missing/implicit CA bundle would stop being forwarded and the
        default TLS path could not be asserted or could regress silently.
        """
        captured: dict[str, object] = {}

        def fake_transport(*, verify=True, limits=None, ca_bundle=None):
            captured["ca_bundle"] = ca_bundle
            return "transport-sentinel"

        class FakeDispatchClient:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        monkeypatch.setattr(server, "create_transport", fake_transport)
        monkeypatch.setattr(server, "DispatchClient", FakeDispatchClient)

        server.create_client(make_settings())

        assert captured["ca_bundle"] is None

    @pytest.mark.parametrize(
        ("given", "expected"),
        [
            ("https://dispatch.invalid", "https://dispatch.invalid/api/v1"),
            ("https://dispatch.invalid/", "https://dispatch.invalid/api/v1"),
            ("https://dispatch.invalid/api/v1", "https://dispatch.invalid/api/v1"),
            ("https://dispatch.invalid/api/v1/", "https://dispatch.invalid/api/v1"),
        ],
    )
    def test_base_url_normalization(self, given, expected):
        assert DispatchClient(given).base_url == expected

    def test_empty_base_url_raises(self):
        """Rejects an empty base URL.

        Behavior: DispatchClient construction fails when base_url is blank.
        Failure: an empty base URL could produce malformed request URLs.
        """
        with pytest.raises(ValueError, match="base_url"):
            DispatchClient("  ")


class TestCreateTransport:
    def test_default_returns_quoin_transport_without_custom_httpx_transport(self, monkeypatch):
        """Keeps the default transport path unchanged.

        Behavior: create_transport() with no ca_bundle constructs the quoin
        HttpxSyncTransport without injecting a custom httpx transport.
        Failure: the default path would start building a custom SSL/transport
        stack and could change connection behavior for unconfigured deployments.
        """
        captured: dict[str, object] = {}

        class FakeQuoinTransport:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        monkeypatch.setattr(
            "dispatch_mcp.client.dispatch_client.HttpxSyncTransport", FakeQuoinTransport
        )

        from dispatch_mcp.client import create_transport

        transport = create_transport(verify=True)

        assert isinstance(transport, FakeQuoinTransport)
        assert captured == {}

    def test_verify_false_rejected(self):
        """Rejects disabled TLS verification.

        Behavior: create_transport(verify=False) raises ValueError.
        Failure: callers could disable certificate verification and silently
        weaken Dispatch API TLS.
        """
        from dispatch_mcp.client import create_transport

        with pytest.raises(ValueError, match="verify=False is not supported"):
            create_transport(verify=False)

    def test_ca_bundle_builds_verifying_httpx_transport(self, monkeypatch, tmp_path):
        """Builds a verifying transport for an explicit CA bundle.

        Behavior: create_transport(ca_bundle=...) loads the configured PEM into
        an SSLContext (CERT_REQUIRED, hostname checking on) and passes an
        httpx.HTTPTransport using that context with quoin-default pool limits to
        HttpxSyncTransport.
        Failure: the configured gateway CA would be ignored or TLS verification
        would be weakened/broken, causing self-signed private-CA calls to fail or
        trust the wrong settings.
        """
        import ssl

        ca_bundle = _make_test_ca_pem(tmp_path)
        captured: dict[str, object] = {}
        built: dict[str, object] = {}
        real_http_transport = httpx.HTTPTransport

        class FakeQuoinTransport:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        def fake_http_transport(*, verify=None, limits=None, **kwargs):
            built["verify"] = verify
            built["limits"] = limits
            built["kwargs"] = kwargs
            return real_http_transport(verify=verify, limits=limits)

        monkeypatch.setattr(
            "dispatch_mcp.client.dispatch_client.HttpxSyncTransport", FakeQuoinTransport
        )
        monkeypatch.setattr("dispatch_mcp.client.httpx.HTTPTransport", fake_http_transport)

        from dispatch_mcp.client import create_transport

        transport = create_transport(verify=True, ca_bundle=ca_bundle)

        assert isinstance(transport, FakeQuoinTransport)
        assert isinstance(captured["httpx_transport"], real_http_transport)

        context = built["verify"]
        assert isinstance(context, ssl.SSLContext)
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is True
        ca_subjects = {entry["subject"][0][0][1] for entry in context.get_ca_certs()}
        assert "dispatch-test-ca" in ca_subjects

        limits = built["limits"]
        assert isinstance(limits, httpx.Limits)
        assert limits.max_connections == 10
        assert limits.max_keepalive_connections == 5
        assert limits.keepalive_expiry == 30.0

    def test_ca_bundle_missing_path_raises_clear_error(self):
        """Surfaces a missing configured CA bundle path.

        Behavior: create_transport(ca_bundle=<missing>) raises an OS error from
        SSL context loading instead of silently falling back.
        Failure: a bad explicit CA path could be ignored and the client would
        fall back to certifi/default trust unexpectedly.
        """
        from dispatch_mcp.client import create_transport

        # ssl.create_default_context(cafile=...) raises FileNotFoundError for a
        # missing path; the server layer validates earlier with a clearer
        # env-var-named error. This confirms the transport does not silently
        # ignore a bad path.
        with pytest.raises((FileNotFoundError, OSError)):
            create_transport(verify=True, ca_bundle="/nope/missing-ca.pem")


class TestRequest:
    @respx.mock
    def test_request_joins_api_v1_path(self):
        route = respx.get(f"{BASE}/workspaces").respond(json={"items": []})
        result = make_client().request("GET", "workspaces")
        assert route.called
        assert route.calls[0].request.url.path == "/api/v1/workspaces"
        assert result == {"items": []}

    @respx.mock
    def test_request_sends_bearer_header(self):
        route = respx.get(f"{BASE}/workspaces").respond(json={"items": []})
        make_client(api_token="tok-123").request("GET", "/workspaces")
        assert route.calls[0].request.headers["Authorization"] == "Bearer tok-123"

    @respx.mock
    def test_request_forwards_params_and_json(self):
        route = respx.post(f"{BASE}/workspaces").respond(status_code=201, json={"id": 1})
        result = make_client().request(
            "POST",
            "workspaces",
            params={"dry_run": "true"},
            json={"name": "Ops"},
        )
        assert route.called
        assert dict(route.calls[0].request.url.params) == {"dry_run": "true"}
        assert route.calls[0].request.content == b'{"name":"Ops"}'
        assert result == {"id": 1}

    @respx.mock
    def test_empty_body_returns_success_envelope(self):
        respx.delete(f"{BASE}/workspaces/1").respond(status_code=204, text="")
        assert make_client().request("DELETE", "/workspaces/1") == {
            "success": True,
            "status": 204,
        }

    @respx.mock
    def test_write_is_blocked_in_read_only_mode(self):
        route = respx.post(f"{BASE}/workspaces").respond(json={"id": 1})
        runtime.set_read_only(True)
        with pytest.raises(DispatchMcpError) as caught:
            make_client().request("POST", "/workspaces", json={"name": "Ops"})
        assert caught.value.code == "READ_ONLY"
        assert not route.called

    @pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
    @respx.mock
    def test_all_write_methods_blocked_in_read_only_mode(self, method):
        runtime.set_read_only(True)
        with pytest.raises(DispatchMcpError) as caught:
            make_client().request(method, "/workspaces", json={})
        assert caught.value.code == "READ_ONLY"


def problem_body(status: int, **members) -> dict:
    """A canonical RFC 9457 problem+json body for response fixtures."""
    body = {"type": "about:blank", "title": "Problem", "status": status}
    body.update(members)
    return body


class TestErrorMapping:
    @respx.mock
    def test_404_surfaces_dispatch_code_and_message(self):
        respx.get(f"{BASE}/workspaces/9").respond(
            status_code=404,
            json=problem_body(
                404,
                title="Not Found",
                detail="Workspace not found.",
                code="not_found",
                request_id="req-404",
            ),
        )
        with pytest.raises(DispatchMcpError) as caught:
            make_client().request("GET", "/workspaces/9")
        assert caught.value.code == "NOT_FOUND"
        assert "not_found" in str(caught.value)
        assert "Workspace not found." in str(caught.value)

    @respx.mock
    def test_401_maps_to_auth_failed(self):
        respx.get(f"{BASE}/auth/me").respond(
            status_code=401,
            json=problem_body(401, title="Unauthorized", detail="Bad token.", code="unauthorized"),
        )
        with pytest.raises(DispatchMcpError) as caught:
            make_client().request("GET", "/auth/me")
        assert caught.value.code == "AUTH_FAILED"

    @respx.mock
    def test_403_maps_to_forbidden(self):
        respx.get(f"{BASE}/workspaces/1").respond(
            status_code=403,
            json=problem_body(
                403,
                title="Forbidden",
                detail="You do not have permission.",
                code="forbidden",
            ),
        )
        with pytest.raises(DispatchMcpError) as caught:
            make_client().request("GET", "/workspaces/1")
        assert caught.value.code == "FORBIDDEN"

    @respx.mock
    def test_409_maps_to_conflict(self):
        respx.post(f"{BASE}/workspaces").respond(
            status_code=409,
            json=problem_body(409, detail="Slug in use.", code="slug_taken"),
        )
        with pytest.raises(DispatchMcpError) as caught:
            make_client().request("POST", "/workspaces", json={"name": "x"})
        assert caught.value.code == "CONFLICT"
        assert "slug_taken" in str(caught.value)
        assert "Slug in use." in str(caught.value)

    @respx.mock
    def test_422_maps_to_invalid_input_with_fields(self):
        respx.post(f"{BASE}/workspaces").respond(
            status_code=422,
            json=problem_body(
                422,
                title="Unprocessable Entity",
                detail="Request validation failed.",
                code="validation_error",
                errors=[
                    {"field": "name", "code": "missing", "detail": "Field required"},
                    {"field": "name", "code": "invalid", "detail": "Field required"},
                ],
            ),
        )
        with pytest.raises(DispatchMcpError) as caught:
            make_client().request("POST", "/workspaces", json={})
        assert caught.value.code == "INVALID_INPUT"
        assert "validation_error" in str(caught.value)
        assert "Request validation failed." in str(caught.value)
        assert "name" in str(caught.value)
        assert "Field required" in str(caught.value)

    @respx.mock
    def test_429_and_500_codes(self):
        respx.get(f"{BASE}/a").respond(
            status_code=429, json=problem_body(429, detail="slow down", code="x")
        )
        respx.get(f"{BASE}/b").respond(
            status_code=500, json=problem_body(500, detail="boom", code="y")
        )
        with pytest.raises(DispatchMcpError) as slow:
            make_client().request("GET", "/a")
        assert slow.value.code == "RATE_LIMITED"
        assert "slow down" in str(slow.value)
        with pytest.raises(DispatchMcpError) as boom:
            make_client().request("GET", "/b")
        assert boom.value.code == "HTTP_ERROR"
        assert "boom" in str(boom.value)

    @respx.mock
    def test_legacy_message_and_fields_are_not_used(self):
        respx.get(f"{BASE}/workspaces/9").respond(
            status_code=404,
            json={
                "code": "not_found",
                "message": "Legacy workspace missing.",
                "fields": {"name": ["Legacy required"]},
            },
        )
        with pytest.raises(DispatchMcpError) as caught:
            make_client().request("GET", "/workspaces/9")
        assert caught.value.code == "NOT_FOUND"
        assert "not_found" in str(caught.value)
        assert "HTTP 404" in str(caught.value)
        assert "Legacy workspace missing." not in str(caught.value)
        assert "Legacy required" not in str(caught.value)

    @respx.mock
    def test_canonical_members_win_over_legacy_ones(self):
        respx.post(f"{BASE}/workspaces").respond(
            status_code=422,
            json=problem_body(
                422,
                detail="Canonical detail.",
                code="validation_error",
                errors=[{"field": "name", "code": "missing", "detail": "Canonical field error."}],
                message="Legacy message.",
                fields={"legacy": ["Legacy field error."]},
            ),
        )
        with pytest.raises(DispatchMcpError) as caught:
            make_client().request("POST", "/workspaces", json={})
        assert caught.value.code == "INVALID_INPUT"
        assert "Canonical detail." in str(caught.value)
        assert "Canonical field error." in str(caught.value)
        assert "Legacy message." not in str(caught.value)
        assert "Legacy field error." not in str(caught.value)

    @respx.mock
    def test_title_supplies_the_message_when_detail_is_absent(self):
        respx.get(f"{BASE}/workspaces/9").respond(
            status_code=404,
            json={"code": "not_found", "title": "Not Found"},
        )
        with pytest.raises(DispatchMcpError) as caught:
            make_client().request("GET", "/workspaces/9")
        assert "Not Found" in str(caught.value)

    @respx.mock
    def test_non_json_error_body_falls_back_to_text(self):
        respx.get(f"{BASE}/workspaces").respond(status_code=404, text="missing thing")
        with pytest.raises(DispatchMcpError) as caught:
            make_client().request("GET", "/workspaces")
        assert caught.value.code == "NOT_FOUND"
        assert "missing thing" in str(caught.value)

    def test_error_message_echoing_configured_token_is_redacted(self):
        token = "echoed-secret-token-0123456789"
        body = problem_body(
            404,
            detail=f"bad token {token} for workspace",
            code="not_found",
            errors=[{"field": "token", "code": "invalid", "detail": f"rejected {token}"}],
        )
        from dispatch_client.testing import FakeTransport, make_response

        client = DispatchClient(
            "https://dispatch.invalid",
            api_token=token,
            transport=FakeTransport([make_response(404, body)]),
        )
        with pytest.raises(DispatchMcpError) as caught:
            client.request("GET", "/workspaces")
        assert caught.value.code == "NOT_FOUND"
        assert token not in str(caught.value)
        assert token not in caught.value.message
        assert "not_found" in str(caught.value)
        assert "bad token" in str(caught.value)
        assert "[REDACTED]" in str(caught.value)

    def test_raw_text_error_echoing_configured_token_is_redacted(self):
        token = "echoed-raw-token-9876543210"
        text = f"missing thing for {token}"
        from dispatch_client.testing import FakeTransport
        from dispatch_client.transport import RawResponse

        client = DispatchClient(
            "https://dispatch.invalid",
            api_token=token,
            transport=FakeTransport(
                [RawResponse(404, {"content-type": "text/plain"}, text.encode(), None)]
            ),
        )
        with pytest.raises(DispatchMcpError) as caught:
            client.request("GET", "/workspaces")
        assert caught.value.code == "NOT_FOUND"
        assert token not in str(caught.value)
        assert "missing thing" in str(caught.value)
        assert "[REDACTED]" in str(caught.value)


class TestListPage:
    @respx.mock
    def test_items_envelope_is_unwrapped_with_probe_row(self):
        route = respx.get(f"{BASE}/workspaces").respond(
            json={"items": [{"id": 1}, {"id": 2}, {"id": 3}]}
        )
        result = make_client().list_page("GET", "/workspaces", page=1, limit=2)

        assert route.calls[0].request.url.params["limit"] == "3"
        assert route.calls[0].request.url.params["page"] == "1"
        assert result["items"] == [{"id": 1}, {"id": 2}]
        assert result["returned_count"] == 2
        assert result["has_more"] is True
        assert result["next_page"] == 2
        assert result["total_count"] is None
        assert result["query_id"]

    @respx.mock
    def test_items_envelope_without_more_rows(self):
        respx.get(f"{BASE}/workspaces").respond(json={"items": [{"id": 1}]})
        result = make_client().list_page("GET", "/workspaces", page=1, limit=50)
        assert result["items"] == [{"id": 1}]
        assert result["has_more"] is False
        assert result["next_page"] is None
        assert result["total_count"] is None

    @respx.mock
    def test_bare_array_body_is_unwrapped(self):
        respx.get(f"{BASE}/workspaces").respond(json=[{"id": 1}])
        result = make_client().list_page("GET", "/workspaces")
        assert result["items"] == [{"id": 1}]

    @respx.mock
    def test_header_total_count_wins(self):
        respx.get(f"{BASE}/workspaces").respond(
            json={"items": [{"id": 1}]}, headers={"x-total-count": "7"}
        )
        result = make_client().list_page("GET", "/workspaces")
        assert result["total_count"] == 7

    @respx.mock
    def test_body_total_count_fallback(self):
        respx.get(f"{BASE}/workspaces").respond(json={"items": [{"id": 1}], "total_count": 9})
        result = make_client().list_page("GET", "/workspaces")
        assert result["total_count"] == 9

    @respx.mock
    def test_list_page_rejects_bad_page_before_request(self):
        route = respx.get(f"{BASE}/workspaces").respond(json={"items": []})
        with pytest.raises(ValueError, match="page"):
            make_client().list_page("GET", "/workspaces", page=0)
        assert not route.called

    def test_limit_is_clamped_to_max_rows(self):
        runtime.set_max_rows(2)
        page, limit = validate_page(1, 50)
        assert (page, limit) == (1, 2)


class TestValidation:
    @pytest.mark.parametrize("page,limit", [(0, 10), (-1, 10), (1, 0), (1, -5)])
    def test_out_of_range_raises(self, page, limit):
        with pytest.raises(ValueError):
            validate_page(page, limit)

    @pytest.mark.parametrize("page,limit", [(True, 10), (1, True), (1.5, 10), (1, "10")])
    def test_non_int_raises(self, page, limit):
        with pytest.raises(ValueError):
            validate_page(page, limit)


class TestJsonBody:
    def test_empty_body_becomes_success(self):
        assert json_body(
            httpx.Response(204, content=b"", request=httpx.Request("GET", "https://x"))
        ) == {"success": True, "status": 204}

    def test_object_body_passes_through(self):
        response = httpx.Response(200, json={"id": 1}, request=httpx.Request("GET", "https://x"))
        assert json_body(response) == {"id": 1}

    def test_list_body_is_wrapped(self):
        response = httpx.Response(200, json=[1, 2], request=httpx.Request("GET", "https://x"))
        assert json_body(response) == {"items": [1, 2], "status": 200}


class TestPaginationParams:
    def test_empty(self):
        assert pagination_params() == {}

    def test_page(self):
        assert pagination_params(page=2) == {"page": 2}

    def test_limit_clamped(self):
        runtime.set_max_rows(100)
        assert pagination_params(limit=500)["limit"] == 100

    def test_page_below_one_raises(self):
        with pytest.raises(ValueError, match=r"page: must be >= 1 \(got 0\)"):
            pagination_params(page=0)

    def test_limit_below_one_raises(self):
        with pytest.raises(ValueError, match=r"limit: must be >= 1 \(got 0\)"):
            pagination_params(limit=0)


class TestExecute:
    """Operation execution through the facade (both backends)."""

    @respx.mock
    def test_execute_returns_status_and_payload(self):
        route = respx.get(f"{BASE}/workspaces").respond(json={"items": [{"id": 1}]})
        result = make_client().execute(operations.Operations.WORKSPACES_LIST)
        assert route.called
        assert result.status == 200
        assert json_value(result.data) == {"items": [{"id": 1}]}

    @respx.mock
    def test_execute_write_uses_compact_json_body(self):
        route = respx.post(f"{BASE}/workspaces").respond(status_code=201, json={"id": 1})
        make_client().execute(operations.Operations.WORKSPACES_CREATE, body={"name": "Ops"})
        assert route.calls[0].request.content == b'{"name":"Ops"}'

    @respx.mock
    def test_default_table_write_sends_mapping_body_before_any_response_error(self):
        # tasks.create is a default-table operation with request_model=TaskCreate.
        # dispatch-client never validates request models, but if that ever
        # changed, the bytes body produced by _dispatch_body could be rejected
        # before the transport. route.called proves the request left the client.
        route = respx.post(f"{BASE}/projects/11/tasks").respond(
            422,
            json=problem_body(422, detail="Request validation failed.", code="validation_error"),
        )
        with pytest.raises(DispatchMcpError) as caught:
            make_client().execute(
                operations.Operations.TASKS_CREATE,
                path_params={"project_id": 11},
                body={"title": "Fix"},
            )
        assert caught.value.code == "INVALID_INPUT"
        assert route.called
        assert route.calls[0].request.content == b'{"title":"Fix"}'

    @respx.mock
    def test_default_table_write_succeeds_with_mapping_body(self):
        route = respx.post(f"{BASE}/projects/11/tasks").respond(201, json=_task_read_payload())
        result = make_client().execute(
            operations.Operations.TASKS_CREATE,
            path_params={"project_id": 11},
            body={"title": "Fix"},
        )
        assert route.called
        assert route.calls[0].request.content == b'{"title":"Fix"}'
        assert result.status == 201
        assert json_value(result.data)["title"] == "Fix"

    def test_execute_write_is_blocked_in_read_only_mode(self):
        runtime.set_read_only(True)
        client = make_client()
        with pytest.raises(DispatchMcpError) as caught:
            client.execute(operations.Operations.WORKSPACES_CREATE, body={"name": "Ops"})
        assert caught.value.code == "READ_ONLY"

    def test_operation_registry_is_valid(self):
        registry = operations.build_registry()
        registry.validate()
        assert operations.Operations.TASKS_GET in registry.ids()
        assert operations.Operations.WORKSPACES_LIST in registry.ids()

    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1:8080",
            "http://dispatch:8000",
            "http://host.docker.internal:8000",
            "http://10.1.2.3:8000",
            "https://dispatch.example.com",
        ],
    )
    def test_operator_configured_urls_are_accepted(self, url):
        # The configured URL is the trust boundary: private DNS names, compose
        # service names and private literals must work, and the URL guard still
        # pins requests to this origin.
        client = DispatchClient(url, api_token="secret-token")
        try:
            assert client.base_url == f"{url}/api/v1"
        finally:
            client.close()

    def test_consumer_plugins_include_the_read_only_guard(self):
        from dispatch_mcp.plugins import consumer_plugins

        assert [plugin.id for plugin in consumer_plugins()] == [
            "multipart_content_type",
            "read_only_guard",
        ]

    def test_multipart_body_keeps_its_content_type_and_boundary(self):
        from dispatch_client.testing import FakeTransport
        from dispatch_client.testing import make_response as client_response

        from dispatch_mcp.multipart import FilePart, encode_multipart

        transport = FakeTransport([client_response(200, {"dry_run": True, "valid": True})])
        client = make_client(transport=transport)
        body = encode_multipart(
            {"workspace_id": "7"},
            [FilePart("file", "export.json", b"{}", "application/json")],
            boundary="test-boundary",
        )
        client.execute(operations.Operations.PROJECTS_IMPORT, body=body)
        request = transport.requests[0]
        assert request.headers["Content-Type"] == "multipart/form-data; boundary=test-boundary"
        assert request.content == body
        assert request.method == "POST"
        assert request.url == f"{BASE}/projects/import"

    def test_closing_only_multipart_body_gets_the_real_boundary(self):
        from dispatch_client.testing import FakeTransport
        from dispatch_client.testing import make_response as client_response

        transport = FakeTransport([client_response(200, {"dry_run": True, "valid": True})])
        client = make_client(transport=transport)
        body = b"--empty--\r\n"
        client.execute(operations.Operations.PROJECTS_IMPORT, body=body)
        request = transport.requests[0]
        assert request.headers["Content-Type"] == "multipart/form-data; boundary=empty"
        assert request.content == body

    def test_non_multipart_bytes_body_keeps_the_default_content_type(self):
        from dispatch_client.testing import FakeTransport
        from dispatch_client.testing import make_response as client_response

        transport = FakeTransport([client_response(200, {"dry_run": True, "valid": True})])
        client = make_client(transport=transport)
        body = b"--not-a-multipart-body\r\nbinary\x00payload"
        client.execute(operations.Operations.PROJECTS_IMPORT, body=body)
        request = transport.requests[0]
        assert request.headers["Content-Type"] == "application/json"
        assert request.content == body

    def test_json_body_keeps_application_json_with_the_multipart_plugin(self):
        from dispatch_client.testing import FakeTransport
        from dispatch_client.testing import make_response as client_response

        transport = FakeTransport([client_response(201, {"id": 1})])
        client = make_client(transport=transport)
        client.execute(operations.Operations.WORKSPACES_CREATE, body={"name": "Ops"})
        request = transport.requests[0]
        assert request.headers["Content-Type"] == "application/json"
        assert request.content == b'{"name":"Ops"}'

    def test_multipart_import_is_blocked_in_read_only_mode(self):
        from dispatch_client.testing import FakeTransport

        from dispatch_mcp.multipart import encode_multipart

        transport = FakeTransport([])
        client = make_client(transport=transport)
        runtime.set_read_only(True)
        with pytest.raises(DispatchMcpError) as caught:
            client.execute(
                operations.Operations.PROJECTS_IMPORT,
                body=encode_multipart({"workspace_id": "7"}, boundary="b"),
            )
        assert caught.value.code == "READ_ONLY"
        assert transport.requests == []


class TestSharedWrappers:
    def test_paged_records_probe_params(self):
        client = FakeClient([make_response({"items": [{"id": 1}, {"id": 2}]})])
        result = _shared.paged(client, "GET", "/workspaces", page=1, limit=1)
        assert result["items"] == [{"id": 1}]
        assert result["has_more"] is True
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/workspaces")
        assert call.params == {"page": 1, "limit": 2}

    def test_one_returns_object(self):
        client = FakeClient([make_response({"id": 3})])
        assert _shared.one(client, "GET", "/workspaces/3") == {"id": 3}
        assert client.calls[0].path == "/workspaces/3"

    def test_one_rejects_non_object(self):
        client = FakeClient([make_response([1, 2])])
        with pytest.raises(ValueError, match="expected a JSON object"):
            _shared.one(client, "GET", "/workspaces/3")

    def test_write_returns_payload_and_records_body(self):
        client = FakeClient([make_response({"id": 9}, status=201)])
        result = _shared.write(client, "POST", "/workspaces", json={"name": "Ops"})
        assert result == {"id": 9}
        assert client.calls[0].json == {"name": "Ops"}

    def test_deleted_and_success_envelopes(self):
        client = FakeClient(
            [
                make_response(None, status=204, text=""),
                make_response(None, status=204, text=""),
            ]
        )
        assert _shared.deleted(client, "DELETE", "/workspaces/1") == {
            "deleted": True,
            "status": 204,
        }
        assert _shared.success(client, "POST", "/projects/1/archive", json={}) == {
            "success": True,
            "status": 204,
        }

    def test_fake_client_error_translation(self):
        client = FakeClient(
            [
                make_response(
                    problem_body(404, detail="Workspace not found.", code="not_found"),
                    status=404,
                )
            ]
        )
        with pytest.raises(DispatchMcpError) as caught:
            _shared.one(client, "GET", "/workspaces/9")
        assert caught.value.code == "NOT_FOUND"
