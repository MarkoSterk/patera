"""
Files are read in a worker thread: small ones at once, large ones in pieces.
"""

from __future__ import annotations

import asyncio

import pytest

from patera._app import sending

pytestmark = pytest.mark.integration

CHUNK = 1000


@pytest.fixture
def served(make_app, tmp_path, monkeypatch):
    """serve(size) -> (app, content) with a static file of that size."""
    monkeypatch.setattr(sending, "FILE_CHUNK_SIZE", CHUNK)

    def serve(size: int):
        app = make_app(DEBUG=False)
        folder = tmp_path / "files"
        folder.mkdir()
        app._static_files_path = str(folder)
        content = bytes(n % 251 for n in range(size))
        (folder / "a.bin").write_bytes(content)
        return app, content

    return serve


@pytest.mark.parametrize("size", [0, 1, CHUNK - 1, CHUNK, CHUNK + 1, 3 * CHUNK + 7])
async def test_files_and_ranges_of_every_size(served, client_for, size):
    app, content = served(size)
    async with client_for(app) as client:
        whole = await client.get("/static/a.bin")
        assert (whole.status_code, whole.content) == (200, content)
        assert whole.headers["content-length"] == str(size)

        head = await client.head("/static/a.bin")
        assert (head.content, head.headers["content-length"]) == (b"", str(size))

        if size > CHUNK:
            part = await client.get(
                "/static/a.bin", headers={"range": f"bytes=5-{size - 2}"}
            )
            assert (part.status_code, part.content) == (206, content[5 : size - 1])


async def test_a_small_file_needs_one_thread_visit(served, client_for, monkeypatch):
    app, content = served(CHUNK)
    visits: list = []
    to_thread = asyncio.to_thread

    async def counted(function, *args, **kwargs):
        visits.append(function)
        return await to_thread(function, *args, **kwargs)

    def no_aiofiles(*args, **kwargs):
        raise AssertionError("a small file was opened with aiofiles")

    monkeypatch.setattr(sending.asyncio, "to_thread", counted)
    monkeypatch.setattr(sending.aiofiles, "open", no_aiofiles)
    async with client_for(app) as client:
        assert (await client.get("/static/a.bin")).content == content
        assert visits == [sending._read_range]
        await client.head("/static/a.bin")
        assert len(visits) == 1


async def test_a_file_that_cannot_be_read_is_an_error_response(
    served, client_for, monkeypatch
):
    app, _ = served(10)

    def broken(*args):
        raise PermissionError("no access")

    monkeypatch.setattr(sending, "_read_range", broken)
    async with client_for(app) as client:
        response = await client.get("/static/a.bin")
    assert response.status_code == 500
    assert response.json()["status"] == "error"
