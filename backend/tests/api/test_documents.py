"""Equipment documents: upload validation, storage, download safety, deletion, rollback."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.deps import get_session_factory
from app.core.storage import LocalStorage, StorageError, get_storage, new_document_key
from tests.api.conftest import API, BASE_URL, csrf_headers, make_equipment

PDF = b"%PDF-1.7\n" + b"0" * 2048
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 128


def _upload(org, actor, equipment_id, name="manual.pdf", content=PDF, document_type="manual",
            content_type="application/pdf"):
    return actor.client.post(org.url(f"/equipment/{equipment_id}/documents"), headers=actor.headers,
                             files={"file": (name, content, content_type)}, data={"document_type": document_type})


def _stored_files(storage: LocalStorage) -> list:
    return [p for p in storage.root.rglob("*") if p.is_file()] if storage.root.exists() else []


def test_upload_list_download_delete(org, isolated_storage, superuser_engine):
    equipment = make_equipment(org)
    uploaded = _upload(org, org.manager, equipment["id"], name="Notice d'utilisation é.pdf")
    assert uploaded.status_code == 201, uploaded.text
    doc = uploaded.json()
    assert doc["content_type"] == "application/pdf" and doc["size_bytes"] == len(PDF)
    assert doc["document_type"] == "manual" and doc["file_name"] == "Notice d'utilisation é.pdf"
    assert doc["uploaded_by_membership_id"] == org.manager.membership_id
    assert "storage_key" not in uploaded.text
    assert len(_stored_files(isolated_storage)) == 1

    listed = org.viewer.client.get(org.url(f"/equipment/{equipment['id']}/documents"), headers=org.viewer.headers)
    assert [d["id"] for d in listed.json()] == [doc["id"]]
    detail = org.viewer.client.get(org.url(f"/equipment/{equipment['id']}"), headers=org.viewer.headers).json()
    assert detail["document_count"] == 1

    content_url = org.url(f"/equipment/{equipment['id']}/documents/{doc['id']}/content")
    downloaded = org.technician.client.get(content_url, headers=org.technician.headers)
    assert downloaded.status_code == 200 and downloaded.content == PDF
    assert downloaded.headers["content-type"] == "application/pdf"
    disposition = downloaded.headers["content-disposition"]
    assert disposition.startswith("attachment;") and "filename*=UTF-8''Notice%20d%27utilisation%20%C3%A9.pdf" in disposition
    assert "sandbox" in downloaded.headers["content-security-policy"]
    assert downloaded.headers["x-content-type-options"] == "nosniff"

    deleted = org.admin.client.delete(org.url(f"/equipment/{equipment['id']}/documents/{doc['id']}"),
                                      headers=org.admin.headers)
    assert deleted.status_code == 204
    assert _stored_files(isolated_storage) == []  # removed after commit
    assert org.admin.client.get(content_url, headers=org.admin.headers).status_code == 404
    with superuser_engine.connect() as conn:
        actions = conn.execute(text("SELECT action FROM audit_logs WHERE entity_id = :i ORDER BY created_at"),
                               {"i": doc["id"]}).scalars().all()
    assert actions == ["equipment_document.uploaded", "equipment_document.deleted"]


@pytest.mark.parametrize(
    ("name", "content", "code"),
    [
        ("drawing.svg", b"<svg onload=alert(1)>", "unsupported_file_type"),
        ("page.html", b"<script>alert(1)</script>", "unsupported_file_type"),
        ("tool.exe", b"MZ\x90\x00", "unsupported_file_type"),
        ("noextension", PDF, "unsupported_file_type"),
        ("fake.pdf", b"<html>not a pdf</html>", "unsupported_file_type"),
        ("fake.png", PDF, "unsupported_file_type"),
        ("binary.txt", b"abc\x00def", "unsupported_file_type"),
        ("empty.pdf", b"", "empty_file"),
    ],
)
def test_rejected_uploads(org, isolated_storage, name, content, code):
    equipment = make_equipment(org)
    response = _upload(org, org.admin, equipment["id"], name=name, content=content, content_type="application/pdf")
    assert response.status_code in (415, 422)
    assert response.json()["code"] == code
    assert _stored_files(isolated_storage) == []


def test_content_type_comes_from_the_server(org):
    equipment = make_equipment(org)
    response = _upload(org, org.admin, equipment["id"], name="photo.png", content=PNG, document_type="photo",
                       content_type="text/html")
    assert response.status_code == 201 and response.json()["content_type"] == "image/png"


def test_path_components_are_stripped_from_names(org, isolated_storage):
    equipment = make_equipment(org)
    response = _upload(org, org.admin, equipment["id"], name=r"..\..\windows\evil.pdf")
    assert response.status_code == 201
    assert response.json()["file_name"] == "evil.pdf"
    assert all(isolated_storage.root in p.parents for p in _stored_files(isolated_storage))


def test_size_limit(org, isolated_storage, settings, monkeypatch):
    monkeypatch.setattr(settings, "document_max_bytes", 1024)
    equipment = make_equipment(org)
    response = _upload(org, org.admin, equipment["id"], content=PDF)  # 2 KiB
    assert response.status_code == 413 and response.json()["code"] == "file_too_large"
    assert _stored_files(isolated_storage) == []


def test_invalid_document_type(org):
    equipment = make_equipment(org)
    assert _upload(org, org.admin, equipment["id"], document_type="secret").status_code == 422


def test_archived_equipment_rejects_uploads(org):
    equipment = make_equipment(org)
    org.admin.client.post(org.url(f"/equipment/{equipment['id']}/archive"), headers=org.admin.headers)
    response = _upload(org, org.admin, equipment["id"])
    assert response.status_code == 409 and response.json()["code"] == "equipment_archived"


def test_rename_and_reclassify(org):
    equipment = make_equipment(org)
    doc = _upload(org, org.admin, equipment["id"]).json()
    url = org.url(f"/equipment/{equipment['id']}/documents/{doc['id']}")
    response = org.admin.client.patch(url, headers=org.admin.headers,
                                      json={"file_name": "a/b/Fiche.pdf", "document_type": "datasheet"})
    assert response.status_code == 200
    assert response.json()["file_name"] == "Fiche.pdf" and response.json()["document_type"] == "datasheet"
    assert org.admin.client.patch(url, headers=org.admin.headers, json={}).status_code == 422


@pytest.mark.parametrize("who", ["technician", "viewer"])
def test_readers_cannot_modify_documents(org, who):
    actor = getattr(org, who)
    equipment = make_equipment(org)
    doc = _upload(org, org.admin, equipment["id"]).json()
    url = org.url(f"/equipment/{equipment['id']}/documents/{doc['id']}")
    assert _upload(org, actor, equipment["id"]).status_code == 403
    assert actor.client.patch(url, headers=actor.headers, json={"document_type": "other"}).status_code == 403
    assert actor.client.delete(url, headers=actor.headers).status_code == 403


def test_documents_are_tenant_isolated(org, other_org):
    mine = make_equipment(org)
    theirs = make_equipment(other_org)
    their_doc = _upload(other_org, other_org.admin, theirs["id"]).json()
    # Their document id under my equipment, and their equipment id under my company.
    for url in (org.url(f"/equipment/{mine['id']}/documents/{their_doc['id']}/content"),
                org.url(f"/equipment/{theirs['id']}/documents/{their_doc['id']}/content")):
        assert org.admin.client.get(url, headers=org.admin.headers).status_code == 404
    response = org.admin.client.delete(org.url(f"/equipment/{mine['id']}/documents/{their_doc['id']}"),
                                       headers=org.admin.headers)
    assert response.status_code == 404
    assert other_org.admin.client.get(
        other_org.url(f"/equipment/{theirs['id']}/documents/{their_doc['id']}/content"),
        headers=other_org.admin.headers).status_code == 200


def test_document_under_wrong_equipment_is_404(org):
    a, b = make_equipment(org), make_equipment(org)
    doc = _upload(org, org.admin, a["id"]).json()
    response = org.admin.client.get(org.url(f"/equipment/{b['id']}/documents/{doc['id']}/content"),
                                    headers=org.admin.headers)
    assert response.status_code == 404 and response.json()["code"] == "document_not_found"


def test_missing_file_is_reported(org, isolated_storage):
    equipment = make_equipment(org)
    doc = _upload(org, org.admin, equipment["id"]).json()
    for path in _stored_files(isolated_storage):
        path.unlink()
    response = org.admin.client.get(org.url(f"/equipment/{equipment['id']}/documents/{doc['id']}/content"),
                                    headers=org.admin.headers)
    assert response.status_code == 404 and response.json()["code"] == "document_file_missing"


def test_commit_failure_removes_the_uploaded_file(org, isolated_storage):
    """Bytes are written before the metadata commits; a failed commit must not leave them."""
    from app.main import create_app
    from tests.api.test_transactions import _factory_failing_on_commit

    from app.db.session import TENANT_INFO_KEY

    app = create_app()
    app.dependency_overrides[get_storage] = lambda: isolated_storage
    app.dependency_overrides[get_session_factory] = lambda: _factory_failing_on_commit(
        lambda s: TENANT_INFO_KEY in s.info)
    equipment = make_equipment(org)
    with TestClient(app, base_url=BASE_URL, raise_server_exceptions=False) as c:
        response = c.post(org.url(f"/equipment/{equipment['id']}/documents"), headers=org.admin.headers,
                          files={"file": ("m.pdf", PDF, "application/pdf")}, data={"document_type": "manual"})
    assert response.status_code == 500
    assert _stored_files(isolated_storage) == []
    listed = org.admin.client.get(org.url(f"/equipment/{equipment['id']}/documents"), headers=org.admin.headers)
    assert listed.json() == []


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("../../etc/passwd", "passwd"), (r"C:\x\a.pdf", "a.pdf"), ("bad\x07\x00name.pdf", "badname.pdf"),
     ("...", "document"), ("", "document"), (None, "document"), ("x" * 300 + ".pdf", "x" * 255)],
)
def test_safe_file_name(raw, expected):
    from app.core.file_types import safe_file_name

    assert safe_file_name(raw) == expected


# ------------------------------------------------------------------------ storage backend


def test_storage_rejects_keys_outside_its_root(tmp_path):
    storage = LocalStorage(tmp_path)
    for key in ("../escape", "a/b/c", "/abs/path", f"{uuid.uuid4()}/{uuid.uuid4()}/../../x" + "a" * 32):
        with pytest.raises(StorageError):
            storage.delete(key)
        with pytest.raises(StorageError):
            storage.open(key)
    key = new_document_key(uuid.uuid4(), uuid.uuid4())
    import io

    assert storage.put(key, io.BytesIO(b"rest"), max_bytes=100, head=b"head-") == 9
    assert b"".join(storage.open(key)) == b"head-rest"


# ------------------------------------------------------------------------ hardening (2.3 review)


@pytest.fixture
def multipart_spy(monkeypatch):
    """Records how many multipart bodies the app actually parsed."""
    import starlette.formparsers as formparsers

    calls = []
    original = formparsers.MultiPartParser.parse

    async def parse(self):
        calls.append(1)
        return await original(self)

    monkeypatch.setattr(formparsers.MultiPartParser, "parse", parse)
    return calls


@pytest.mark.parametrize(("headers", "code"), [({}, "not_authenticated"),
                                                ({"Authorization": "Bearer not-a-jwt"}, "invalid_session"),
                                                ({"Authorization": "Basic abc"}, "not_authenticated")])
def test_anonymous_uploads_are_refused_before_the_body_is_read(client, multipart_spy, isolated_storage,
                                                               headers, code):
    url = f"{API}/companies/{uuid.uuid4()}/equipment/{uuid.uuid4()}/documents"
    big = b"%PDF-" + b"0" * (2 * 1024 * 1024)  # above the JSON limit, below the upload limit
    response = client.post(url, headers=headers, files={"file": ("m.pdf", big, "application/pdf")})
    assert response.status_code == 401 and response.json()["code"] == code
    assert response.headers["content-type"].startswith("application/problem+json")
    assert multipart_spy == []  # the body was never parsed
    assert _stored_files(isolated_storage) == []


def test_oversized_upload_body_is_cut_off(org, isolated_storage, settings):
    from app.api.v1.routes.equipment import UPLOAD_MAX_BODY

    equipment = make_equipment(org)
    content = b"%PDF-" + b"0" * UPLOAD_MAX_BODY
    response = _upload(org, org.admin, equipment["id"], content=content)
    assert response.status_code == 413 and response.json()["code"] == "request_too_large"
    assert _stored_files(isolated_storage) == []


def test_json_bodies_are_limited(org, settings):
    response = org.admin.client.post(org.url("/equipment"), headers=org.admin.headers,
                                     json={"asset_code": "BIG-1", "name": "x", "description": "x" * 2_000_000})
    assert response.status_code == 413 and response.json()["code"] == "request_too_large"


def test_chunked_bodies_are_counted(org):
    """No Content-Length: the limit is enforced on the bytes actually received."""
    def chunks():
        yield b'{"asset_code": "CH-1", "name": "x", "description": "'
        for _ in range(40):
            yield b"x" * 64 * 1024
        yield b'"}'

    response = org.admin.client.post(org.url("/equipment"), content=chunks(),
                                     headers={**org.admin.headers, "Content-Type": "application/json"})
    assert response.status_code == 413 and response.json()["code"] == "request_too_large"
    assert response.headers["content-type"].startswith("application/problem+json")


def test_only_one_file_per_upload(org, isolated_storage):
    equipment = make_equipment(org)
    response = org.admin.client.post(
        org.url(f"/equipment/{equipment['id']}/documents"), headers=org.admin.headers,
        files=[("file", ("a.pdf", PDF, "application/pdf")), ("file", ("b.pdf", PDF, "application/pdf"))],
        data={"document_type": "manual"})
    assert response.status_code == 400
    assert _stored_files(isolated_storage) == []


@pytest.mark.parametrize(("original", "content", "renamed", "status"), [
    ("notes.txt", b"<script>alert(1)</script>", "notes.html", 422),
    ("notes.txt", b"plain text", "notes.exe", 422),
    ("manual.pdf", PDF, "manual", 422),
    ("manual.pdf", PDF, "manual.txt", 422),
    ("photo.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 64, "photo.JPEG", 200),
    ("manual.pdf", PDF, "Manuel constructeur.PDF", 200),
])
def test_rename_cannot_change_the_file_type(org, original, content, renamed, status):
    equipment = make_equipment(org)
    doc = _upload(org, org.admin, equipment["id"], name=original, content=content).json()
    url = org.url(f"/equipment/{equipment['id']}/documents/{doc['id']}")
    response = org.admin.client.patch(url, headers=org.admin.headers, json={"file_name": renamed})
    assert response.status_code == status, response.text
    if status == 422:
        assert response.json()["code"] == "file_extension_change"
        current = org.admin.client.get(org.url(f"/equipment/{equipment['id']}/documents"),
                                       headers=org.admin.headers).json()
        assert current[0]["file_name"] == original


def test_revoked_login_cannot_upload_or_download(org, isolated_storage):
    equipment = make_equipment(org)
    doc = _upload(org, org.admin, equipment["id"]).json()
    content_url = org.url(f"/equipment/{equipment['id']}/documents/{doc['id']}/content")
    manager = org.manager
    logout = manager.client.post(f"{API}/auth/logout", headers={**csrf_headers(manager.client), **manager.headers})
    assert logout.status_code == 204
    # The token is still signed and unexpired (passes the upload gate) but its session is gone.
    response = _upload(org, manager, equipment["id"])
    assert response.status_code == 401 and response.json()["code"] == "invalid_session"
    response = manager.client.get(content_url, headers=manager.headers)
    assert response.status_code == 401 and response.json()["code"] == "invalid_session"
    assert len(_stored_files(isolated_storage)) == 1


class _ArchivingStorage(LocalStorage):
    """Archives the equipment from another connection while the upload is being written.
    That UPDATE needs the equipment row lock, so it would time out if the upload held it."""

    def __init__(self, root, engine, equipment_id):
        super().__init__(root)
        self.engine, self.equipment_id = engine, equipment_id

    def put(self, key, source, *, max_bytes, head=b""):
        size = super().put(key, source, max_bytes=max_bytes, head=head)
        with self.engine.begin() as conn:
            conn.execute(text("SET LOCAL lock_timeout = '3s'"))
            conn.execute(text("UPDATE equipment SET archived_at = now() WHERE id = :i"), {"i": self.equipment_id})
        return size


def test_upload_does_not_lock_the_equipment_while_writing(org, api_app, tmp_path, superuser_engine):
    equipment = make_equipment(org)
    storage = _ArchivingStorage(tmp_path / "slow", superuser_engine, equipment["id"])
    api_app.dependency_overrides[get_storage] = lambda: storage
    response = _upload(org, org.admin, equipment["id"])
    # Archived during the write: re-checked under the lock, refused, file removed.
    assert response.status_code == 409 and response.json()["code"] == "equipment_archived"
    assert _stored_files(storage) == []
    with superuser_engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM equipment_documents WHERE equipment_id = :i"),
                            {"i": equipment["id"]}).scalar_one() == 0
