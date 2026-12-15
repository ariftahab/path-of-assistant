from __future__ import annotations

import json
import logging
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from app.agent import stream_poe2_chat
from app.cache import cache
from app.config import get_settings
from app.item_parser import parse_poe2_items
from app.mobalytics_parser import fetch_and_parse_mobalytics_build
from app.passive_tree import get_passive_tree
from app.pob_parser import (
    find_local_pob2_builds,
    import_local_pob2_xml,
    import_pob2_build,
)
from app.sessions import session_store

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    await cache.close()


app = FastAPI(
    title="PoE 2 Live Build & Wiki Assistant API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=0, max_length=200000)


MAX_ATTACHED_IMAGES = 4
MAX_IMAGE_DATA_URL_CHARS = 12_000_000  # ~9MB decoded, well above a screenshot


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(..., min_length=1, max_length=2000)
    mode: Literal["auto", "fast", "deep"] = "auto"
    sources_mode: Literal["full", "wiki_only"] = "wiki_only"
    session_id: str | None = None
    attached_elements: list[dict] | None = None
    loaded_build: dict | None = None
    images: list[str] | None = Field(default=None, max_length=MAX_ATTACHED_IMAGES)

    @field_validator("images")
    @classmethod
    def _validate_images(cls, value: list[str] | None) -> list[str] | None:
        if not value:
            return value
        for data_url in value:
            if len(data_url) > MAX_IMAGE_DATA_URL_CHARS:
                raise ValueError("Attached image is too large.")
            if not data_url.startswith("data:image/"):
                raise ValueError("Attached image must be a data: URL.")
        return value


class ParseMobalyticsRequest(BaseModel):
    url: str = Field(..., min_length=10, max_length=500)
    session_id: str | None = None


class ImportPoBRequest(BaseModel):
    code_or_url: str = Field(..., min_length=10, max_length=150000)
    session_id: str | None = None


class SyncLocalPoBRequest(BaseModel):
    file_path: str | None = None
    session_id: str | None = None


class CreateSessionRequest(BaseModel):
    title: str = "New Build Session"
    character_memory: dict | None = None
    env_key: str = "general"
    env_title: str = "General"
    loaded_build: dict | None = None


class UpdateSessionRequest(BaseModel):
    title: str | None = None
    character_memory: dict | None = None
    env_key: str | None = None
    env_title: str | None = None
    loaded_build: dict | None = None


class ParseItemRequest(BaseModel):
    raw_text: str = Field(..., min_length=1, max_length=20000)


@app.get("/api/health")
async def health():
    tree = get_passive_tree()
    active_bin = settings.active_cli_bin()
    return {
        "status": "ok",
        "backend_engine": f"{settings.cli_provider}-cli",
        "cli_provider": settings.cli_provider,
        "cli_bin": active_bin,
        "cli_found": bool(shutil.which(active_bin)),
        "agy_cli_found": bool(shutil.which(settings.agy_bin)),
        "tavily_configured": bool(settings.tavily_api_key),
        "redis_configured": bool(settings.redis_url),
        "passive_tree": {
            "version": tree.version,
            "nodes": len(tree.nodes),
        },
        "models": settings.active_cli_models(),
    }


@app.get("/api/passive-tree/layout")
async def passive_tree_layout_endpoint():
    """Return compact x/y coordinates, types, and edges for the interactive PoE 2 Passive Skill Tree canvas."""
    tree = get_passive_tree()
    nodes_out = []
    edges_out = []
    seen_edges: set[tuple[str, str]] = set()
    valid_ids: set[str] = set()

    for nid, n in tree.nodes.items():
        if n.get("isOnlyImage") or n.get("ascendancyName"):
            continue
        x, y = n.get("x"), n.get("y")
        if x is None or y is None:
            continue
        valid_ids.add(nid)
        ntype = (
            "keystone"
            if n.get("isKeystone")
            else (
                "notable"
                if n.get("isNotable")
                else (
                    "jewel"
                    if n.get("isJewelSocket")
                    else ("start" if n.get("classesStart") else "small")
                )
            )
        )
        nodes_out.append(
            {
                "id": nid,
                "x": x,
                "y": y,
                "t": ntype,
                "n": n.get("name") or "",
                "s": (n.get("stats") or [])[:4],
            }
        )

    for nid in valid_ids:
        for nb in tree.nodes[nid].get("neighbors") or []:
            if nb not in valid_ids:
                continue
            edge = (nid, nb) if nid < nb else (nb, nid)
            if edge not in seen_edges:
                seen_edges.add(edge)
                edges_out.append([edge[0], edge[1]])

    return {
        "version": tree.version,
        "nodes": nodes_out,
        "edges": edges_out,
    }


@app.post("/api/parse-item")
async def parse_item_endpoint(req: ParseItemRequest):
    items = parse_poe2_items(req.raw_text)
    return {"count": len(items), "items": items}


@app.get("/api/sessions")
async def list_sessions_endpoint():
    return {"sessions": session_store.list_sessions()}


@app.post("/api/sessions")
async def create_session_endpoint(req: CreateSessionRequest):
    return session_store.create_session(
        title=req.title,
        character_memory=req.character_memory,
        env_key=req.env_key,
        env_title=req.env_title,
        loaded_build=req.loaded_build,
    )


@app.get("/api/sessions/{session_id}")
async def get_session_endpoint(session_id: str):
    session = session_store.get_session(session_id, include_messages=True, include_build=True)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


@app.patch("/api/sessions/{session_id}")
async def update_session_endpoint(session_id: str, req: UpdateSessionRequest):
    session = session_store.update_session(
        session_id,
        title=req.title,
        character_memory=req.character_memory,
        env_key=req.env_key,
        env_title=req.env_title,
        loaded_build=req.loaded_build,
    )
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


@app.delete("/api/sessions/{session_id}")
async def delete_session_endpoint(session_id: str):
    deleted = session_store.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"deleted": True}


