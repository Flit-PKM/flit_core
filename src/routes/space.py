from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from auth.dependencies import get_current_active_user
from database.session import get_async_session
from exceptions import ValidationError
from models.user import User
from schemas.space import (
    SpaceCreate,
    SpaceFileListItem,
    SpaceFilePatch,
    SpaceFileRead,
    SpaceImportResult,
    SpaceLinkRead,
    SpaceLinksRead,
    SpaceRead,
    SpaceRelationshipRead,
    SpaceRename,
    SpaceSearchHit,
    SpaceSuggestionRead,
    SpaceSuggestionResult,
    SpaceTagCount,
    SpaceTagRename,
)
from service.space_files import (
    append_note,
    create_space,
    delete_file,
    delete_owned_tag,
    delete_space,
    export_owned_space,
    get_owned_file,
    get_owned_space,
    list_owned_files,
    list_owned_tags,
    list_spaces,
    put_file,
    rename_owned_tag,
    resolve_space_ref,
    rename_file,
    rename_space,
    set_color,
    set_pinned,
    tags_for_files,
)
from service.space_index import file_links
from service.space_import import import_markdown_export_zip
from service.space_parse import decode_note_bytes
from service.space_search import search_owned
from service.space_suggestions import (
    accept_suggestion,
    get_owned_suggestion,
    list_suggestions,
    reject_suggestion,
    suggestion_reads,
)

router = APIRouter(prefix="/v1", tags=["spaces"])


def _file_list_item(row, tags: list[str]) -> SpaceFileListItem:
    return SpaceFileListItem(
        id=row.id,
        space_id=row.space_id,
        path=row.path,
        content_sha256=row.content_sha256,
        rev=row.rev,
        byte_size=row.byte_size,
        pinned=row.pinned,
        color=row.color,
        updated_at=row.updated_at,
        tags=tags,
    )


async def _file_read(db: AsyncSession, row) -> SpaceFileRead:
    tags = (await tags_for_files(db, [row.id]))[row.id]
    item = _file_list_item(row, tags)
    return SpaceFileRead(**item.model_dump(), content=decode_note_bytes(row.raw_bytes))


def _link_read(link) -> SpaceLinkRead:
    return SpaceLinkRead(
        link_kind=link.link_kind,
        raw_target=link.raw_target,
        target_file_id=link.target_file_id,
        subpath=link.subpath,
        alias=link.alias,
        origin=link.origin,
        source_file_id=link.source_file_id,
    )


def _links_read(data) -> SpaceLinksRead:
    return SpaceLinksRead(
        outgoing=[_link_read(link) for link in data["outgoing"]],
        backlinks=[_link_read(link) for link in data["backlinks"]],
        relationships=[
            SpaceRelationshipRead(
                id=rel.id,
                rel_type=rel.rel_type,
                source_file_id=rel.source_file_id,
                target_file_id=rel.target_file_id,
                raw_target=rel.raw_target,
            )
            for rel in data["relationships"]
        ],
        inverse_relationships=[
            SpaceRelationshipRead(**item) for item in data["inverse_relationships"]
        ],
    )


