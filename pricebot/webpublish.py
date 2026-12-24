"""Publish the Mini App (webapp/index.html + data.json) to the repository's gh-pages branch, which GitHub Pages
serves over https. One commit, force-pushed each time, so the repository doesn't grow with every price update.
Only the page and the price snapshot go out: no database, no users.
"""
from __future__ import annotations

import logging
import os
import shutil
import time
from pathlib import Path

from . import sync

log = logging.getLogger(__name__)
BRANCH = "gh-pages"
PUBLISH_EVERY = 3600
FILES = ("index.html", "data.json")


def version(src: str = "webapp") -> str:
    """A short fingerprint of the page: put in the app's link, so Telegram loads a new page instead of its cache."""
    import hashlib
    for folder in (Path(src) if src else None, Path(__file__).resolve().parent.parent / "webapp"):
        try:                                     # a server writes no app files of its own: the page it came with
            return hashlib.sha1((folder / "index.html").read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:8]
        except (OSError, TypeError):
            continue
    return "0"


def link(base: str, query: str = "", src: str = "webapp") -> str:
    from urllib.parse import quote
    return f"{base}?v={version(src)}" + (f"&q={quote(query[:60])}" if query else "")


def enabled() -> bool:
    return os.getenv("WEBAPP_PUBLISH", "") == "1" and sync._remote() is not None


def _workdir() -> Path:
    work = Path(os.getenv("PAGES_DIR", Path(__file__).resolve().parent.parent / ".sync" / "pages"))
    work.mkdir(parents=True, exist_ok=True)
    sync.clear_stale_locks(work)
    if not (work / ".git").exists():
        sync._git(work, "init", "-q")
        sync._git(work, "config", "user.name", "price-bot")
        sync._git(work, "config", "user.email", "price-bot@users.noreply.github.com")
    return work


def publish(src: str = "webapp") -> bool:
    """Copy the page and its data into a fresh commit and force-push it to gh-pages (slow: run in a thread)."""
    src_dir = Path(src)
    if not all((src_dir / f).exists() for f in FILES):
        return False
    work = _workdir()
    for f in FILES:
        shutil.copyfile(src_dir / f, work / f)
    shutil.rmtree(work / "s", ignore_errors=True)  # the search files: replaced whole
    if (src_dir / "s").is_dir():
        shutil.copytree(src_dir / "s", work / "s")
    (work / ".nojekyll").write_text("")            # serve the files as they are
    sync._git(work, "add", "-A", ".")
    tree = sync._git(work, "write-tree").stdout.strip()
    commit = sync._git(work, "commit-tree", tree, "-m", "Mini App: prices " + time.strftime("%Y-%m-%d %H:%M")).stdout.strip()
    r = sync._git(work, "push", "-q", "-f", sync._remote(), f"{commit}:refs/heads/{BRANCH}", check=False)
    if r.returncode != 0:
        log.warning("webapp publish failed: %s", (r.stderr or "").strip()[:300])
        return False
    sync._git(work, "gc", "-q", "--prune=now", check=False)
    _request_build()
    return True


def _request_build() -> None:
    """A push made with the Actions token may not rebuild the page by itself: ask GitHub for a build."""
    token, repo = os.getenv("SYNC_TOKEN", ""), os.getenv("SYNC_REPO", "")
    if not (token and repo):
        return
    try:
        import httpx
        httpx.post(f"https://api.github.com/repos/{repo}/pages/builds", timeout=30,
                   headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    except Exception as e:
        log.info("pages build request failed: %s", e)


def due(db) -> bool:
    return time.time() - float(db.meta_get("webapp_published", "0") or 0) >= PUBLISH_EVERY


def mark(db) -> None:
    db.meta_set("webapp_published", time.time())
