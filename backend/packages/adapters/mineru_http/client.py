"""Strict MinerU V1 task client with same-origin download and safe ZIP extraction."""

import asyncio
import hashlib
import io
import stat
import zipfile
from pathlib import PurePosixPath
from urllib.parse import urljoin, urlsplit

import httpx
from domain_services.knowledge import ParsedDocument, parse_text_document
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class MinerUError(RuntimeError):
    """Stable classification only; remote bodies and URLs are deliberately excluded."""


class _ResponseModel(BaseModel):
    # Official tasks guidance asks clients to tolerate future response fields.
    model_config = ConfigDict(extra="ignore")


class _Upload(_ResponseModel):
    url: str
    headers: dict[str, str]
    expires_at: int


class _TaskFile(_ResponseModel):
    file_id: str = Field(min_length=1, max_length=200)
    file_name: str = Field(min_length=1, max_length=255)
    status: str = Field(min_length=1, max_length=50)
    upload: _Upload | None = None
    result_url: str | None = None
    error: dict[str, object] | None = None
    bytes: int | None = None
    url: str | None = None
    parse: dict[str, object] | None = None


class _Created(_ResponseModel):
    task_id: str = Field(min_length=1, max_length=200)
    status: str = Field(min_length=1, max_length=50)
    files: list[_TaskFile] = Field(min_length=1, max_length=1)


class _Uploaded(_ResponseModel):
    task_id: str = Field(min_length=1, max_length=200)
    file_id: str = Field(min_length=1, max_length=200)
    status: str = Field(min_length=1, max_length=50)


class _Progress(_ResponseModel):
    total: int = Field(ge=1)
    completed: int = Field(ge=0)
    failed: int = Field(ge=0)


class _Detail(_ResponseModel):
    task_id: str = Field(min_length=1, max_length=200)
    status: str = Field(min_length=1, max_length=50)
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    output_formats: list[str]
    progress: _Progress
    files: list[_TaskFile] = Field(min_length=1, max_length=1)
    error: dict[str, object] | None = None


class MinerUHttpClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout_seconds: float = 30.0,
        poll_interval_seconds: float = 1.0,
        max_polls: int = 300,
        max_result_bytes: int = 20 * 1024 * 1024,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        parsed = urlsplit(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username:
            raise ValueError("Invalid MinerU base URL")
        if parsed.query or parsed.fragment:
            raise ValueError("Invalid MinerU base URL")
        self.base_url = base_url.rstrip("/") + "/"
        self._origin = (parsed.scheme, parsed.hostname, parsed.port)
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.poll_interval_seconds = poll_interval_seconds
        self.max_polls = max_polls
        self.max_result_bytes = max_result_bytes
        self.transport = transport

    async def parse(self, filename: str, content: bytes, sha256: str) -> ParsedDocument:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                headers=headers,
                timeout=self.timeout_seconds,
                follow_redirects=False,
                transport=self.transport,
            ) as client:
                created_response = await client.post(
                    "v1/tasks",
                    json={
                        "files": [
                            {"file_name": filename, "bytes": len(content), "sha256sum": sha256}
                        ],
                        "tier": "auto",
                        "ocr_mode": "auto",
                        "output_formats": ["default"],
                    },
                )
                self._require_status(created_response, 202)
                created = _Created.model_validate(created_response.json())
                file = created.files[0]
                if file.status != "waiting-file" or file.upload is None:
                    raise MinerUError("MinerUProtocolInvalid")
                upload_url = self._safe_upload_url(file.upload.url, created.task_id, file.file_id)
                upload_headers = self._safe_upload_headers(file.upload.headers)
                upload_headers["Content-Type"] = "application/octet-stream"
                upload = await client.put(
                    upload_url,
                    content=content,
                    headers=upload_headers,
                )
                self._require_status(upload, 200)
                uploaded = _Uploaded.model_validate(upload.json())
                if (
                    uploaded.task_id != created.task_id
                    or uploaded.file_id != file.file_id
                    or uploaded.status not in {"pending", "queued", "running"}
                ):
                    raise MinerUError("MinerUProtocolInvalid")
                detail = await self._poll(client, created.task_id, file.file_id)
                result_url = detail.files[0].result_url
                if not result_url:
                    raise MinerUError("MinerUProtocolInvalid")
                safe_url = self._safe_result_url(result_url)
                result = await client.get(safe_url)
                self._require_status(result, 200)
                if len(result.content) > self.max_result_bytes:
                    raise MinerUError("MinerUResultTooLarge")
                markdown = self._extract_markdown(result.content)
                return parse_text_document(markdown, parser="mineru_http_v1")
        except MinerUError:
            raise
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise MinerUError("MinerUUnavailable") from exc
        except (ValidationError, ValueError, KeyError, TypeError) as exc:
            raise MinerUError("MinerUProtocolInvalid") from exc

    async def _poll(self, client: httpx.AsyncClient, task_id: str, file_id: str) -> _Detail:
        for _ in range(self.max_polls):
            response = await client.get(f"v1/tasks/{task_id}")
            self._require_status(response, 200)
            detail = _Detail.model_validate(response.json())
            if detail.task_id != task_id or detail.files[0].file_id != file_id:
                raise MinerUError("MinerUProtocolInvalid")
            file = detail.files[0]
            if file.status == "completed":
                return detail
            if file.status in {"failed", "canceled", "cancelled"}:
                raise MinerUError("MinerUParseFailed")
            if file.status not in {"waiting-file", "pending", "queued", "running", "processing"}:
                raise MinerUError("MinerUProtocolInvalid")
            await asyncio.sleep(self.poll_interval_seconds)
        raise MinerUError("MinerUTimeout")

    @staticmethod
    def _require_status(response: httpx.Response, expected: int) -> None:
        if response.status_code == expected:
            return
        if response.status_code in {401, 403}:
            raise MinerUError("MinerUAuthenticationFailed")
        if response.status_code in {408, 429, 502, 503, 504}:
            raise MinerUError("MinerUUnavailable")
        raise MinerUError("MinerUProtocolInvalid")

    def _safe_result_url(self, value: str) -> str:
        absolute = urljoin(self.base_url, value)
        parsed = urlsplit(absolute)
        if (parsed.scheme, parsed.hostname, parsed.port) != self._origin:
            raise MinerUError("MinerUUnsafeResultUrl")
        if not parsed.path.startswith("/v1/files/") or parsed.query or parsed.fragment:
            raise MinerUError("MinerUUnsafeResultUrl")
        return absolute

    def _safe_upload_url(self, value: str, task_id: str, file_id: str) -> str:
        absolute = urljoin(self.base_url, value)
        parsed = urlsplit(absolute)
        expected = f"/v1/tasks/{task_id}/uploads/{file_id}"
        if (parsed.scheme, parsed.hostname, parsed.port) != self._origin:
            raise MinerUError("MinerUUnsafeUploadUrl")
        if parsed.path != expected or parsed.query or parsed.fragment:
            raise MinerUError("MinerUUnsafeUploadUrl")
        return absolute

    @staticmethod
    def _safe_upload_headers(values: dict[str, str]) -> dict[str, str]:
        forbidden = {"authorization", "cookie", "host", "proxy-authorization"}
        if any(key.lower() in forbidden or "\n" in key or "\r" in key for key in values):
            raise MinerUError("MinerUProtocolInvalid")
        if any("\n" in value or "\r" in value for value in values.values()):
            raise MinerUError("MinerUProtocolInvalid")
        return dict(values)

    def _extract_markdown(self, content: bytes) -> bytes:
        try:
            archive = zipfile.ZipFile(io.BytesIO(content))
        except (zipfile.BadZipFile, OSError) as exc:
            raise MinerUError("MinerUArchiveInvalid") from exc
        total = 0
        markdown: bytes | None = None
        names: set[str] = set()
        with archive:
            if len(archive.infolist()) > 1000:
                raise MinerUError("MinerUArchiveTooLarge")
            for info in archive.infolist():
                path = PurePosixPath(info.filename)
                if path.is_absolute() or ".." in path.parts or info.filename in names:
                    raise MinerUError("MinerUArchiveUnsafe")
                names.add(info.filename)
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise MinerUError("MinerUArchiveUnsafe")
                total += info.file_size
                if total > self.max_result_bytes:
                    raise MinerUError("MinerUArchiveTooLarge")
                if path.name == "markdown.md" and not info.is_dir():
                    if markdown is not None:
                        raise MinerUError("MinerUArchiveUnsafe")
                    markdown = archive.read(info)
        if markdown is None or not markdown:
            raise MinerUError("MinerUMarkdownMissing")
        if hashlib.sha256(markdown).digest() == hashlib.sha256(b"").digest():
            raise MinerUError("MinerUMarkdownMissing")
        return markdown
