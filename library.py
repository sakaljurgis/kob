"""Operations on the article library, shared by the web pages and the MCP server."""
import re
from datetime import datetime, timezone

import epub_builder
import fetcher
from storage import Storage


class ArticleError(Exception):
    """An article could not be added. `status` is the matching HTTP status."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


class Library:
    def __init__(self, storage: Storage, jina_api_key: str | None = None):
        self.storage = storage
        self.jina_api_key = jina_api_key

    def add_url(self, url: str) -> dict:
        url = url.strip()
        if not url:
            raise ArticleError("No URL provided.", 400)
        if not url.startswith(("http://", "https://")):
            raise ArticleError("URL must start with http:// or https://", 400)
        try:
            title, source_md = fetcher.fetch(url, api_key=self.jina_api_key)
        except Exception as e:
            raise ArticleError(f"Failed to fetch: {e}", 502) from e
        return self._add(title, url, source_md, from_jina=True)

    def add_markdown(self, source_md: str, title: str = "") -> dict:
        source_md = source_md.replace("\r\n", "\n")
        if not source_md.strip():
            raise ArticleError("No markdown provided.", 400)
        title = " ".join(title.split()) or epub_builder.extract_title(source_md) or ""
        if not title:
            raise ArticleError(
                "No heading found in the markdown, please enter a title.", 400
            )
        return self._add(title, "", source_md, from_jina=False)

    def _add(self, title: str, url: str, source_md: str, from_jina: bool) -> dict:
        article_id = _make_id(title)
        try:
            epub_bytes = epub_builder.build(
                title=title,
                source_md=source_md,
                identifier=article_id,
                from_jina=from_jina,
            )
        except Exception as e:
            raise ArticleError(f"Failed to build EPUB: {e}", 500) from e
        return self.storage.add_article(article_id, title, url, source_md, epub_bytes)


def slugify(text: str, max_len: int = 60) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    return text[:max_len] or "article"


def _make_id(title: str) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{ts}-{slugify(title)}"
