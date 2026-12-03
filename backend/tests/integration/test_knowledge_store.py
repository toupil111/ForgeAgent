"""PostgreSQL knowledge tenancy, immutable versions, leases, chunks and HTTP scope."""

import hashlib
import os
from collections.abc import AsyncIterator
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from domain_services.knowledge import parse_text_document
from domain_services.tutorials import TutorialStepInput, parse_tutorial_command
from fastapi import FastAPI
from forgeagent_api.auth import Principal, current_principal
from forgeagent_api.knowledge import router, search_router
from httpx import ASGITransport, AsyncClient
from platform_services.files import LocalObjectStore
from platform_services.identity.repository import PostgresIdentityStore
from platform_services.knowledge.repository import (
    EquipmentAssetInput,
    EquipmentDocumentInput,
    KnowledgeVersionInput,
    PostgresKnowledgeStore,
)
from platform_services.tutorials import EquipmentTutorialInput, PostgresEquipmentTutorialStore
from shared_kernel.config import get_settings
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

pytestmark = pytest.mark.skipif(
    os.getenv("FORGEAGENT_INTEGRATION") != "1",
    reason="Set FORGEAGENT_INTEGRATION=1 after starting PostgreSQL and running migrations",
)


@pytest.fixture
async def knowledge_database(
    tmp_path: Path,
) -> AsyncIterator[
    tuple[AsyncEngine, PostgresKnowledgeStore, LocalObjectStore, tuple[str, str], tuple[str, str]]
]:
    engine = create_async_engine(get_settings().database_url)
    identities = PostgresIdentityStore(engine)
    suffix = uuid4().hex[:10]
    first = await identities.create_tenant_admin(
        f"knowledge-a-{suffix}",
        "Knowledge A",
        f"knowledge-a-{suffix}@example.test",
        "knowledge-password-a",
    )
    second = await identities.create_tenant_admin(
        f"knowledge-b-{suffix}",
        "Knowledge B",
        f"knowledge-b-{suffix}@example.test",
        "knowledge-password-b",
    )
    try:
        yield engine, PostgresKnowledgeStore(engine), LocalObjectStore(tmp_path), first, second
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "DELETE FROM equipment_tutorial_sessions WHERE tenant_id IN (:first, :second)"
                ),
                {"first": first[0], "second": second[0]},
            )
            await connection.execute(
                text("DELETE FROM equipment_tutorials WHERE tenant_id IN (:first, :second)"),
                {"first": first[0], "second": second[0]},
            )
            await connection.execute(
                text("DELETE FROM knowledge_documents WHERE tenant_id IN (:first, :second)"),
                {"first": first[0], "second": second[0]},
            )
            await connection.execute(
                text("DELETE FROM equipment_assets WHERE tenant_id IN (:first, :second)"),
                {"first": first[0], "second": second[0]},
            )
            await connection.execute(
                text("DELETE FROM users WHERE tenant_id IN (:first, :second)"),
                {"first": first[0], "second": second[0]},
            )
            await connection.execute(
                text("DELETE FROM tenants WHERE id IN (:first, :second)"),
                {"first": first[0], "second": second[0]},
            )
        await engine.dispose()


def version_input(
    tenant_id: str, document_id: str, content: bytes = b"knowledge"
) -> KnowledgeVersionInput:
    return KnowledgeVersionInput(
        original_filename="manual.md",
        extension="md",
        media_type="text/markdown",
        byte_size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        object_key=f"{tenant_id}/{document_id}/{uuid4().hex}.md",
    )


