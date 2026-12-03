"""Claim persisted knowledge versions and parse their saved immutable bytes."""

import asyncio
import hashlib
import logging

from adapters.mineru_http import MinerUError, MinerUHttpClient, MinerUSettings
from domain_services.knowledge import ParsedDocument, parse_text_document
from harness_core.observability import configure_json_logging
from platform_services.files import LocalObjectStore
from platform_services.knowledge import PostgresKnowledgeStore
from shared_kernel.config import get_settings
from sqlalchemy.ext.asyncio import create_async_engine

logger = logging.getLogger(__name__)


def _mineru_client(settings: MinerUSettings) -> MinerUHttpClient | None:
    if settings.mineru_mode != "http":
        return None
    assert settings.mineru_base_url is not None and settings.mineru_api_key is not None
    return MinerUHttpClient(
        str(settings.mineru_base_url),
        settings.mineru_api_key.get_secret_value(),
        timeout_seconds=settings.mineru_timeout_seconds,
        poll_interval_seconds=settings.mineru_poll_interval_seconds,
        max_polls=settings.mineru_max_polls,
        max_result_bytes=settings.mineru_max_result_bytes,
    )


async def parse_claimed(
    job: dict[str, object], objects: LocalObjectStore, mineru: MinerUHttpClient | None
) -> ParsedDocument:
    content = objects.read(str(job["object_key"]))
    if hashlib.sha256(content).hexdigest() != str(job["sha256"]):
        raise ValueError("KnowledgeObjectDigestMismatch")
    extension = str(job["extension"])
    if extension in {"txt", "md", "markdown"}:
        return parse_text_document(content)
    if mineru is None:
        raise MinerUError("MinerUNotConfigured")
    return await mineru.parse(str(job["original_filename"]), content, str(job["sha256"]))


async def _keep_lease(store: PostgresKnowledgeStore, version_id: str, lease_token: str) -> None:
    while True:
        await asyncio.sleep(30)
        if not await store.heartbeat(version_id, lease_token):
            return


async def serve() -> None:
    settings = get_settings()
    mineru_settings = MinerUSettings()
    configure_json_logging("forgeagent-knowledge-worker")
    engine = create_async_engine(settings.database_url)
    store = PostgresKnowledgeStore(engine)
    objects = LocalObjectStore(settings.knowledge_storage_root)
    mineru = _mineru_client(mineru_settings)
    logger.info("knowledge_worker_ready", extra={"event_name": "knowledge_worker_ready"})
    try:
        while True:
            job = await store.claim_next()
            if job is None:
                await asyncio.sleep(1)
                continue
            version_id = str(job["id"])
            lease_token = str(job["lease_token"])
            heartbeat = asyncio.create_task(_keep_lease(store, version_id, lease_token))
            try:
                parsed = await parse_claimed(job, objects, mineru)
                await store.complete(version_id, lease_token, parsed)
                logger.info(
                    "knowledge_parse_completed",
                    extra={"event_name": "knowledge_parse_completed", "version_id": version_id},
                )
            except Exception as exc:
                error_code = (
                    str(exc) if isinstance(exc, (MinerUError, ValueError)) else type(exc).__name__
                )
                if not error_code or len(error_code) > 100:
                    error_code = type(exc).__name__
                await store.fail(version_id, lease_token, error_code)
                logger.error(
                    "knowledge_parse_failed",
                    extra={
                        "event_name": "knowledge_parse_failed",
                        "version_id": version_id,
                        "error_type": type(exc).__name__,
                    },
                )
            finally:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)
    finally:
        await engine.dispose()


def main() -> None:
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        logger.info("knowledge_worker_stopped", extra={"event_name": "knowledge_worker_stopped"})


if __name__ == "__main__":
    main()
