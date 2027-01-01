#!/usr/bin/env python3
"""Import a Flit markdown-export ZIP into an existing vault.

Run from the project root:
  uv run python scripts/import_vault_export.py <vault_id> <zip_path>
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

_root = Path(__file__).resolve().parent.parent
_src = _root / "src"
if str(_src) not in sys.path:
    sys.path.insert(0, str(_src))


async def _main(vault_id: str, zip_path: str) -> None:
    from database.engine import AsyncSessionFactory
    from service.vault_import import import_markdown_export_zip

    data = Path(zip_path).read_bytes()
    async with AsyncSessionFactory() as session:
        file_ids = await import_markdown_export_zip(session, vault_id, data)
        await session.commit()
    print(f"Imported {len(file_ids)} note(s) into vault {vault_id}")


def main() -> None:
    if len(sys.argv) != 3:
        print("usage: import_vault_export.py <vault_id> <zip_path>", file=sys.stderr)
        sys.exit(2)
    asyncio.run(_main(sys.argv[1], sys.argv[2]))


if __name__ == "__main__":
    main()