@pytest.mark.asyncio
async def test_version_claim_complete_chunks_and_failed_retry(
    knowledge_database: tuple[
        AsyncEngine, PostgresKnowledgeStore, LocalObjectStore, tuple[str, str], tuple[str, str]
    ],
) -> None:
    _, store, _, first, _ = knowledge_database
    document = await store.create_document(first[0], first[1], "设备手册")
    item = version_input(first[0], str(document["id"]))
    version = await store.create_version(first[0], str(document["id"]), first[1], item)
    claimed = await store.claim_next()
    assert claimed is not None and claimed["id"] == version["id"]
    assert await store.heartbeat(str(version["id"]), str(claimed["lease_token"]))
    assert not await store.heartbeat(str(version["id"]), "wrong-token")
    parsed = parse_text_document("第一段。\n\n第二段。".encode())
    assert await store.complete(str(version["id"]), str(claimed["lease_token"]), parsed)
    assert not await store.complete(str(version["id"]), str(claimed["lease_token"]), parsed)
    chunks = await store.list_chunks(first[0], str(document["id"]), str(version["id"]))
    assert chunks is not None
    assert [row["content"] for row in chunks] == ["第一段。", "第二段。"]
    hits = await store.search(first[0], "第二段")
    assert len(hits) == 1
    assert hits[0].version_id == version["id"]
    assert hits[0].chunk_ordinal == 1

    failed = await store.create_version(
        first[0],
        str(document["id"]),
        first[1],
        version_input(first[0], str(document["id"]), b"bad"),
    )
    claimed_failed = await store.claim_next()
    assert claimed_failed is not None and claimed_failed["id"] == failed["id"]
    assert await store.fail(
        str(failed["id"]), str(claimed_failed["lease_token"]), "MinerUUnavailable"
    )
    # A newer failed version must not hide the most recent completed version.
    hits_after_failure = await store.search(first[0], "第二段")
    assert [item.version_id for item in hits_after_failure] == [version["id"]]
    assert await store.retry(first[0], str(document["id"]), str(failed["id"]))
    assert not await store.retry(first[0], str(document["id"]), str(failed["id"]))


@pytest.mark.asyncio
async def test_cross_tenant_reads_and_database_relations_are_rejected(
    knowledge_database: tuple[
        AsyncEngine, PostgresKnowledgeStore, LocalObjectStore, tuple[str, str], tuple[str, str]
    ],
) -> None:
    engine, store, _, first, second = knowledge_database
    document = await store.create_document(first[0], first[1], "租户 A 文档")
    assert await store.get_document(second[0], str(document["id"])) is None
    assert await store.search(second[0], "租户 A 文档") == []
    with pytest.raises(LookupError):
        await store.create_version(
            second[0], str(document["id"]), second[1], version_input(second[0], str(document["id"]))
        )
    with pytest.raises(IntegrityError):
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    """INSERT INTO knowledge_document_versions
                    (id, tenant_id, document_id, version_number, original_filename, extension,
                     media_type, byte_size, sha256, object_key, created_by)
                    VALUES (:id, :tenant, :document, 1, 'x.md', 'md', 'text/markdown',
                            1, :sha, :object_key, :user)"""
                ),
                {
                    "id": str(uuid4()),
                    "tenant": second[0],
                    "document": document["id"],
                    "sha": "0" * 64,
                    "object_key": f"{second[0]}/x/y.md",
                    "user": second[1],
                },
            )


