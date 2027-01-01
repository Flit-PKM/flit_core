from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from auth.dependencies import get_current_active_user
from database.session import get_async_session
from exceptions import ValidationError
from models.user import User
from schemas.vault import (
    VaultCreate,
    VaultFileListItem,
    VaultFilePatch,
    VaultFileRead,
    VaultImportResult,
    VaultLinkRead,
    VaultLinksRead,
    VaultRead,
    VaultRelationshipRead,
    VaultRename,
    VaultSearchHit,
    VaultSuggestionRead,
    VaultSuggestionResult,
    VaultTagCount,
    VaultTagRename,
)
from service.vault_files import (
    append_note,
    create_vault,
    delete_file,
    delete_owned_tag,
    delete_vault,
    get_owned_file,
    get_owned_vault,
    list_owned_files,
    list_owned_tags,
    list_vaults,
    put_file,
    rename_owned_tag,
    resolve_vault_ref,
    rename_file,
    rename_vault,
    set_color,
    set_pinned,
    tags_for_files,
)
from service.vault_index import file_links
from service.vault_import import import_markdown_export_zip
from service.vault_parse import decode_note_bytes
from service.vault_search import search_owned
from service.vault_suggestions import (
    accept_suggestion,
    get_owned_suggestion,
    list_suggestions,
    reject_suggestion,
    suggestion_reads,
)

router = APIRouter(prefix="/v1", tags=["vaults"])


def _file_list_item(row, tags: list[str]) -> VaultFileListItem:
    return VaultFileListItem(
        id=row.id,
        vault_id=row.vault_id,
        path=row.path,
        content_sha256=row.content_sha256,
        rev=row.rev,
        byte_size=row.byte_size,
        pinned=row.pinned,
        color=row.color,
        updated_at=row.updated_at,
        tags=tags,
    )


async def _file_read(db: AsyncSession, row) -> VaultFileRead:
    tags = (await tags_for_files(db, [row.id]))[row.id]
    item = _file_list_item(row, tags)
    return VaultFileRead(**item.model_dump(), content=decode_note_bytes(row.raw_bytes))


def _link_read(link) -> VaultLinkRead:
    return VaultLinkRead(
        link_kind=link.link_kind,
        raw_target=link.raw_target,
        target_file_id=link.target_file_id,
        subpath=link.subpath,
        alias=link.alias,
        origin=link.origin,
        source_file_id=link.source_file_id,
    )


def _links_read(data) -> VaultLinksRead:
    return VaultLinksRead(
        outgoing=[_link_read(link) for link in data["outgoing"]],
        backlinks=[_link_read(link) for link in data["backlinks"]],
        relationships=[
            VaultRelationshipRead(
                id=rel.id,
                rel_type=rel.rel_type,
                source_file_id=rel.source_file_id,
                target_file_id=rel.target_file_id,
                raw_target=rel.raw_target,
            )
            for rel in data["relationships"]
        ],
        inverse_relationships=[
            VaultRelationshipRead(**item) for item in data["inverse_relationships"]
        ],
    )