@app.get("/api/pob/local-builds")
async def list_local_pob_builds_endpoint():
    return {"builds": find_local_pob2_builds()}


@app.post("/api/pob/sync-local")
async def sync_local_pob_endpoint(req: SyncLocalPoBRequest):
    try:
        build = await import_local_pob2_xml(file_path=req.file_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to read PoB2 file: {exc}")

    v0 = build["variants"][0] if build.get("variants") else {}
    passives = v0.get("passives") or {}
    mem = {
        "class_name": build.get("class_name") or "",
        "ascendancy": build.get("ascendancy") or "",
        "level_or_stage": f"Lv {build['level']}" if build.get("level") else "",
        "main_skills": [s["name"] for s in (v0.get("skills") or [])[:6]],
        "equipped_items": [
            {
                "name": it["name"],
                "base_type": it.get("item_class") or "",
                "rarity": it.get("rarity") or "",
                "mods": (it.get("modifiers") or [])[:6],
            }
            for it in (v0.get("items") or [])
        ],
        "passive_nodes": (
            [k["name"] for k in (passives.get("keystones") or [])]
            + [n["name"] for n in (passives.get("notables") or [])[:20]]
        ),
        "notes": build.get("guide_notes") or "",
    }

    env_key = build["url"]
    env_title = build["title"]

    # Update active session IN PLACE (preserving chat history!) if it belongs to this PoB2 env or is empty general
    updated_session = None
    if req.session_id:
        existing = session_store.get_session(req.session_id, include_messages=True, include_build=False)
        if existing and (
            existing["env_key"] == env_key
            or existing["env_key"].startswith("pob2")
            or (existing["env_key"] == "general" and len(existing.get("messages") or []) == 0)
        ):
            merged_mem = {**existing["character_memory"], **mem}
            updated_session = session_store.update_session(
                req.session_id,
                character_memory=merged_mem,
                env_key=env_key,
                env_title=env_title,
                loaded_build=build,
            )

    if updated_session is None:
        updated_session = session_store.create_session(
            title=f"{env_title} — Character",
            character_memory=mem,
            env_key=env_key,
            env_title=env_title,
            loaded_build=build,
        )

    return {**build, "session": updated_session}


@app.post("/api/pob/import")
async def import_pob_endpoint(req: ImportPoBRequest):
    try:
        build = await import_pob2_build(req.code_or_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        logger.exception("PoB2 import failed")
        raise HTTPException(status_code=502, detail="PoB2 kodu / linki okunamadı.")

    v0 = build["variants"][0] if build.get("variants") else {}
    passives = v0.get("passives") or {}
    mem = {
        "class_name": build.get("class_name") or "",
        "ascendancy": build.get("ascendancy") or "",
        "level_or_stage": f"Lv {build['level']}" if build.get("level") else "",
        "main_skills": [s["name"] for s in (v0.get("skills") or [])[:6]],
        "equipped_items": [
            {
                "name": it["name"],
                "base_type": it.get("item_class") or "",
                "rarity": it.get("rarity") or "",
                "mods": (it.get("modifiers") or [])[:6],
            }
            for it in (v0.get("items") or [])
        ],
        "passive_nodes": (
            [k["name"] for k in (passives.get("keystones") or [])]
            + [n["name"] for n in (passives.get("notables") or [])[:20]]
        ),
        "notes": build.get("guide_notes") or "",
    }

    env_key = build["url"]
    env_title = build["title"]
    created_session = session_store.create_session(
        title=f"{env_title} — Karakter",
        character_memory=mem,
        env_key=env_key,
        env_title=env_title,
        loaded_build=build,
    )
    return {**build, "session": created_session}


@app.post("/api/mobalytics/parse")
async def parse_mobalytics_endpoint(req: ParseMobalyticsRequest):
    try:
        build = await fetch_and_parse_mobalytics_build(req.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Mobalytics sayfası okunamadı: {exc}")

    # Create or attach an isolated Environment for this Mobalytics build URL!
    env_key = build["url"]
    env_title = build["title"]
    created_session = None

    if req.session_id:
        existing = session_store.get_session(req.session_id, include_messages=True, include_build=False)
        # If current session is empty & general, bind it to this build environment;
        # otherwise create a brand-new isolated session under this build's environment so builds NEVER mix!
        if existing and existing["env_key"] == "general" and len(existing.get("messages") or []) == 0:
            created_session = session_store.update_session(
                req.session_id,
                title=f"{env_title} — Sohbet 1",
                env_key=env_key,
                env_title=env_title,
                loaded_build=build,
            )
        else:
            created_session = session_store.create_session(
                title=f"{env_title} — Yeni Sohbet",
                env_key=env_key,
                env_title=env_title,
                loaded_build=build,
            )
    else:
        created_session = session_store.create_session(
            title=f"{env_title} — Sohbet 1",
            env_key=env_key,
            env_title=env_title,
            loaded_build=build,
        )

    return {**build, "session": created_session}


@app.post("/api/chat")
async def chat_endpoint(req: ChatRequest):
    history = [m.model_dump() for m in req.messages]

    async def event_generator():
        async for event in stream_poe2_chat(
            history=history,
            mode=req.mode,
            sources_mode=req.sources_mode,
            session_id=req.session_id,
            attached_elements=req.attached_elements,
            loaded_build=req.loaded_build,
            images=req.images,
        ):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# Serve static exported Next.js frontend when running as a single-server desktop app
FRONTEND_OUT_DIR = Path(__file__).resolve().parent.parent.parent / "frontend" / "out"
if FRONTEND_OUT_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_OUT_DIR), html=True), name="frontend")