@pytest.mark.asyncio
async def test_equipment_document_requires_publication_effective_date_and_user_grant(
    knowledge_database: tuple[
        AsyncEngine, PostgresKnowledgeStore, LocalObjectStore, tuple[str, str], tuple[str, str]
    ],
) -> None:
    engine, store, _, first, second = knowledge_database
    async with engine.connect() as connection:
        line_id = (
            await connection.execute(
                text(
                    """SELECT id FROM manufacturing_lines
                    WHERE tenant_id=:tenant AND code='A'"""
                ),
                {"tenant": first[0]},
            )
        ).scalar_one()
    asset = await store.create_asset(
        first[0],
        first[1],
        EquipmentAssetInput(
            line_id=str(line_id),
            asset_code="CNC-A-01",
            name="A 线一号机床",
            manufacturer="Forge Machines",
            model="FM-1000",
            equipment_type="CNC",
        ),
    )
    today = date.today()
    with pytest.raises(IntegrityError):
        await store.create_document(
            first[0],
            first[1],
            "非法有效期设备文档",
            EquipmentDocumentInput(
                asset_id=str(asset["id"]),
                category="manual",
                language_code="zh-CN",
                business_version="invalid",
                effective_from=today,
                effective_to=today - timedelta(days=1),
            ),
        )
    async with engine.connect() as connection:
        other_line_id = (
            await connection.execute(
                text("SELECT id FROM manufacturing_lines WHERE tenant_id=:tenant AND code='B'"),
                {"tenant": first[0]},
            )
        ).scalar_one()
    with pytest.raises(IntegrityError):
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    """INSERT INTO knowledge_documents
                    (id, tenant_id, title, created_by, document_kind, equipment_asset_id,
                     line_id, manufacturer, equipment_model, equipment_type,
                     document_category, language_code, business_version, effective_from,
                     publication_status)
                    VALUES (:id, :tenant, '错产线设备文档', :user, 'equipment', :asset,
                            :line, 'Forge Machines', 'FM-1000', 'CNC', 'manual',
                            'zh-CN', '1', :effective_from, 'draft')"""
                ),
                {
                    "id": str(uuid4()),
                    "tenant": first[0],
                    "user": first[1],
                    "asset": asset["id"],
                    "line": other_line_id,
                    "effective_from": today,
                },
            )
    document = await store.create_document(
        first[0],
        first[1],
        "FM-1000 安全停机规程",
        EquipmentDocumentInput(
            asset_id=str(asset["id"]),
            category="safety",
            language_code="zh-CN",
            business_version="2026.1",
            effective_from=today - timedelta(days=1),
            effective_to=today + timedelta(days=30),
        ),
    )
    version = await store.create_version(
        first[0],
        str(document["id"]),
        first[1],
        version_input(first[0], str(document["id"]), "设备停机：切断主电源。".encode()),
    )
    claimed = await store.claim_next()
    assert claimed is not None and claimed["id"] == version["id"]
    assert await store.complete(
        str(version["id"]),
        str(claimed["lease_token"]),
        parse_text_document("设备停机：切断主电源。".encode()),
    )

    # 已解析但未批准的设备文档不能成为用户证据。
    assert await store.search(first[0], "切断主电源", user_id=first[1]) == []
    assert await store.publish_equipment_document(first[0], str(document["id"]), first[1])
    visible = await store.search(first[0], "切断主电源", user_id=first[1])
    assert [item.document_id for item in visible] == [document["id"]]
    with pytest.raises(ValueError, match="immutable"):
        await store.create_version(
            first[0],
            str(document["id"]),
            first[1],
            version_input(first[0], str(document["id"]), b"unapproved revision"),
        )

    unscoped_user = await PostgresIdentityStore(engine).create_user(
        first[0], "no-equipment-scope@example.test", "no-scope-password", "viewer"
    )
    assert await store.search(first[0], "切断主电源", user_id=unscoped_user) == []
    assert (
        await store.get_document(
            first[0], str(document["id"]), user_id=unscoped_user, include_all=False
        )
        is None
    )
    assert await store.list_assets(first[0], unscoped_user) == []

    expired = await store.create_document(
        first[0],
        first[1],
        "过期点检规程",
        EquipmentDocumentInput(
            asset_id=str(asset["id"]),
            category="inspection",
            language_code="zh-CN",
            business_version="old",
            effective_from=today - timedelta(days=10),
            effective_to=today - timedelta(days=1),
        ),
    )
    expired_version = await store.create_version(
        first[0],
        str(expired["id"]),
        first[1],
        version_input(first[0], str(expired["id"]), "过期点检证据。".encode()),
    )
    expired_claim = await store.claim_next()
    assert expired_claim is not None and expired_claim["id"] == expired_version["id"]
    assert await store.complete(
        str(expired_version["id"]),
        str(expired_claim["lease_token"]),
        parse_text_document("过期点检证据。".encode()),
    )
    assert await store.publish_equipment_document(first[0], str(expired["id"]), first[1])
    assert await store.search(first[0], "过期点检", user_id=first[1]) == []
    admin_detail = await store.get_document(first[0], str(expired["id"]))
    assert admin_detail is not None and admin_detail["validity_status"] == "expired"

    with pytest.raises(LookupError):
        await store.create_document(
            second[0],
            second[1],
            "跨租户设备文档",
            EquipmentDocumentInput(
                asset_id=str(asset["id"]),
                category="manual",
                language_code="zh-CN",
                business_version="1",
                effective_from=today,
            ),
        )