@router.get("/vaults", response_model=list[VaultRead])
async def vaults_list(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await list_vaults(db, current_user.id)


@router.post("/vaults", response_model=VaultRead, status_code=status.HTTP_201_CREATED)
async def vaults_create(
    body: VaultCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await create_vault(db, current_user.id, body.name.strip())


@router.patch("/vaults/{vault_id}", response_model=VaultRead)
async def vaults_rename(
    vault_id: str,
    body: VaultRename,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await rename_vault(db, vault_id, current_user.id, body.name)


@router.delete("/vaults/{vault_id}", status_code=status.HTTP_204_NO_CONTENT)
async def vaults_delete(
    vault_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await delete_vault(db, vault_id, current_user.id)


@router.post("/files", response_model=VaultFileRead, status_code=status.HTTP_201_CREATED)
async def files_create(
    request: Request,
    path: str = Query(...),
    vault_id: str | None = Query(None),
    file_id: str | None = Query(None),
    follows: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    raw = await request.body()
    if follows:
        followed = await get_owned_file(db, follows, current_user.id)
        if vault_id:
            vault = await resolve_vault_ref(db, current_user.id, vault_id)
            if vault.id != followed.vault_id:
                raise ValidationError("follows must be in the same vault")
        else:
            vault = await get_owned_vault(db, followed.vault_id, current_user.id)
        row = await append_note(db, vault.id, follows, path, raw or None, file_id=file_id)
    else:
        vault = await resolve_vault_ref(db, current_user.id, vault_id)
        row = await put_file(db, vault.id, path, raw, file_id=file_id)
    return await _file_read(db, row)


@router.post("/vaults/{vault_id}/import", response_model=VaultImportResult)
async def vault_import(
    vault_id: str,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_owned_vault(db, vault_id, current_user.id)
    data = await file.read()
    file_ids = await import_markdown_export_zip(db, vault_id, data)
    return VaultImportResult(file_ids=file_ids, imported=len(file_ids))


@router.get("/files", response_model=list[VaultFileListItem])
async def files_list(
    vault_id: str | None = Query(None),
    tag: str | None = Query(None),
    pinned: bool | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    rows = await list_owned_files(
        db, current_user.id, vault_id=vault_id, tag=tag, pinned=pinned
    )
    tags = await tags_for_files(db, [row.id for row in rows])
    return [_file_list_item(row, tags[row.id]) for row in rows]


@router.get("/files/{file_id}", response_model=VaultFileRead)
async def files_read(
    file_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await _file_read(db, await get_owned_file(db, file_id, current_user.id))


@router.put("/files/{file_id}", response_model=VaultFileRead)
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
        current.vault_id,
        current.path,
        raw,
        file_id=file_id,
        base_sha256=base_sha256,
    )
    return await _file_read(db, row)


@router.patch("/files/{file_id}", response_model=VaultFileRead)
async def files_patch(
    file_id: str,
    body: VaultFilePatch,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    row = await get_owned_file(db, file_id, current_user.id)
    data = body.model_dump(exclude_unset=True)
    if not data:
        raise ValidationError("path, pinned, or color is required")
    if "path" in data and data["path"] is not None:
        row = await rename_file(db, row.vault_id, file_id, data["path"])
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
    await delete_file(db, row.vault_id, file_id)


@router.get("/files/{file_id}/links", response_model=VaultLinksRead)
async def links_read(
    file_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    row = await get_owned_file(db, file_id, current_user.id)
    return _links_read(await file_links(db, row.vault_id, file_id))


@router.get("/files/{file_id}/suggestions", response_model=list[VaultSuggestionRead])
async def suggestions_list(
    file_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    row = await get_owned_file(db, file_id, current_user.id)
    return await suggestion_reads(db, await list_suggestions(db, row.vault_id, file_id))


@router.get("/search", response_model=list[VaultSearchHit])
async def files_search(
    q: str = Query(..., min_length=1),
    vault_id: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await search_owned(db, current_user.id, q, vault_id)


@router.post("/suggestions/{suggestion_id}/accept", response_model=VaultSuggestionResult)
async def suggestions_accept(
    suggestion_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    suggestion = await get_owned_suggestion(db, suggestion_id, current_user.id)
    return await accept_suggestion(db, suggestion.vault_id, suggestion_id)


@router.get("/tags", response_model=list[VaultTagCount])
async def tags_list(
    vault_id: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await list_owned_tags(db, current_user.id, vault_id)


@router.patch("/tags/{tag:path}", response_model=VaultTagCount)
async def tags_rename(
    tag: str,
    body: VaultTagRename,
    vault_id: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await rename_owned_tag(db, current_user.id, tag, body.name, vault_id)


@router.delete("/tags/{tag:path}", status_code=status.HTTP_204_NO_CONTENT)
async def tags_delete(
    tag: str,
    vault_id: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await delete_owned_tag(db, current_user.id, tag, vault_id)


@router.post("/suggestions/{suggestion_id}/reject", response_model=VaultSuggestionResult)
async def suggestions_reject(
    suggestion_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    suggestion = await get_owned_suggestion(db, suggestion_id, current_user.id)
    return await reject_suggestion(db, suggestion.vault_id, suggestion_id)
