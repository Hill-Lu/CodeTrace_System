"""Offline key generation and signed static publication. Never upload private keys."""
import argparse
import base64
import json
from pathlib import Path
import shutil
import sys
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.updates.release import VERSION, SCHEMA_VERSION, UPDATER_PROTOCOL, UPDATE_ORIGIN
from app.updates.update_core import atomic_json, digest, validate_manifest


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    keygen = commands.add_parser("keygen")
    keygen.add_argument("--directory", type=Path, required=True)
    publish = commands.add_parser("publish")
    publish.add_argument("--private-key", type=Path, required=True)
    publish.add_argument("--app-directory", type=Path, required=True)
    publish.add_argument("--installer", type=Path, required=True)
    publish.add_argument("--notes", type=Path, required=True)
    publish.add_argument("--output", type=Path, required=True)
    publish.add_argument("--bootstrap-directory", type=Path, required=True, help="Install root containing the two fixed executables")
    publish.add_argument("--database-policy", choices=["compatible", "reset_confirmed"], default="compatible")
    args = parser.parse_args()
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if args.command == "keygen":
        args.directory.mkdir(parents=True, exist_ok=True)
        key = Ed25519PrivateKey.generate()
        private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        # exclusive create prevents replacement of the existing publisher identity
        with (args.directory / "release.private.key").open("xb") as stream:
            stream.write(private)
        public = base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        (args.directory / "release.public.key").write_text(public, encoding="ascii")
        print("已生成发布密钥。请限制私钥目录权限并离线保管；仅公钥可公开。")
        return
    key = serialization.load_pem_private_key(args.private_key.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("必须使用 Ed25519 发布密钥")
    dest = args.output / "releases" / VERSION
    if dest.exists():
        raise ValueError("发布版本不可覆盖；请递增版本号")
    files = []
    for path in sorted(args.app_directory.rglob("*")):
        if path.is_symlink():
            raise ValueError("发布目录不允许符号链接")
        if path.is_file():
            name = path.relative_to(args.app_directory).as_posix()
            if path.suffix.lower() in (".sqlite3", ".key", ".pem") or name.startswith(("data/", "projects/", "indexes/")):
                raise ValueError("发布目录含用户数据或密钥")
            files.append({"path": name, "size": path.stat().st_size, "sha256": digest(path),
                          "url": UPDATE_ORIGIN + f"/releases/{VERSION}/files/" + quote(name)})
    for name in ("CodeTrace_System.exe", "CodeTraceUpdater.exe"):
        path = args.bootstrap_directory / name
        files.append({"path": ".bootstrap/" + name, "size": path.stat().st_size, "sha256": digest(path),
                      "url": UPDATE_ORIGIN + f"/releases/{VERSION}/files/.bootstrap/" + name})
    installer_name = f"CodeTrace_System-{VERSION}-Setup.exe"
    manifest = {"format": 1, "version": VERSION, "platform": "windows-x64", "schema_version": SCHEMA_VERSION,
                "database_policy": args.database_policy, "updater_protocol": UPDATER_PROTOCOL,
                "entrypoint": "CodeTraceApp.exe", "notes": args.notes.read_text(encoding="utf-8"), "files": files,
                "installer": {"size": args.installer.stat().st_size, "sha256": digest(args.installer),
                              "url": UPDATE_ORIGIN + f"/releases/{VERSION}/{installer_name}"}}
    validate_manifest(manifest)
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    envelope = {"payload": base64.b64encode(payload).decode(), "signature": base64.b64encode(key.sign(payload)).decode()}
    shutil.copytree(args.app_directory, dest / "files")
    (dest / "files" / ".bootstrap").mkdir()
    for name in ("CodeTrace_System.exe", "CodeTraceUpdater.exe"):
        shutil.copyfile(args.bootstrap_directory / name, dest / "files" / ".bootstrap" / name)
    shutil.copyfile(args.installer, dest / installer_name)
    atomic_json(dest / "manifest.json", envelope)
    atomic_json(args.output / "stable.json", envelope)  # upload this LAST with server atomic rename
    print("已生成不可变发布目录和签名清单；私钥未复制。先上传 releases，再原子替换 stable.json。")


if __name__ == "__main__":
    main()