@pytest.mark.asyncio
async def test_authenticated_api_upload_and_tenant_404(
    knowledge_database: tuple[
        AsyncEngine, PostgresKnowledgeStore, LocalObjectStore, tuple[str, str], tuple[str, str]
    ],
) -> None:
    engine, store, objects, first, second = knowledge_database
    principal = Principal(
        user_id=first[1],
        email="admin@example.test",
        tenant_id=first[0],
        tenant_name="Knowledge A",
        role="admin",
        csrf_token="csrf-token",
        session_hash="a" * 64,
    )
    app = FastAPI()
    app.state.knowledge_store = store
    app.state.knowledge_objects = objects
    app.dependency_overrides[current_principal] = lambda: principal
    app.include_router(search_router)
    app.include_router(router)
    searchable = await store.create_document(first[0], first[1], "安全规程")
    searchable_version = await store.create_version(
        first[0],
        str(searchable["id"]),
        first[1],
        version_input(first[0], str(searchable["id"]), "安全停机：切断电源。".encode()),
    )
    claimed_searchable = await store.claim_next()
    assert claimed_searchable is not None
    assert claimed_searchable["id"] == searchable_version["id"]
    assert await store.complete(
        str(searchable_version["id"]),
        str(claimed_searchable["lease_token"]),
        parse_text_document("安全停机：切断电源。".encode()),
    )
    foreign = await store.create_document(second[0], second[1], "foreign")
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-CSRF-Token": "csrf-token"},
    ) as client:
        created = await client.post("/knowledge/documents", json={"title": "SOP"})
        assert created.status_code == 201
        assert (await client.post("/knowledge/documents", json={"title": "   "})).status_code == 422
        document_id = created.json()["id"]
        uploaded = await client.post(
            f"/knowledge/documents/{document_id}/versions?filename=sop.md",
            content="安全停机。".encode(),
            headers={"Content-Type": "text/markdown", "X-CSRF-Token": "csrf-token"},
        )
        assert uploaded.status_code == 202
        assert uploaded.json()["status"] == "queued"
        detail = await client.get(f"/knowledge/documents/{document_id}")
        assert (
            detail.json()["versions"][0]["sha256"]
            == hashlib.sha256("安全停机。".encode()).hexdigest()
        )
        assert (
            await client.post(
                f"/knowledge/documents/{document_id}/versions?filename=../sop.md",
                content=b"x",
                headers={"Content-Type": "text/markdown", "X-CSRF-Token": "csrf-token"},
            )
        ).status_code == 422
        assert (
            await client.post(
                f"/knowledge/documents/{document_id}/versions?filename=sop.exe",
                content=b"x",
                headers={"Content-Type": "application/octet-stream", "X-CSRF-Token": "csrf-token"},
            )
        ).status_code == 415
        assert (
            await client.post(
                f"/knowledge/documents/{document_id}/versions?filename=empty.md",
                content=b"",
                headers={"Content-Type": "text/markdown", "X-CSRF-Token": "csrf-token"},
            )
        ).status_code == 422
        assert (await client.get(f"/knowledge/documents/{foreign['id']}")).status_code == 404
        search = await client.get("/knowledge/search?q=安全停机")
        assert search.status_code == 200
        assert search.json()[0]["document_title"] == "安全规程"
        assert search.json()[0]["citation_id"] == "K1"
        assert (await client.get("/knowledge/search?q=A")).status_code == 422
        assert (await client.get("/knowledge/search?q=安全停机&limit=11")).status_code == 422
        assert (
            await client.post(f"/knowledge/documents/{document_id}/versions/{uuid4()}/retry")
        ).status_code == 404

        async with engine.connect() as connection:
            line_id = str(
                (
                    await connection.execute(
                        text(
                            "SELECT id FROM manufacturing_lines "
                            "WHERE tenant_id=:tenant AND code='A'"
                        ),
                        {"tenant": first[0]},
                    )
                ).scalar_one()
            )
        asset_response = await client.post(
            "/knowledge/equipment-assets",
            json={
                "line_id": line_id,
                "asset_code": "CNC-API-01",
                "name": "API 测试机床",
                "manufacturer": "Forge Machines",
                "model": "FM-API",
                "equipment_type": "CNC",
            },
        )
        assert asset_response.status_code == 201
        equipment_response = await client.post(
            "/knowledge/documents",
            json={
                "title": "FM-API 点检规程",
                "document_kind": "equipment",
                "equipment": {
                    "asset_id": asset_response.json()["id"],
                    "category": "inspection",
                    "language_code": "zh-CN",
                    "business_version": "1.0",
                    "effective_from": date.today().isoformat(),
                    "effective_to": None,
                },
            },
        )
        assert equipment_response.status_code == 201
        equipment_id = equipment_response.json()["id"]
        assert equipment_response.json()["publication_status"] == "draft"
        assert (
            await client.post(f"/knowledge/documents/{equipment_id}/publish")
        ).status_code == 409
        equipment_upload = await client.post(
            f"/knowledge/documents/{equipment_id}/versions?filename=inspection.md",
            content="设备点检：检查防护罩。".encode(),
            headers={"Content-Type": "text/markdown", "X-CSRF-Token": "csrf-token"},
        )
        assert equipment_upload.status_code == 202
        equipment_version_id = equipment_upload.json()["id"]
        while True:
            pending = await store.claim_next()
            assert pending is not None
            content = (
                "设备点检：检查防护罩。" if pending["id"] == equipment_version_id else "安全停机。"
            )
            assert await store.complete(
                str(pending["id"]),
                str(pending["lease_token"]),
                parse_text_document(content.encode()),
            )
            if pending["id"] == equipment_version_id:
                break
        published = await client.post(f"/knowledge/documents/{equipment_id}/publish")
        assert published.status_code == 200
        assert published.json()["publication_status"] == "approved"
        assert (
            await client.post(
                f"/knowledge/documents/{equipment_id}/versions?filename=revision.md",
                content="未经再次批准的修订。".encode(),
                headers={"Content-Type": "text/markdown", "X-CSRF-Token": "csrf-token"},
            )
        ).status_code == 409
        assert (await client.get("/knowledge/search?q=检查防护罩")).json()[0][
            "document_id"
        ] == equipment_id

        viewer = Principal(
            user_id=first[1],
            email="viewer@example.test",
            tenant_id=first[0],
            tenant_name="Knowledge A",
            role="viewer",
            csrf_token="csrf-token",
            session_hash="b" * 64,
        )
        app.dependency_overrides[current_principal] = lambda: viewer
        assert (
            await client.post("/knowledge/documents", json={"title": "Viewer cannot create"})
        ).status_code == 403
        assert (
            await client.post(
                "/knowledge/documents",
                json={
                    "title": "Viewer cannot create equipment",
                    "document_kind": "equipment",
                    "equipment": {
                        "asset_id": asset_response.json()["id"],
                        "category": "manual",
                        "language_code": "zh-CN",
                        "business_version": "1",
                        "effective_from": date.today().isoformat(),
                    },
                },
            )
        ).status_code == 403
        assert (await client.get("/knowledge/documents")).status_code == 200
        assert (await client.get("/knowledge/search?q=安全停机")).status_code == 200


