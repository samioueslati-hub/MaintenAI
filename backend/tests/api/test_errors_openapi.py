"""Uniform error format and OpenAPI completeness."""

from __future__ import annotations

from tests.api.conftest import API


def _assert_problem(response, status: int, code: str) -> dict:
    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["status"] == status and body["code"] == code
    assert {"type", "title", "detail"} <= set(body)
    return body


def test_unknown_route(client):
    _assert_problem(client.get(f"{API}/does-not-exist"), 404, "not_found")


def test_method_not_allowed(client):
    _assert_problem(client.get(f"{API}/auth/login"), 405, "method_not_allowed")


def test_malformed_json(client):
    response = client.post(f"{API}/auth/login", content=b"{not json",
                           headers={"Content-Type": "application/json"})
    _assert_problem(response, 422, "validation_error")


def test_validation_errors_are_listed(client):
    body = _assert_problem(client.post(f"{API}/auth/login", json={}), 422, "validation_error")
    assert {tuple(e["loc"]) for e in body["errors"]} >= {("body", "email"), ("body", "password")}


def test_openapi_documents_every_endpoint(api_app):
    spec = api_app.openapi()
    operations = [(path, method, op) for path, ops in spec["paths"].items() for method, op in ops.items()]
    assert len(operations) == 109
    for path, method, op in operations:
        assert op.get("summary"), f"{method} {path} lacks a summary"
        assert op.get("tags"), f"{method} {path} lacks tags"
        error_codes = {c for c in op["responses"] if c.startswith(("4", "5"))}
        assert error_codes, f"{method} {path} documents no error responses"
        for code in error_codes - {"422"}:
            assert "application/problem+json" in op["responses"][code]["content"], (method, path, code)
    assert spec["components"]["securitySchemes"]["AccessToken"]["scheme"] == "bearer"
    me = spec["paths"][f"{API}/me"]["get"]
    assert me["security"] == [{"AccessToken": []}]
    login = spec["paths"][f"{API}/auth/login"]["post"]
    assert "security" not in login
