"""/api/sources — list/create/delete camera-registry sources, keeping a MediaMTX
path in sync with each so the console can play it."""

from __future__ import annotations

import asyncio
import contextlib

from fastapi import APIRouter

from core import mediamtx
from core.clients import grpc_clients, to_dict
from core.services.registry import build_source
from models.source import Source, SourceCreate, SourceDeleted, SourcesResponse

from proto.registry import source_pb2

router = APIRouter()


def _source_view(s: dict, path: str, live: bool | None = None) -> dict:
    """Project a registry source dict + its MediaMTX path name into the API shape.
    `live` is the path's runtime liveness (None when unknown)."""
    return {
        "id": s.get("id"),
        "name": s.get("name"),
        "uri": s.get("uri"),
        "enabled": s.get("enabled"),
        "health": s.get("health"),
        "path": path,
        "live": live,
    }


@router.get("/api/sources", response_model=SourcesResponse)
async def list_sources():
    r = await grpc_clients["registry"].ListSources(source_pb2.ListSourcesRequest(page_size=200))
    raw = to_dict(r).get("sources", [])
    # Self-heal: ensure every registry source has a MediaMTX path so the console
    # can play it. One list call, then create only the missing ones concurrently
    # (bounded) — creating a path may ffprobe the source (transcode decision),
    # so cap parallelism to avoid a probe burst. Best-effort.
    #
    # Reconcile drift too: a passthrough path caches the source URI, so when a
    # registry source's URI changes (e.g. the source is moved to a different host),
    # the cached path keeps pulling the stale address and the tile goes black. If
    # an existing passthrough path's direct RTSP source no longer matches the
    # registry URI, repoint it (remove + re-add). Transcode paths carry "publisher"
    # here (their upstream lives in runOnDemand), so they're left untouched.
    existing = await mediamtx.existing_paths()
    live_map = await mediamtx.liveness()  # {path_name: is_live}; {} if unavailable
    sem = asyncio.Semaphore(8)

    async def ensure(name: str, uri: str, *, repoint: bool = False):
        async with sem:
            with contextlib.suppress(Exception):
                if repoint:
                    await mediamtx.remove_path(name)
                await mediamtx.ensure_path(name, uri)

    tasks = []
    sources = []
    for s in raw:
        name = mediamtx.path_name(s.get("id"))
        uri = s.get("uri") or ""
        cur = existing.get(name)
        if cur is None:
            tasks.append(ensure(name, uri))
        elif cur.startswith("rtsp://") and cur != uri:
            tasks.append(ensure(name, uri, repoint=True))
        sources.append(_source_view(s, name, live_map.get(name)))
    if tasks:
        await asyncio.gather(*tasks)
    return {"sources": sources}


@router.post("/api/sources", response_model=Source)
async def create_source(body: SourceCreate):
    created = await grpc_clients["registry"].CreateSource(
        source_pb2.CreateSourceRequest(source=build_source(body.model_dump(exclude_none=True)))
    )
    s = to_dict(created).get("source", to_dict(created))
    # Create the MediaMTX path so the new source shows up on the wall immediately.
    name = mediamtx.path_name(s.get("id"))
    with contextlib.suppress(Exception):
        await mediamtx.ensure_path(name, s.get("uri") or "")
    return _source_view(s, name)


@router.delete("/api/sources/{source_id:path}", response_model=SourceDeleted)
async def delete_source(source_id: str):
    await grpc_clients["registry"].DeleteSource(source_pb2.DeleteSourceRequest(id=source_id))
    with contextlib.suppress(Exception):
        await mediamtx.remove_path(mediamtx.path_name(source_id))
    return {"id": source_id, "deleted": True}
