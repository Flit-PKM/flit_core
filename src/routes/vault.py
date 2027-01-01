from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from auth.dependencies import get_current_active_user
from database.session import get_async_session
from models.user import User
from schemas.vault import (
    VaultCreate,
    VaultFileListItem,
    VaultFileRead,
    VaultFileRename,
    VaultImportResult,
    VaultLinkRead,
    VaultLinksRead,
    VaultRead,
    VaultRelationshipRead,
    VaultRename,
    VaultSearchHit,
    VaultSuggestionRead,
    VaultSuggestionResult,
)
from service.vault_files import (
    append_note,
    create_vault,
    delete_file,
    delete_vault,
    get_file,
    get_file_by_path,
    get_owned_vault,
    list_files,
    list_vaults,
    put_file,
    rename_file,
    rename_vault,
)
from service.vault_index import file_links
from service.vault_import import import_markdown_export_zip
from service.vault_parse import decode_note_bytes
from service.vault_search import search_vault
from service.vault_suggestions import accept_suggestion, list_suggestions, reject_suggestion

router = APIRouter(prefix="/v1/vaults", tags=["vaults"])


def _file_read(row) -> VaultFileRead:
    return VaultFileRead(
        id=row.id,
        path=row.path,
        content_sha256=row.content_sha256,
        rev=row.rev,
        byte_size=row.byte_size,
        content=decode_note_bytes(row.raw_bytes),
    )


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


@router.get("", response_model=list[VaultRead])
async def vaults_list(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await list_vaults(db, current_user.id)


@router.post("", response_model=VaultRead, status_code=status.HTTP_201_CREATED)
async def vaults_create(
    body: VaultCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await create_vault(db, current_user.id, body.name.strip())


@router.patch("/{vault_id}", response_model=VaultRead)
async def vaults_rename(
    vault_id: str,
    body: VaultRename,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await rename_vault(db, vault_id, current_user.id, body.name)


@router.delete("/{vault_id}", status_code=status.HTTP_204_NO_CONTENT)
async def vaults_delete(
    vault_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await delete_vault(db, vault_id, current_user.id)


@router.get("/{vault_id}/files")
async def files_list(
    vault_id: str,
    path: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_owned_vault(db, vault_id, current_user.id)
    if path:
        return _file_read(await get_file_by_path(db, vault_id, path))
    rows = await list_files(db, vault_id)
    return [VaultFileListItem.model_validate(row) for row in rows]


@router.get("/{vault_id}/files/{file_id}", response_model=VaultFileRead)
async def files_read(
    vault_id: str,
    file_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_owned_vault(db, vault_id, current_user.id)
    return _file_read(await get_file(db, vault_id, file_id))


@router.post("/{vault_id}/files", response_model=VaultFileRead, status_code=status.HTTP_201_CREATED)
async def files_create(
    vault_id: str,
    request: Request,
    path: str = Query(...),
    file_id: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_owned_vault(db, vault_id, current_user.id)
    raw = await request.body()
    row = await put_file(db, vault_id, path, raw, file_id=file_id)
    return _file_read(row)


@router.put("/{vault_id}/files/{file_id}", response_model=VaultFileRead)
async def files_write(
    vault_id: str,
    file_id: str,
    request: Request,
    base_sha256: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_owned_vault(db, vault_id, current_user.id)
    current = await get_file(db, vault_id, file_id)
    raw = await request.body()
    row = await put_file(
        db,
        vault_id,
        current.path,
        raw,
        file_id=file_id,
        base_sha256=base_sha256,
    )
    return _file_read(row)


@router.patch("/{vault_id}/files/{file_id}", response_model=VaultFileRead)
async def files_rename(
    vault_id: str,
    file_id: str,
    body: VaultFileRename,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_owned_vault(db, vault_id, current_user.id)
    row = await rename_file(db, vault_id, file_id, body.path)
    return _file_read(row)


@router.delete("/{vault_id}/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def files_delete(
    vault_id: str,
    file_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_owned_vault(db, vault_id, current_user.id)
    await delete_file(db, vault_id, file_id)


@router.post(
    "/{vault_id}/files/{file_id}/append",
    response_model=VaultFileRead,
    status_code=status.HTTP_201_CREATED,
)
async def files_append(
    vault_id: str,
    file_id: str,
    request: Request,
    path: str = Query(...),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_owned_vault(db, vault_id, current_user.id)
    raw = await request.body()
    row = await append_note(db, vault_id, file_id, path, raw or None)
    return _file_read(row)


@router.get("/{vault_id}/links/{file_id}", response_model=VaultLinksRead)
async def links_read(
    vault_id: str,
    file_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_owned_vault(db, vault_id, current_user.id)
    await get_file(db, vault_id, file_id)
    data = await file_links(db, vault_id, file_id)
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


@router.get("/{vault_id}/search", response_model=list[VaultSearchHit])
async def vault_search(
    vault_id: str,
    q: str = Query(..., min_length=1),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_owned_vault(db, vault_id, current_user.id)
    return await search_vault(db, vault_id, q)


@router.get("/{vault_id}/suggestions", response_model=list[VaultSuggestionRead])
async def suggestions_list(
    vault_id: str,
    file_id: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_owned_vault(db, vault_id, current_user.id)
    return await list_suggestions(db, vault_id, file_id)


@router.post("/{vault_id}/suggestions/{suggestion_id}/accept", response_model=VaultSuggestionResult)
async def suggestions_accept(
    vault_id: str,
    suggestion_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_owned_vault(db, vault_id, current_user.id)
    return await accept_suggestion(db, vault_id, suggestion_id)


@router.post("/{vault_id}/suggestions/{suggestion_id}/reject", response_model=VaultSuggestionResult)
async def suggestions_reject(
    vault_id: str,
    suggestion_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_owned_vault(db, vault_id, current_user.id)
    return await reject_suggestion(db, vault_id, suggestion_id)


@router.post("/{vault_id}/import", response_model=VaultImportResult)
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
