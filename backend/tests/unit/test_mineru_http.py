"""MinerU V1 task lifecycle, failure classification and ZIP safety."""

import io
import json
import zipfile

import httpx
import pytest
from adapters.mineru_http import MinerUError, MinerUHttpClient, MinerUSettings


def test_disabled_settings_accept_empty_compose_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINERU_MODE", "disabled")
    monkeypatch.setenv("MINERU_BASE_URL", "")
    monkeypatch.setenv("MINERU_API_KEY", "")

    settings = MinerUSettings(_env_file=None)

    assert settings.mineru_base_url is None
    assert settings.mineru_api_key is None


def test_http_settings_require_url_and_key() -> None:
    with pytest.raises(ValueError, match="requires base URL and API key"):
        MinerUSettings(
            mineru_mode="http",
            mineru_base_url=None,
            mineru_api_key=None,
            _env_file=None,
        )


def archive(entries: dict[str, bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as bundle:
        for name, content in entries.items():
            bundle.writestr(name, content)
    return output.getvalue()


def response(
    request: httpx.Request, status: int, body: object, content_type: str = "application/json"
) -> httpx.Response:
    content = body if isinstance(body, bytes) else json.dumps(body).encode()
    return httpx.Response(
        status, content=content, headers={"Content-Type": content_type}, request=request
    )


@pytest.mark.asyncio
async def test_official_task_upload_poll_and_zip_result() -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        assert request.headers["authorization"] == "Bearer secret"
        if request.method == "POST":
            return response(
                request,
                202,
                {
                    "task_id": "task-1",
                    "status": "waiting-file",
                    "files": [
                        {
                            "file_id": "file-1",
                            "file_name": "manual.pdf",
                            "status": "waiting-file",
                            "upload": {
                                "url": "http://mineru.local/v1/tasks/task-1/uploads/file-1",
                                "headers": {"X-Upload": "one"},
                                "expires_at": 1800003600,
                            },
                        }
                    ],
                },
            )
        if request.method == "PUT":
            assert request.headers["x-upload"] == "one"
            assert request.content == b"pdf"
            return response(
                request, 200, {"task_id": "task-1", "file_id": "file-1", "status": "pending"}
            )
        if request.url.path == "/v1/tasks/task-1":
            return response(
                request,
                200,
                {
                    "task_id": "task-1",
                    "status": "completed",
                    "created_at": "2026-12-03T00:00:00Z",
                    "finished_at": "2026-12-03T00:00:01Z",
                    "output_formats": ["default"],
                    "progress": {"total": 1, "completed": 1, "failed": 0},
                    "files": [
                        {
                            "file_id": "file-1",
                            "file_name": "manual.pdf",
                            "status": "completed",
                            "result_url": "/v1/files/file-1/content",
                        }
                    ],
                    "future_field": "allowed",
                },
            )
        return response(
            request,
            200,
            archive({"manual/markdown.md": "第一章\n\n安全停机。".encode()}),
            "application/zip",
        )

    client = MinerUHttpClient(
        "http://mineru.local",
        "secret",
        poll_interval_seconds=0.01,
        transport=httpx.MockTransport(handler),
    )
    parsed = await client.parse("manual.pdf", b"pdf", "0" * 64)
    assert parsed.parser == "mineru_http_v1"
    assert [chunk.content for chunk in parsed.chunks] == ["第一章", "安全停机。"]
    assert calls == [
        ("POST", "/v1/tasks"),
        ("PUT", "/v1/tasks/task-1/uploads/file-1"),
        ("GET", "/v1/tasks/task-1"),
        ("GET", "/v1/files/file-1/content"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("result_url", "entries", "error"),
    [
        ("https://evil.example/v1/files/a/content", {"markdown.md": b"x"}, "MinerUUnsafeResultUrl"),
        ("/v1/files/a/content", {"../markdown.md": b"x"}, "MinerUArchiveUnsafe"),
        ("/v1/files/a/content", {"other.txt": b"x"}, "MinerUMarkdownMissing"),
    ],
)
async def test_unsafe_result_or_archive_is_rejected(
    result_url: str, entries: dict[str, bytes], error: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return response(
                request,
                202,
                {
                    "task_id": "t",
                    "status": "waiting-file",
                    "files": [
                        {
                            "file_id": "f",
                            "file_name": "a.pdf",
                            "status": "waiting-file",
                            "upload": {
                                "url": "http://mineru.local/v1/tasks/t/uploads/f",
                                "headers": {},
                                "expires_at": 1,
                            },
                        }
                    ],
                },
            )
        if request.method == "PUT":
            return response(request, 200, {"task_id": "t", "file_id": "f", "status": "pending"})
        if request.url.path == "/v1/tasks/t":
            return response(
                request,
                200,
                {
                    "task_id": "t",
                    "status": "completed",
                    "created_at": "x",
                    "output_formats": ["default"],
                    "progress": {"total": 1, "completed": 1, "failed": 0},
                    "files": [
                        {
                            "file_id": "f",
                            "file_name": "a.pdf",
                            "status": "completed",
                            "result_url": result_url,
                        }
                    ],
                },
            )
        return response(request, 200, archive(entries), "application/zip")

    client = MinerUHttpClient(
        "http://mineru.local", "secret", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(MinerUError, match=error):
        await client.parse("a.pdf", b"pdf", "0" * 64)


@pytest.mark.asyncio
async def test_per_file_failure_is_not_treated_as_http_success() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return response(
                request,
                202,
                {
                    "task_id": "t",
                    "status": "waiting-file",
                    "files": [
                        {
                            "file_id": "f",
                            "file_name": "a.pdf",
                            "status": "waiting-file",
                            "upload": {
                                "url": "http://mineru.local/v1/tasks/t/uploads/f",
                                "headers": {},
                                "expires_at": 1,
                            },
                        }
                    ],
                },
            )
        if request.method == "PUT":
            return response(request, 200, {"task_id": "t", "file_id": "f", "status": "pending"})
        return response(
            request,
            200,
            {
                "task_id": "t",
                "status": "failed",
                "created_at": "x",
                "output_formats": ["default"],
                "progress": {"total": 1, "completed": 0, "failed": 1},
                "files": [
                    {
                        "file_id": "f",
                        "file_name": "a.pdf",
                        "status": "failed",
                        "error": {"code": "parse_failed", "message": "private remote detail"},
                    }
                ],
            },
        )

    client = MinerUHttpClient(
        "http://mineru.local", "secret", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(MinerUError, match="MinerUParseFailed") as caught:
        await client.parse("a.pdf", b"pdf", "0" * 64)
    assert "private remote detail" not in str(caught.value)
