"""The text of a page, rendered from its tree of blocks, and files in blocks."""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.notion.http import MAX_PAGE_SIZE, NotionHttp
from app.domains.connectors.providers.notion.normalizer import (
    NOTION_FILE_BLOCK_TYPES,
    render_blocks_to_text,
)


class NotionContent(NotionHttp):
    async def _get_block_children(
        self,
        *,
        access_token: str,
        block_id: str,
        max_results: int = 100,
    ) -> list[dict[str, Any]]:
        data = await self._get_json(
            access_token=access_token,
            path=f"/blocks/{block_id}/children",
            params={"page_size": min(max_results, MAX_PAGE_SIZE)},
        )
        return [b for b in (data.get("results") or []) if isinstance(b, dict)]

    async def _render_page_to_text(
        self,
        *,
        access_token: str,
        page_id: str,
        max_depth: int,
    ) -> tuple[bytes, str, str] | None:
        blocks = await self._collect_blocks_recursive(
            access_token=access_token,
            block_id=page_id,
            current_depth=0,
            max_depth=max_depth,
        )
        if not blocks:
            return None
        text = render_blocks_to_text(blocks)
        if not text.strip():
            return None
        return text.encode("utf-8"), f"{page_id}.txt", "text/plain"

    async def _collect_blocks_recursive(
        self,
        *,
        access_token: str,
        block_id: str,
        current_depth: int,
        max_depth: int,
    ) -> list[dict[str, Any]]:
        if current_depth > max_depth:
            return []

        blocks = await self._all_results(
            access_token=access_token,
            path=f"/blocks/{block_id}/children",
            params={"page_size": MAX_PAGE_SIZE},
        )

        # Recursively attach children for blocks that have them
        if current_depth < max_depth:
            for block in blocks:
                if block.get("has_children"):
                    block["_children"] = await self._collect_blocks_recursive(
                        access_token=access_token,
                        block_id=block["id"],
                        current_depth=current_depth + 1,
                        max_depth=max_depth,
                    )

        return blocks

    async def _download_block_file(
        self,
        *,
        access_token: str,
        block_id: str,
    ) -> tuple[bytes, str, str] | None:
        block = await self._get_json(
            access_token=access_token,
            path=f"/blocks/{block_id}",
        )
        block_type = block.get("type", "")
        if block_type not in NOTION_FILE_BLOCK_TYPES:
            return None

        file_obj = block.get(block_type) or {}
        hosted_url = (file_obj.get("file") or {}).get("url", "")
        external_url = (file_obj.get("external") or {}).get("url", "")
        url = hosted_url or external_url
        if not url.startswith("http"):
            return None

        file_name = file_obj.get("name") or f"{block_type}-{block_id}"
        if "." not in file_name:
            ext = ".pdf" if block_type == "pdf" else ".bin"
            file_name = f"{file_name}{ext}"

        mime_type = "application/pdf" if block_type == "pdf" else "application/octet-stream"
        content = await self._download_bytes(url)
        return content, file_name, mime_type
