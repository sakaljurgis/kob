import os
from pathlib import Path

from flask import Flask, abort, redirect, render_template, request, send_file, url_for

import mcp_server
from library import ArticleError, Library, slugify
from storage import Storage

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
ARTICLES_PER_PAGE = int(os.environ.get("ARTICLES_PER_PAGE", "8"))
JINA_API_KEY = os.environ.get("JINA_API_KEY") or None
MCP_TOKEN = os.environ.get("MCP_TOKEN", "").strip() or None

app = Flask(__name__)
# Flask's 500 kB default is too small for long pasted articles.
app.config["MAX_FORM_MEMORY_SIZE"] = 10 * 1024 * 1024
storage = Storage(DATA_DIR)
library = Library(storage, jina_api_key=JINA_API_KEY)
app.register_blueprint(mcp_server.create_blueprint(library, MCP_TOKEN))


@app.route("/")
def index():
    page = _parse_page(request.args.get("page"))
    articles = storage.list_articles()
    total_pages = max(1, (len(articles) + ARTICLES_PER_PAGE - 1) // ARTICLES_PER_PAGE)
    page = min(page, total_pages)
    start = (page - 1) * ARTICLES_PER_PAGE
    page_articles = articles[start:start + ARTICLES_PER_PAGE]
    return render_template(
        "index.html",
        articles=page_articles,
        page=page,
        total_pages=total_pages,
    )


@app.route("/add", methods=["POST"])
def add():
    try:
        library.add_url(request.form.get("url") or "")
    except ArticleError as e:
        return render_template("error.html", message=str(e)), e.status
    return redirect(url_for("index"))


@app.route("/add-md", methods=["GET"])
def add_md_form():
    return render_template("add_md.html")


@app.route("/add-md", methods=["POST"])
def add_md():
    source_md = request.form.get("markdown") or ""
    title = request.form.get("title") or ""
    try:
        library.add_markdown(source_md, title)
    except ArticleError as e:
        # Re-render the form so the pasted text isn't lost.
        return render_template(
            "add_md.html", message=str(e), title=title, markdown=source_md
        ), e.status
    return redirect(url_for("index"))


@app.route("/download/<article_id>.epub")
def download(article_id):
    article = storage.get_article(article_id)
    if not article:
        abort(404)
    path = storage.epub_path(article_id)
    if not path.exists():
        abort(404)
    safe_name = slugify(article["title"]) + ".epub"
    return send_file(
        path,
        as_attachment=True,
        download_name=safe_name,
        mimetype="application/epub+zip",
    )


@app.route("/delete/<article_id>", methods=["GET"])
def delete_confirm(article_id):
    article = storage.get_article(article_id)
    if not article:
        abort(404)
    page = _parse_page(request.args.get("page"))
    return render_template("confirm_delete.html", article=article, page=page)


@app.route("/delete/<article_id>", methods=["POST"])
def delete_do(article_id):
    page = _parse_page(request.form.get("page"))
    storage.delete_article(article_id)
    articles = storage.list_articles()
    total_pages = max(1, (len(articles) + ARTICLES_PER_PAGE - 1) // ARTICLES_PER_PAGE)
    page = min(page, total_pages)
    return redirect(url_for("index", page=page))


def _parse_page(raw: str | None) -> int:
    try:
        return max(1, int(raw or "1"))
    except ValueError:
        return 1
