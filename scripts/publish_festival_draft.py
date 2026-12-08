#!/usr/bin/env python3
"""주말 축제·전시·아이랑 가볼 곳 — 초안(draft) 전용 업로더.

증시 파이프라인(scripts/publish_wordpress.py, pending/)과 완전히 분리되어 있다.

원칙:
- pending-festival/*.md 만 처리한다.
- 워드프레스에는 **항상 status=draft** 로만 올린다. publish 로 바꿀 수 있는 인자/환경변수가 없다.
- 업로드 응답의 status 가 draft 가 아니면 즉시 실패한다(exit 1).
"""
import argparse
import glob
import mimetypes
import os
import sys

import requests

PENDING_DIR = "pending-festival"
DEFAULT_CATEGORY = "주말 나들이"
DEFAULT_PARENT = "일상"
DRAFT = "draft"
MIN_BODY_CHARS = 1000


def wp_env():
    site = os.environ.get("WP_SITE_URL", "").rstrip("/")
    user = os.environ.get("WP_USERNAME")
    app_password = os.environ.get("WP_APP_PASSWORD")
    if not (site and user and app_password):
        sys.exit("missing WP_SITE_URL / WP_USERNAME / WP_APP_PASSWORD env vars")
    return site, (user, app_password)


def parse_frontmatter(text):
    if not text.startswith("---"):
        sys.exit("draft file missing --- frontmatter block")
    _, fm, body = text.split("---", 2)
    meta = {}
    for line in fm.strip().splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    return meta, body.strip()


def find_category(site, auth, name):
    resp = requests.get(
        f"{site}/wp-json/wp/v2/categories",
        auth=auth,
        params={"search": name, "per_page": 100},
        timeout=30,
    )
    resp.raise_for_status()
    for category in resp.json():
        if category["name"] == name:
            return category
    return None


def get_or_create_category(site, auth, name, parent_name=None):
    existing = find_category(site, auth, name)
    if existing:
        return existing["id"], False

    parent_id = 0
    if parent_name:
        parent = find_category(site, auth, parent_name)
        if parent:
            parent_id = parent["id"]

    resp = requests.post(
        f"{site}/wp-json/wp/v2/categories",
        auth=auth,
        json={"name": name, "parent": parent_id},
        timeout=30,
    )
    if resp.status_code == 400 and resp.json().get("code") == "term_exists":
        data = resp.json().get("data") or {}
        return data.get("term_id"), False
    resp.raise_for_status()
    return resp.json()["id"], True


def upload_media(site, auth, image_path):
    mime, _ = mimetypes.guess_type(image_path)
    with open(image_path, "rb") as f:
        resp = requests.post(
            f"{site}/wp-json/wp/v2/media",
            auth=auth,
            headers={
                "Content-Disposition": f'attachment; filename="{os.path.basename(image_path)}"',
                "Content-Type": mime or "application/octet-stream",
            },
            data=f.read(),
            timeout=90,
        )
    resp.raise_for_status()
    media = resp.json()
    return media["id"], media["source_url"]


def create_draft(site, auth, title, content_html, category_id=None, featured_media_id=None):
    # status is fixed on purpose: this pipeline never publishes.
    payload = {"title": title, "content": content_html, "status": DRAFT}
    if category_id:
        payload["categories"] = [category_id]
    if featured_media_id:
        payload["featured_media"] = featured_media_id
    resp = requests.post(f"{site}/wp-json/wp/v2/posts", auth=auth, json=payload, timeout=60)
    resp.raise_for_status()
    return resp.json()


def process(path, site, auth, category_name, parent_name):
    with open(path, encoding="utf-8") as f:
        meta, body = parse_frontmatter(f.read())

    title = meta.get("title")
    if not title:
        sys.exit(f"{path}: frontmatter에 title이 없다")

    if len(body) < MIN_BODY_CHARS:
        print(f"WARNING {path}: 본문 {len(body)}자 — 애드센스 기준 1,000자 미만. 초안은 그대로 올린다.")
    if "publish" in title.lower():
        print(f"WARNING {path}: 제목에 'publish'가 들어 있다 (참고용 경고)")

    category_name = meta.get("category") or category_name
    category_id, created = get_or_create_category(site, auth, category_name, parent_name)
    if created:
        print(f"category created: {category_name} (id={category_id}) under {parent_name}")

    featured_media_id = None
    thumbnail = meta.get("thumbnail")
    if thumbnail and os.path.exists(thumbnail):
        featured_media_id, thumb_url = upload_media(site, auth, thumbnail)
        print(f"featured image uploaded: id={featured_media_id} {thumb_url}")

    post = create_draft(site, auth, title, body, category_id, featured_media_id)

    if post.get("status") != DRAFT:
        sys.exit(f"ABORT: post {post.get('id')} came back with status={post.get('status')} — expected draft")

    print(f"draft created: id={post['id']} status={post['status']} title={title!r}")
    print(f"  link: {post.get('link')}")
    print(f"  edit: {site}/wp-admin/post.php?post={post['id']}&action=edit")
    return post


def main():
    parser = argparse.ArgumentParser(description="Upload weekend/family outing drafts as WordPress drafts only")
    parser.add_argument("--category", default=DEFAULT_CATEGORY, help=f"category name (default: {DEFAULT_CATEGORY})")
    parser.add_argument("--category-parent", default=DEFAULT_PARENT, help=f"parent category (default: {DEFAULT_PARENT})")
    parser.add_argument("--dir", default=PENDING_DIR, help=f"draft directory (default: {PENDING_DIR})")
    args = parser.parse_args()

    files = sorted(glob.glob(os.path.join(args.dir, "*.md")))
    if not files:
        print(f"no festival drafts in {args.dir}/ — nothing to do")
        return

    site, auth = wp_env()
    for path in files:
        process(path, site, auth, args.category, args.category_parent)


if __name__ == "__main__":
    main()
