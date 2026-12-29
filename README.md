# kob

Self-hosted article-to-EPUB service. Paste a URL, get an EPUB on your e-reader.

Designed to be browsed *from* the e-reader: plain HTML, no JavaScript required, big fonts, full-width, paginated (no scrolling).

## How it works

1. You browse to the site from your e-reader.
2. Paste an article URL into the input.
3. The server fetches it via [Jina Reader](https://r.jina.ai/), converts to EPUB, and saves it.
4. The article appears in the list — tap to download.

Already have the text? **Add MD** opens a page where you paste markdown directly. The title is taken from the first heading unless you enter your own.

A YAML front matter block at the top of the markdown is supported: `title` and `author` go into the EPUB, and the block itself is left out of the text.

Images are downloaded and embedded into the EPUB at build time, so the file is fully self-contained — no internet needed when reading. If a particular image fails to fetch, it's skipped and the URL is left in the `src` (so it works online but shows broken offline); a message is written to stderr.

Long articles are split into multiple xhtml files inside the EPUB so weak readers paginate faster (each "chapter" is loaded and laid out independently). Splitting prefers H2/H3 boundaries when present and falls back to paragraph boundaries when the article has no headings or its sections are larger than the threshold. Tune via `EPUB_SPLIT_THRESHOLD_BYTES` / `EPUB_SPLIT_TARGET_BYTES` (see below).

The table of contents lists the article title followed by every H2 and H3 heading, however the article was split. Split articles without any such headings get "Part 1, Part 2, …" instead.

## Quick start (Docker)

```bash
docker build -t kob .

docker run -d \
  --name kob \
  -p 8080:8080 \
  -v $(pwd)/data:/data \
  -e ARTICLES_PER_PAGE=8 \
  kob
```

Then point your e-reader's browser at `http://<server-ip>:8080`.

## MCP server

The library can be managed by AI assistants through an [MCP](https://modelcontextprotocol.io/) server at `/mcp` (streamable HTTP). Set `MCP_TOKEN` to a long random string to enable it; clients must send it as a bearer token. For Claude Code:

```bash
claude mcp add --transport http kob http://<server-ip>:8080/mcp \
  --header "Authorization: Bearer <token>"
```

| Tool                        | Purpose                                              |
|-----------------------------|------------------------------------------------------|
| `list_articles`             | List all articles with id, title, URL and date.      |
| `add_article_from_url`      | Fetch a URL and add it, like the input on the list.  |
| `add_article_from_markdown` | Add markdown text, like **Add MD**. Optional `title`. |
| `delete_article`            | Delete an article by id.                             |

Requests from web pages (with an `Origin` header) are rejected.

## Environment variables

| Var                 | Default   | Purpose                                                |
|---------------------|-----------|--------------------------------------------------------|
| `DATA_DIR`          | `/data`   | Where articles + `index.json` are stored.              |
| `ARTICLES_PER_PAGE` | `8`       | How many articles per page on the listing.            |
| `JINA_API_KEY`      | *(unset)* | Optional. Sent as `Authorization: Bearer ...` to Jina. |
| `MCP_TOKEN`         | *(unset)* | Bearer token for `/mcp`. The MCP server is off while unset. |
| `PORT`              | `8080`    | HTTP port inside the container.                        |
| `EPUB_SPLIT_THRESHOLD_BYTES` | `50000` | If an article's source markdown is larger than this, it gets split into multiple xhtml files inside the EPUB. Helps weak readers paginate faster. |
| `EPUB_SPLIT_TARGET_BYTES`    | `25000` | Target size for each chunk when splitting. |

## Volumes

| Path     | Purpose                                                       |
|----------|---------------------------------------------------------------|
| `/data`  | Article storage. Persist this — losing it loses your library. |

Layout inside the volume:

```
/data/
  index.json
  articles/
    <id>/
      article.epub
      source.md
      meta.json
  all/
    <id>.epub
```

`all/` holds a copy of every article's EPUB in one flat folder, so other systems can pick them up. Copies are added and deleted together with the article, and any missing ones are created on startup.

## Security note

There is **no authentication** on the web pages; only `/mcp` requires a token (`MCP_TOKEN`). Designed for a trusted home network. If you expose this beyond your LAN, put it behind a reverse proxy with auth (e.g. Caddy + basic auth, or Tailscale). If that proxy uses basic auth, exempt `/mcp` from it: both use the `Authorization` header.