@router.get("/spaces", response_model=list[SpaceRead])
async def spaces_list(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await list_spaces(db, current_user.id)


@router.post("/spaces", response_model=SpaceRead, status_code=status.HTTP_201_CREATED)
async def spaces_create(
    body: SpaceCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await create_space(db, current_user.id, body.name.strip())


@router.patch("/spaces/{space_id}", response_model=SpaceRead)
async def spaces_rename(
    space_id: str,
    body: SpaceRename,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await rename_space(db, space_id, current_user.id, body.name)


@router.delete("/spaces/{space_id}", status_code=status.HTTP_204_NO_CONTENT)
async def spaces_delete(
    space_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await delete_space(db, space_id, current_user.id)


@router.post("/files", response_model=SpaceFileRead, status_code=status.HTTP_201_CREATED)
async def files_create(
    request: Request,
    path: str = Query(...),
    space_id: str | None = Query(None),
    file_id: str | None = Query(None),
    follows: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    raw = await request.body()
    if follows:
        followed = await get_owned_file(db, follows, current_user.id)
        if space_id:
            space = await resolve_space_ref(db, current_user.id, space_id)
            if space.id != followed.space_id:
                raise ValidationError("follows must be in the same space")
        else:
            space = await get_owned_space(db, followed.space_id, current_user.id)
        row = await append_note(db, space.id, follows, path, raw or None, file_id=file_id)
    else:
        space = await resolve_space_ref(db, current_user.id, space_id)
        row = await put_file(db, space.id, path, raw, file_id=file_id)
    return await _file_read(db, row)


@router.get("/spaces/{space_id}/export")
async def space_export(
    space_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    name, data = await export_owned_space(db, space_id, current_user.id)
    filename = f"{name}.zip"
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f"attachment; filename=\"{filename.replace(chr(34), '')}\"; "
                f"filename*=UTF-8''{quote(filename)}"
            )
        },
    )


@router.post("/spaces/{space_id}/import", response_model=SpaceImportResult)
async def space_import(
    space_id: str,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_owned_space(db, space_id, current_user.id)
    data = await file.read()
    file_ids = await import_markdown_export_zip(db, space_id, data)
    return SpaceImportResult(file_ids=file_ids, imported=len(file_ids))


@router.get("/files", response_model=list[SpaceFileListItem])
async def files_list(
    space_id: str | None = Query(None),
    tag: str | None = Query(None),
    pinned: bool | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    rows = await list_owned_files(
        db, current_user.id, space_id=space_id, tag=tag, pinned=pinned
    )
    tags = await tags_for_files(db, [row.id for row in rows])
    return [_file_list_item(row, tags[row.id]) for row in rows]


@router.get("/files/{file_id}", response_model=SpaceFileRead)
async def files_read(
    file_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await _file_read(db, await get_owned_file(db, file_id, current_user.id))


@router.put("/files/{file_id}", response_model=SpaceFileRead)
async def files_write(
    file_id: str,
    request: Request,
    base_sha256: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    current = await get_owned_file(db, file_id, current_user.id)
    raw = await request.body()
    row = await put_file(
        db,
        current.space_id,
        current.path,
        raw,
        file_id=file_id,
        base_sha256=base_sha256,
    )
    return await _file_read(db, row)


@router.patch("/files/{file_id}", response_model=SpaceFileRead)
async def files_patch(
    file_id: str,
    body: SpaceFilePatch,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    row = await get_owned_file(db, file_id, current_user.id)
    data = body.model_dump(exclude_unset=True)
    if not data:
        raise ValidationError("path, pinned, or color is required")
    if "path" in data and data["path"] is not None:
        row = await rename_file(db, row.space_id, file_id, data["path"])
    if "pinned" in data and data["pinned"] is not None:
        row = await set_pinned(db, file_id, current_user.id, data["pinned"])
    if "color" in data:
        row = await set_color(db, file_id, current_user.id, data["color"])
    return await _file_read(db, row)


@router.delete("/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def files_delete(
    file_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    row = await get_owned_file(db, file_id, current_user.id)
    await delete_file(db, row.space_id, file_id)


@router.get("/files/{file_id}/links", response_model=SpaceLinksRead)
async def links_read(
    file_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    row = await get_owned_file(db, file_id, current_user.id)
    return _links_read(await file_links(db, row.space_id, file_id))


@router.get("/files/{file_id}/suggestions", response_model=list[SpaceSuggestionRead])
async def suggestions_list(
    file_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    row = await get_owned_file(db, file_id, current_user.id)
    return await suggestion_reads(db, await list_suggestions(db, row.space_id, file_id))


@router.get("/search", response_model=list[SpaceSearchHit])
async def files_search(
    q: str = Query(..., min_length=1),
    space_id: str | None = Query(None),
    tag: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await search_owned(db, current_user.id, q, space_id, tag=tag)


@router.post("/suggestions/{suggestion_id}/accept", response_model=SpaceSuggestionResult)
async def suggestions_accept(
    suggestion_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    suggestion = await get_owned_suggestion(db, suggestion_id, current_user.id)
    return await accept_suggestion(db, suggestion.space_id, suggestion_id)


@router.get("/tags", response_model=list[SpaceTagCount])
async def tags_list(
    space_id: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await list_owned_tags(db, current_user.id, space_id)


@router.patch("/tags/{tag:path}", response_model=SpaceTagCount)
async def tags_rename(
    tag: str,
    body: SpaceTagRename,
    space_id: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await rename_owned_tag(db, current_user.id, tag, body.name, space_id)


@router.delete("/tags/{tag:path}", status_code=status.HTTP_204_NO_CONTENT)
async def tags_delete(
    tag: str,
    space_id: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await delete_owned_tag(db, current_user.id, tag, space_id)


@router.post("/suggestions/{suggestion_id}/reject", response_model=SpaceSuggestionResult)
async def suggestions_reject(
    suggestion_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    suggestion = await get_owned_suggestion(db, suggestion_id, current_user.id)
    return await reject_suggestion(db, suggestion.space_id, suggestion_id)
