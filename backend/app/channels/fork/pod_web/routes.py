"""POD 网页端接口（``/api/fork/pod/*``）。会话鉴权与 CSRF 由宿主对插件路由强制；这里再只放行 POD 成员。

上传（参考图、定制照片）由前端走 ``/api/langgraph/fork/pod/…``：nginx 只在 /api/langgraph/ 上放宽到 20M、不缓冲请求体，
再改写成 /api/fork/pod/… 交给网关；/api/ 默认只有 1M。所以前端一次只传一张图。
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
from typing import Any
from urllib.parse import quote

from deerflow_extension_api import resolve_principal
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from app.channels.fork.pod_web.access import AccessDenied
from app.channels.fork.pod_web.cards import QUICK_MAX_CHARS, custom_photo, dashboard, intake, run_action, run_quick
from app.channels.fork.pod_web.feed import SCOPES, FeedUnavailable
from app.channels.fork.pod_web.feishu_assets import KEY_RE, AssetError
from app.channels.fork.pod_web.identity import Viewer
from app.channels.fork.pod_web.state import PodWebState

PREFIX = "/api/fork/pod"
_FILTER_MAX_CHARS = 40
_PRIVATE_CACHE = {"Cache-Control": "private, max-age=86400"}


class ActionBody(BaseModel):
    value: dict[str, Any]
    form_value: dict[str, Any] | None = None


class QuickBody(BaseModel):
    text: str = Field(default="", max_length=QUICK_MAX_CHARS * 2)


async def current_viewer(request: Request, state: PodWebState) -> Viewer:
    principal = resolve_principal(request)
    if principal is None or not principal.user_id:
        raise HTTPException(status_code=401, detail="请先登录")
    viewer = await state.viewers.viewer(principal.user_id, is_admin=principal.is_admin)
    if not viewer.member:
        raise HTTPException(status_code=403, detail="POD 网页端只给绑定了飞书的 POD 成员：先在飞书机器人单聊里用 /connect 绑定")
    return viewer


def content_disposition(name: str, *, attachment: bool = True) -> str:
    kind = "attachment" if attachment else "inline"
    ascii_name = name.encode("ascii", "replace").decode("ascii").replace('"', "_").replace("?", "_")
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


def present(row: dict[str, Any]) -> dict[str, Any]:
    try:
        content = json.loads(row["content_json"])
    except (TypeError, ValueError):
        content = {}
    item: dict[str, Any] = {
        "id": int(row["push_id"]),
        "ts": row["ts"],
        "kind": row["kind"],
        "title": row["title"] or "",
        "audience": row["audience"],
        "msg_type": row["msg_type"],
        "ok": bool(row["ok"]),
        "error": row["error"],
        "content": content,
    }
    if row["msg_type"] == "file":
        item["file"] = {"name": row["file_name"] or "文件", "size": row["file_size"], "key": content.get("file_key")}
    return item


def _filter(value: str | None) -> str | None:
    if value is None:
        return None
    value = " ".join(value.split())[:_FILTER_MAX_CHARS]
    return value or None


def build_router(state: PodWebState) -> APIRouter:
    router = APIRouter(prefix=PREFIX, tags=["fork-pod"])
    settings = state.settings
    upload_limit = settings.upload_max_mb * 1_000_000

    @router.get("/me")
    async def me(request: Request) -> dict[str, Any]:
        viewer = await current_viewer(request, state)
        return {
            "user_id": viewer.user_id,
            "is_admin": viewer.is_admin,
            "open_id": viewer.open_id,
            "bound": viewer.open_id is not None,
            "limits": {"upload_max_mb": settings.upload_max_mb, "upload_max_files": settings.upload_max_files, "feed_page_size": settings.feed_page_size},
        }

    @router.get("/feed")
    async def feed(
        request: Request,
        scope: str = Query("all"),
        before: int | None = Query(None, ge=1),
        after: int | None = Query(None, ge=0),
        kind: str | None = Query(None),
        q: str | None = Query(None),
        limit: int | None = Query(None, ge=1, le=100),
    ) -> dict[str, Any]:
        viewer = await current_viewer(request, state)
        if scope not in SCOPES:
            raise HTTPException(status_code=400, detail="scope 只能是 all / group / mine")
        size = limit or settings.feed_page_size
        try:
            rows = await state.feed.page(viewer, scope=scope, before=before, after=after, kind=_filter(kind), query=_filter(q), limit=size)
        except FeedUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"items": [present(row) for row in rows], "has_more": len(rows) >= size}

    @router.get("/feed/kinds")
    async def feed_kinds(request: Request, scope: str = Query("all")) -> dict[str, Any]:
        viewer = await current_viewer(request, state)
        if scope not in SCOPES:
            raise HTTPException(status_code=400, detail="scope 只能是 all / group / mine")
        try:
            return {"kinds": await state.feed.kinds(viewer, scope=scope)}
        except FeedUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @router.get("/assets/image/{key}")
    async def asset_image(request: Request, key: str) -> Response:
        viewer = await current_viewer(request, state)
        if not KEY_RE.match(key):
            raise HTTPException(status_code=404, detail="没有这张图")
        if not state.grants.allowed(viewer.user_id, key):
            try:
                owner = await state.feed.asset_owner(viewer, key)
            except FeedUnavailable:
                owner = None
            if owner is None:
                raise HTTPException(status_code=404, detail="没有这张图")
        try:
            data, mime = await state.assets.image(key)
        except AssetError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return Response(content=data, media_type=mime, headers=_PRIVATE_CACHE)

    @router.get("/assets/file/{key}")
    async def asset_file(request: Request, key: str) -> StreamingResponse:
        viewer = await current_viewer(request, state)
        if not KEY_RE.match(key):
            raise HTTPException(status_code=404, detail="没有这个文件")
        try:
            owner = await state.feed.asset_owner(viewer, key)
        except FeedUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if owner is None or owner.get("msg_type") != "file":
            raise HTTPException(status_code=404, detail="没有这个文件")
        try:
            upstream = await state.assets.file(key)
        except AssetError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        headers = {"Content-Disposition": content_disposition(owner.get("file_name") or key), "Cache-Control": "private, no-store"}
        encoded = bool(upstream.headers.get("content-encoding"))
        if upstream.headers.get("content-length") and not encoded:
            headers["Content-Length"] = upstream.headers["content-length"]
        return StreamingResponse(
            upstream.aiter_bytes() if encoded else upstream.aiter_raw(),
            media_type=upstream.headers.get("content-type") or "application/octet-stream",
            headers=headers,
            background=BackgroundTask(upstream.aclose),
        )

    @router.get("/files/{token}")
    async def local_file(request: Request, token: str, download: int = Query(0, ge=0, le=1)) -> FileResponse:
        viewer = await current_viewer(request, state)
        try:
            path, name = await asyncio.to_thread(state.signer.verify, token, viewer.user_id)
        except AccessDenied as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        headers = {"Content-Disposition": content_disposition(name, attachment=bool(download)), "Cache-Control": "private, max-age=3600"}
        return FileResponse(path, media_type=media_type, headers=headers)

    @router.get("/card/dashboard")
    async def card_dashboard(request: Request) -> dict[str, Any]:
        viewer = await current_viewer(request, state)
        card = await dashboard(state.cards_for(viewer))
        state.grants.grant(viewer.user_id, card)
        return {"card": card}

    @router.post("/card/action")
    async def card_action(request: Request, body: ActionBody) -> dict[str, Any]:
        viewer = await current_viewer(request, state)
        result = await run_action(state.cards_for(viewer), body.value, body.form_value)
        if result.get("card"):
            state.grants.grant(viewer.user_id, result["card"])
        return result

    @router.post("/quick")
    async def quick(request: Request, body: QuickBody) -> dict[str, Any]:
        viewer = await current_viewer(request, state)
        result = await run_quick(state.cards_for(viewer), body.text)
        state.grants.grant(viewer.user_id, result.get("card"))
        return result

    @router.post("/intake")
    async def intake_route(
        request: Request,
        files: list[UploadFile] = File(...),
        position: int = Form(1, ge=1),
        total: int | None = Form(None, ge=1),
    ) -> dict[str, Any]:
        viewer = await current_viewer(request, state)
        try:
            if len(files) > settings.upload_max_files:
                raise HTTPException(status_code=400, detail=f"一次最多传 {settings.upload_max_files} 张")
            return await intake(state.cards_for(viewer), [f.file for f in files], limit=upload_limit, first_position=position, total=total)
        finally:
            for upload in files:
                await upload.close()

    @router.post("/custom-photo")
    async def custom_photo_route(request: Request, text: str = Form(..., max_length=QUICK_MAX_CHARS), photo: UploadFile = File(...)) -> dict[str, Any]:
        viewer = await current_viewer(request, state)
        try:
            return await custom_photo(state.cards_for(viewer), text, photo.file, limit=upload_limit)
        finally:
            await photo.close()

    return router
