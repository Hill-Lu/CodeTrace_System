"""Signed releases and file-level updates; no Qt, user database or remote commands."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import urllib.request
from urllib.parse import urlsplit, unquote
from uuid import uuid4

from .release import UPDATE_ORIGIN, UPDATER_PROTOCOL

MAX_MANIFEST = 8 * 1024 * 1024
VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")


class UpdateError(Exception):
    pass


def version_tuple(value):
    if not isinstance(value, str) or not VERSION_RE.fullmatch(value):
        raise UpdateError("版本号必须是稳定版三段数字")
    return tuple(map(int, value.split(".")))


def safe_path(value):
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise UpdateError("发布文件路径非法")
    path = PurePosixPath(value)
    parts = value.split("/")
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    if path.is_absolute() or any(p in ("", ".", "..") or p.endswith((".", " ")) or
                               p.split(".")[0].upper() in reserved or
                               any(ord(c) < 32 or c in '<>"|?*' for c in p) for p in parts):
        raise UpdateError("发布路径包含穿越或 Windows 不安全名称")
    return path


def trusted_url(url):
    if not isinstance(url, str):
        raise UpdateError("下载地址类型错误")
    p, expected = urlsplit(url), urlsplit(UPDATE_ORIGIN)
    if (p.scheme != "https" or p.hostname != expected.hostname or p.port not in (None, 443)
            or p.username or p.password or p.fragment or p.query):
        raise UpdateError("下载地址不是受信任的 HTTPS 更新站点")
    safe_path(unquote(p.path.lstrip("/")))
    return url


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise UpdateError("更新站点不允许重定向")


def network_open(url):
    return urllib.request.build_opener(NoRedirect()).open(trusted_url(url), timeout=20)


def verify_manifest(envelope, public_key):
    """Verify the exact signed bytes BEFORE parsing any release instructions."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        wrapper = json.loads(envelope)
        payload = base64.b64decode(wrapper["payload"], validate=True)
        signature = base64.b64decode(wrapper["signature"], validate=True)
        key = base64.b64decode(public_key, validate=True)
        if len(payload) > MAX_MANIFEST:
            raise ValueError()
        Ed25519PublicKey.from_public_bytes(key).verify(signature, payload)
        manifest = json.loads(payload)
    except Exception as exc:
        raise UpdateError("发布清单签名或格式校验失败") from exc
    validate_manifest(manifest)
    return manifest


def validate_manifest(m):
    if not isinstance(m, dict) or m.get("format") != 1 or m.get("platform") != "windows-x64":
        raise UpdateError("不支持的发布格式或平台")
    version_tuple(m.get("version"))
    if m.get("updater_protocol") != UPDATER_PROTOCOL:
        raise UpdateError("更新辅助程序不兼容，请下载完整安装包")
    if type(m.get("schema_version")) is not int or m["schema_version"] < 1:
        raise UpdateError("数据库版本非法")
    if m.get("database_policy") not in ("compatible", "reset_confirmed"):
        raise UpdateError("数据库兼容策略非法")
    if not isinstance(m.get("notes"), str) or len(m["notes"]) > 20000:
        raise UpdateError("更新说明非法")
    files = m.get("files")
    if not isinstance(files, list) or not files or len(files) > 30000:
        raise UpdateError("发布文件清单为空或过大")
    seen = set()
    for f in [*files, m.get("installer", {})]:
        if not isinstance(f, dict) or type(f.get("size")) is not int or not 0 <= f["size"] <= 20 * 1024**3:
            raise UpdateError("文件大小非法")
        if not re.fullmatch(r"[0-9a-f]{64}", str(f.get("sha256", ""))):
            raise UpdateError("文件哈希非法")
        trusted_url(f.get("url"))
    for f in files:
        name = str(safe_path(f.get("path"))).casefold()
        if name.startswith(".bootstrap/") and name not in (".bootstrap/codetrace_system.exe", ".bootstrap/codetraceupdater.exe"):
            raise UpdateError("固定入口更新文件不在允许列表")
        if name in seen or any(name.startswith(x + "/") or x.startswith(name + "/") for x in seen):
            raise UpdateError("重复发布路径或文件目录冲突")
        seen.add(name)
    if str(safe_path(m.get("entrypoint"))).casefold() not in seen:
        raise UpdateError("启动入口不属于发布清单")


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def matches(path, file):
    path = Path(path)
    return path.is_file() and not path.is_symlink() and path.stat().st_size == file["size"] and digest(path) == file["sha256"]


def reuse_source(current, relative):
    current = Path(current)
    if relative.startswith(".bootstrap/") and current.parent.name == "versions":
        return controlled_file(current.parent.parent, relative.split("/", 1)[1])
    return controlled_file(current, relative)


def controlled_file(root, relative):
    root = Path(root).resolve()
    target = root.joinpath(*safe_path(relative).parts)
    if not target.resolve().is_relative_to(root):
        raise UpdateError("目标路径逃离发布目录")
    return target


def download_size(manifest, current, cache=None, check=lambda: None):
    total = 0
    for f in manifest["files"]:
        check()
        if not matches(reuse_source(current, f["path"]), f) and not (
                cache and matches(controlled_file(cache, f["path"]), f)):
            total += f["size"]
    return total


def assemble(manifest, current, destination, cache, check=lambda: None, progress=lambda done, total: None, opener=network_open):
    """Cancelled/failed .part files are removed, verified cache files are retained."""
    validate_manifest(manifest)
    current, destination, cache = map(Path, (current, destination, cache))
    if destination.resolve() == current.resolve() or destination.resolve().is_relative_to(current.resolve()):
        raise UpdateError("新版暂存目录不能覆盖当前版本")
    destination.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    need = sum(f["size"] for f in manifest["files"])
    if shutil.disk_usage(destination).free < need + download_size(manifest, current, cache, check) + 64 * 1024**2:
        raise UpdateError("磁盘空间不足，旧程序未修改")
    total, done = sum(f["size"] for f in manifest["files"]), 0
    for f in manifest["files"]:
        check()
        source = reuse_source(current, f["path"])
        cached = controlled_file(cache, f["path"])
        target = controlled_file(destination, f["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        if matches(target, f):
            done += f["size"]
            progress(done, total)
            continue
        if not matches(source, f):
            source = cached
            if not matches(cached, f):
                cached.parent.mkdir(parents=True, exist_ok=True)
                partial = cached.with_name(cached.name + ".part")
                try:
                    count = 0
                    with opener(f["url"]) as response, partial.open("wb") as out:
                        while True:
                            check()
                            data = response.read(1024 * 1024)
                            if not data:
                                break
                            count += len(data)
                            if count > f["size"]:
                                raise UpdateError("服务器文件超过清单大小")
                            out.write(data)
                            progress(done + count, total)
                    if not matches(partial, f):
                        raise UpdateError("下载文件完整性校验失败")
                    os.replace(partial, cached)
                finally:
                    partial.unlink(missing_ok=True)
        check()
        shutil.copyfile(source, target)  # deliberately not a shared hardlink
        done += f["size"]
        progress(done, total)
    verify_directory(manifest, destination, check)


def verify_directory(manifest, root, check=lambda: None):
    allowed = {f["path"] for f in manifest["files"]}
    for path in Path(root).rglob("*"):
        check()
        if path.is_symlink() or (path.is_file() and path.relative_to(root).as_posix() not in allowed):
            raise UpdateError("新版目录存在未授权文件")
    for f in manifest["files"]:
        check()
        if not matches(controlled_file(root, f["path"]), f):
            raise UpdateError("新版目录完整性校验失败")


def atomic_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