@pytest.mark.asyncio
async def test_equipment_tutorial_progression_safety_gate_and_revoked_scope(
    knowledge_database: tuple[
        AsyncEngine, PostgresKnowledgeStore, LocalObjectStore, tuple[str, str], tuple[str, str]
    ],
) -> None:
    engine, knowledge, _, first, _ = knowledge_database
    tutorials = PostgresEquipmentTutorialStore(engine)
    async with engine.connect() as connection:
        line_id = str(
            (
                await connection.execute(
                    text("SELECT id FROM manufacturing_lines WHERE tenant_id=:tenant AND code='A'"),
                    {"tenant": first[0]},
                )
            ).scalar_one()
        )
    asset = await knowledge.create_asset(
        first[0],
        first[1],
        EquipmentAssetInput(
            line_id=line_id,
            asset_code="TUTOR-CNC-A",
            name="教程测试机床",
            manufacturer="Forge Machines",
            model="FM-TUTOR",
            equipment_type="CNC",
        ),
    )
    document = await knowledge.create_document(
        first[0],
        first[1],
        "FM-TUTOR 安全停机教程来源",
        EquipmentDocumentInput(
            asset_id=str(asset["id"]),
            category="training",
            language_code="zh-CN",
            business_version="1.0",
            effective_from=date.today(),
        ),
    )
    content = (
        "通知现场负责人并核对设备铭牌。" + "核对说明。" * 180 + "\n\n"
        "切断主电源，并按企业程序完成上锁挂牌。" + "隔离说明。" * 180 + "\n\n"
        "确认设备停止并记录本次学习结果。" + "记录说明。" * 180
    ).encode()
    version = await knowledge.create_version(
        first[0],
        str(document["id"]),
        first[1],
        version_input(first[0], str(document["id"]), content),
    )
    claimed = await knowledge.claim_next()
    assert claimed is not None and claimed["id"] == version["id"]
    assert await knowledge.complete(
        str(version["id"]), str(claimed["lease_token"]), parse_text_document(content)
    )
    assert await knowledge.publish_equipment_document(first[0], str(document["id"]), first[1])
    tutorial = await tutorials.create_tutorial(
        first[0],
        first[1],
        EquipmentTutorialInput(
            document_id=str(document["id"]),
            document_version_id=str(version["id"]),
            title="FM-TUTOR 安全停机学习",
            trigger_question="如何安全停机",
            steps=(
                TutorialStepInput(title="核对设备", chunk_ordinal=0),
                TutorialStepInput(
                    title="能源隔离",
                    chunk_ordinal=1,
                    risk_level="high",
                    required_ppe=["护目镜", "绝缘手套"],
                    requires_shutdown=True,
                    requires_loto=True,
                    confirmation_prompt="确认已停机并完成上锁挂牌",
                ),
                TutorialStepInput(title="完成记录", chunk_ordinal=2),
            ),
        ),
    )
    assert tutorial["status"] == "published" and tutorial["step_count"] == 3
    visible = await tutorials.list_tutorials(first[0], first[1])
    assert visible[0]["has_high_risk"] is True

    start = parse_tutorial_command("设备教程 TUTOR-CNC-A 如何安全停机")
    assert start is not None
    first_step = await tutorials.command(first[0], first[1], "learning-1", start)
    assert first_step["step"]["ordinal"] == 1
    assert first_step["step"]["total_steps"] == 3
    second_step = await tutorials.command(
        first[0],
        first[1],
        "learning-1",
        parse_tutorial_command("下一步"),  # type: ignore[arg-type]
    )
    assert second_step["step"]["ordinal"] == 2
    assert second_step["blocked"] is True
    token = second_step["confirmation_token"]
    assert isinstance(token, str)
    blocked = await tutorials.command(
        first[0],
        first[1],
        "learning-1",
        parse_tutorial_command("下一步"),  # type: ignore[arg-type]
    )
    assert blocked["step"]["ordinal"] == 2
    replacement_token = blocked["confirmation_token"]
    assert replacement_token != token
    with pytest.raises(ValueError, match="invalid or expired"):
        await tutorials.command(
            first[0],
            first[1],
            "learning-1",
            parse_tutorial_command(f"确认安全条件 {token}"),  # type: ignore[arg-type]
        )
    confirmed = await tutorials.command(
        first[0],
        first[1],
        "learning-1",
        parse_tutorial_command(f"确认安全条件 {replacement_token}"),  # type: ignore[arg-type]
    )
    assert confirmed["blocked"] is False
    third_step = await tutorials.command(
        first[0],
        first[1],
        "learning-1",
        parse_tutorial_command("下一步"),  # type: ignore[arg-type]
    )
    assert third_step["step"]["ordinal"] == 3
    completed = await tutorials.command(
        first[0],
        first[1],
        "learning-1",
        parse_tutorial_command("下一步"),  # type: ignore[arg-type]
    )
    assert completed["status"] == "completed" and completed["step"] is None

    restarted = await tutorials.command(first[0], first[1], "learning-2", start)
    assert restarted["step"]["ordinal"] == 1
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "DELETE FROM manufacturing_access_grants "
                "WHERE tenant_id=:tenant AND user_id=:user AND line_id=:line"
            ),
            {"tenant": first[0], "user": first[1], "line": line_id},
        )
    invalidated = await tutorials.command(
        first[0],
        first[1],
        "learning-2",
        parse_tutorial_command("重复"),  # type: ignore[arg-type]
    )
    assert invalidated["status"] == "invalidated"
    assert invalidated["step"] is None
    assert "不能继续" in invalidated["answer"]
    async with engine.connect() as connection:
        rows = (
            await connection.execute(
                text(
                    """SELECT action, outcome FROM equipment_tutorial_events
                    WHERE tenant_id=:tenant ORDER BY id"""
                ),
                {"tenant": first[0]},
            )
        ).mappings()
        events = [(str(row["action"]), str(row["outcome"])) for row in rows]
    assert ("start", "shown") in events
    assert ("next", "blocked") in events
    assert ("confirm", "confirmed") in events
    assert ("complete", "completed") in events
    assert ("invalidate", "refused") in events
