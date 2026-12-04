#!/usr/bin/env python3
"""Toolkit de build e deploy para canais Roku (BrightScript / SceneGraph).

Sem dependencias externas: so a biblioteca padrao do Python 3.11+.

    python3 tools/roku.py validate   # checa a estrutura do canal
    python3 tools/roku.py package    # gera dist/<slug>-<versao>.zip
    python3 tools/roku.py devices    # descobre Rokus na rede (SSDP)
    python3 tools/roku.py deploy     # build + instalacao via ECP + launch
    python3 tools/roku.py launch     # abre o canal de dev na TV
    python3 tools/roku.py logs       # console (telnet 8085) em tempo real
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from datetime import datetime, timezone
from getpass import getpass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
MANIFEST = ROOT / "manifest"

# Entradas que a Roku exige que existam na raiz do pacote.
REQUIRED = ("manifest", "source", "components")
# Diretorios do repositorio que nunca entram no pacote.
IGNORED_TOP = {".git", ".github", "dist", "tools", "node_modules", "__pycache__", ".venv", "venv", ".idea", ".vscode"}
IGNORED_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
IGNORED_SUFFIXES = {".swp", ".swo", ".pyc", ".zip"}
TEXT_SUFFIXES = {".brs", ".xml", ".json", ".txt"}

PKG_REF = re.compile(r"""pkg:/([^"'\s<>]+)""")
ZIP_DATE = (1980, 1, 1, 0, 0, 0)  # timestamps fixos => zip reproduzivel
# formatos ja comprimidos entram "stored", como o zip oficial da Roku faz com PNG
PRECOMPRESSED = {".png", ".jpg", ".jpeg", ".gif"}
ECP_PORT = 8060
DEBUG_PORT = 8085
DEV_APP_ID = "dev"


class RokuError(RuntimeError):
    """Erro esperado, com mensagem pronta para o usuario."""


# --------------------------------------------------------------------------- #
# manifest
# --------------------------------------------------------------------------- #
def read_manifest(path: Path = MANIFEST) -> dict[str, str]:
    if not path.is_file():
        raise RokuError(f"manifest nao encontrado em {path}")
    data: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip()
    return data


def app_version(manifest: dict[str, str]) -> str:
    keys = ("major_version", "minor_version", "build_version")
    return ".".join(manifest.get(k, "0") or "0" for k in keys)


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "channel"


# --------------------------------------------------------------------------- #
# selecao de arquivos
# --------------------------------------------------------------------------- #
def _is_junk(path: Path) -> bool:
    rel = path.relative_to(ROOT)
    if any(part in IGNORED_TOP or part.startswith(".") for part in rel.parts[:-1]):
        return True
    if path.name in IGNORED_NAMES or path.name.startswith("."):
        return True
    return path.suffix.lower() in IGNORED_SUFFIXES


def _expand(entry: Path) -> list[Path]:
    if entry.is_file():
        return [entry]
    if entry.is_dir():
        return [p for p in entry.rglob("*") if p.is_file()]
    return []


def _referenced_paths(files: list[Path]) -> set[str]:
    """Todo caminho citado como pkg:/... no codigo fonte."""
    refs: set[str] = set()
    for path in files:
        if path.suffix.lower() not in TEXT_SUFFIXES and path.name != "manifest":
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        refs.update(PKG_REF.findall(text))
    return refs


def package_files(extra: tuple[str, ...] = ()) -> list[Path]:
    """Whitelist: entra o obrigatorio + tudo que for referenciado via pkg:/.

    Assim arquivos mortos (ex.: uma pasta de imagens sem uso) nao incham o zip.
    """
    files: list[Path] = []
    for name in REQUIRED + tuple(extra):
        entry = ROOT / name
        if not entry.exists():
            raise RokuError(f"entrada obrigatoria ausente no projeto: {name}")
        files.extend(_expand(entry))

    for ref in sorted(_referenced_paths(files)):
        target = (ROOT / ref).resolve()
        if ROOT not in target.parents and target != ROOT:
            continue  # referencia fora do projeto: ignore
        if target.exists():
            files.extend(_expand(target))

    unique = {p.resolve() for p in files}
    return sorted(p for p in unique if not _is_junk(p))


def unused_top_dirs(files: list[Path]) -> list[Path]:
    used = {p.relative_to(ROOT).parts[0] for p in files}
    out = []
    for child in sorted(ROOT.iterdir()):
        if not child.is_dir() or child.name in IGNORED_TOP or child.name in used:
            continue
        out.append(child)
    return out


# --------------------------------------------------------------------------- #
# validacao
# --------------------------------------------------------------------------- #
def validate(manifest: dict[str, str], files: list[Path]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    for key in ("title", "major_version", "minor_version", "build_version"):
        if not manifest.get(key):
            errors.append(f"manifest: chave obrigatoria ausente ou vazia -> '{key}'")

    if not any(p.name in {"main.brs", "main.bs"} for p in files if p.parent.name == "source"):
        errors.append("source/main.brs ausente: a Roku usa sub Main() como ponto de entrada")

    main = ROOT / "source" / "main.brs"
    if main.is_file() and not re.search(r"^\s*(sub|function)\s+main\s*\(", main.read_text(encoding="utf-8", errors="ignore"), re.I | re.M):
        errors.append("source/main.brs nao define 'sub Main()'")

    included = {p.relative_to(ROOT).as_posix() for p in files}
    for ref in sorted(_referenced_paths(files)):
        clean = ref.rstrip("/")
        if clean not in included:
            errors.append(f"referencia pkg:/{ref} nao encontrada no pacote")

    if any(p.name.endswith(".xml") for p in files) and not any(p.name.endswith((".brs", ".bs")) for p in files):
        warnings.append("ha componentes .xml sem nenhum arquivo .brs/.bs")

    if "ui_resolutions" in manifest:
        warnings.append("manifest: 'ui_resolutions' e obsoleto desde o Roku OS 8 (o framework ja escala)")
    if manifest.get("requires_widevine_drm", "").lower() == "true":
        warnings.append("requires_widevine_drm=true exige assinatura do pacote para funcionar")

    for name in ("source", "components"):
        if not (ROOT / name).is_dir():
            errors.append(f"pasta obrigatoria ausente: {name}/")

    return errors, warnings


# --------------------------------------------------------------------------- #
# build
# --------------------------------------------------------------------------- #
def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build(extra: tuple[str, ...] = (), verbose: bool = True, summary: bool = True) -> tuple[Path, dict]:
    manifest = read_manifest()
    if not (ROOT / "source").is_dir() or not (ROOT / "components").is_dir():
        raise RokuError("rode o comando a partir de um projeto Roku com source/ e components/")

    files = package_files(extra)
    errors, warnings = validate(manifest, files)

    if verbose:
        version = app_version(manifest)
        print(f"canal   : {manifest.get('title', '?')}  (v{version})")
        print(f"arquivos: {len(files)}")
        for path in files:
            print(f"  + {path.relative_to(ROOT).as_posix()}")
        for warn in warnings:
            print(f"  ! {warn}")
        for path in unused_top_dirs(files):
            print(f"  - {path.name}/ (nao referenciado, fora do pacote)")

    if errors:
        print()
        for err in errors:
            print(f"  x {err}")
        raise RokuError(f"{len(errors)} erro(s) de validacao; pacote nao gerado")

    version = app_version(manifest)
    name = f"{slugify(manifest.get('title', 'channel'))}-{version}.zip"
    DIST.mkdir(exist_ok=True)
    out = DIST / name

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            info = zipfile.ZipInfo(path.relative_to(ROOT).as_posix(), ZIP_DATE)
            info.compress_type = (
                zipfile.ZIP_STORED if path.suffix.lower() in PRECOMPRESSED else zipfile.ZIP_DEFLATED
            )
            info.external_attr = 0o644 << 16
            archive.writestr(info, path.read_bytes())

    meta = {
        "title": manifest.get("title", ""),
        "version": version,
        "file": name,
        "sha256": sha256(out),
        "bytes": out.stat().st_size,
        "files": [p.relative_to(ROOT).as_posix() for p in files],
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    (DIST / "build.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    if summary:
        print(f"\n  ok {out.relative_to(ROOT)}  ({meta['bytes'] / 1024:.1f} KiB) sha256 {meta['sha256'][:16]}...")
    return out, meta


def latest_package() -> Path:
    zips = sorted(DIST.glob("*.zip"), key=lambda p: p.stat().st_mtime)
    if not zips:
        raise RokuError("nenhum pacote em dist/; rode 'python3 tools/roku.py package'")
    return zips[-1]


def verify_package(package: Path) -> tuple[list[str], list[str]]:
    """Inspeciona o zip gerado como a Roku faria no momento do install."""
    errors: list[str] = []
    warnings: list[str] = []

    if not package.is_file():
        raise RokuError(f"pacote nao encontrado: {package}")

    with zipfile.ZipFile(package) as archive:
        broken = archive.testzip()
        if broken is not None:
            errors.append(f"zip corrompido no arquivo: {broken}")

        names = archive.namelist()
        defs = {n for n in names if n.endswith("/")}
        name_set = set(names)

        if "manifest" not in name_set:
            errors.append("manifest nao esta na RAIZ do zip (zipou a pasta em vez do conteudo)")

        if "source/main.brs" not in name_set:
            errors.append("source/main.brs ausente do pacote")

        if not any(n.startswith("components/") and n.endswith((".xml", ".brs")) for n in names):
            errors.append("nenhum componente em components/ dentro do pacote")

        # lixo que nao deve viajar para a TV
        for name in names:
            if name.startswith(("dist/", "__MACOSX/")) or name.startswith("."):
                errors.append(f"arquivo indevido no pacote: {name}")
            elif Path(name).suffix.lower() in {".md", ".py", ".zip", ".pyc"}:
                warnings.append(f"arquivo que nao pertence ao canal: {name}")

        # toda referencia pkg:/ tem que existir DENTRO do zip
        refs: set[str] = set()
        for name in names:
            if name.endswith("/"):
                continue
            if Path(name).suffix.lower() in TEXT_SUFFIXES or Path(name).name == "manifest":
                refs.update(PKG_REF.findall(archive.read(name).decode("utf-8", "replace")))
        for ref in sorted(refs):
            ref = ref.rstrip("/")
            if ref not in name_set and f"{ref}/" not in defs:
                errors.append(f"referencia pkg:/{ref} nao existe dentro do pacote")

        # versao do manifest interno x nome do arquivo
        if "manifest" in name_set:
            inner = {}
            for line in archive.read("manifest").decode("utf-8-sig").splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    key, value = line.split("=", 1)
                    inner[key.strip()] = value.strip()
            inner_version = app_version(inner)
            if inner_version not in package.name:
                warnings.append(
                    f"nome do zip ({package.name}) nao contem a versao do manifest ({inner_version})"
                )

    meta_file = DIST / "build.json"
    if meta_file.is_file():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            meta = {}
        if meta.get("sha256") and meta.get("file") == package.name:
            if sha256(package) != meta["sha256"]:
                errors.append("sha256 do zip diverge do dist/build.json (pacote alterado apos o build)")

    if package.stat().st_size > 4 * 1024 * 1024:
        warnings.append(f"pacote com {package.stat().st_size / 1024 / 1024:.1f} MiB (canais grandes carregam mais devagar)")

    return errors, warnings


# --------------------------------------------------------------------------- #
# rede / ECP
# --------------------------------------------------------------------------- #
def resolve_ip(ip: str | None) -> str:
    ip = ip or os.environ.get("ROKU_IP") or ""
    ip = ip.strip()
    if not ip:
        raise RokuError(
            "informe a TV com --ip, defina ROKU_IP=... ou rode 'python3 tools/roku.py devices'"
        )
    return ip


def http(url: str, data: bytes | None = None, headers: dict[str, str] | None = None,
         password: str | None = None, timeout: float = 15.0) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
    handlers: list[urllib.request.BaseHandler] = []
    if password is not None:
        manager = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        origin = f"http://{urllib.parse.urlsplit(url).hostname}/"
        manager.add_password(None, origin, "rokudev", password)
        handlers.append(urllib.request.HTTPDigestAuthHandler(manager))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read() or b""
    except urllib.error.URLError as exc:
        raise RokuError(f"nao consegui falar com {url}: {exc.reason}") from exc


def device_info(ip: str) -> dict[str, str]:
    status, body = http(f"http://{ip}:{ECP_PORT}/query/device-info", timeout=4)
    if status != 200:
        raise RokuError(f"{ip} nao respondeu como Roku em :{ECP_PORT} (HTTP {status})")
    text = body.decode("utf-8", "replace")
    fields = ("friendly-device-name", "model-name", "serial-number", "software-version")
    return {f: (re.search(rf"<{f}>([^<]*)</{f}>", text) or [None, ""])[1] for f in fields}


def _ssdp_find(timeout: float = 3.0) -> set[str]:
    """SSDP M-SEARCH com ST=roku:ecp (porta 1900). Pode vir vazio em redes com
    multicast bloqueado; o chamador cai para a varredura ECP."""
    message = (
        "M-SEARCH * HTTP/1.1\r\n"
        "HOST: 239.255.255.250:1900\r\n"
        'MAN: "ssdp:discover"\r\n'
        "MX: 2\r\n"
        "ST: roku:ecp\r\n"
        "\r\n"
    ).encode()
    ips: set[str] = set()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    sock.settimeout(0.5)
    try:
        for _ in range(2):
            sock.sendto(message, ("239.255.255.250", 1900))
        end = time.time() + timeout
        while time.time() < end:
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            text = data.decode("utf-8", "replace")
            if re.search(r"(?i)^(ST|USN):\s*\S*roku", text, re.M):
                ips.add(addr[0])
    except OSError:
        pass
    finally:
        sock.close()
    return ips


def _local_ipv4() -> str | None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))  # nao envia pacote; so resolve a rota
        return sock.getsockname()[0]
    except OSError:
        return None
    finally:
        sock.close()


def _probe_ecp(ip: str, timeout: float = 0.3) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((ip, ECP_PORT)) == 0


def _scan_ecp(timeout: float = 0.3, workers: int = 128) -> set[str]:
    """Varredura TCP na /24 local na porta ECP (fallback do SSDP)."""
    from concurrent.futures import ThreadPoolExecutor

    own = _local_ipv4()
    if not own:
        return set()
    prefix = own.rsplit(".", 1)[0]
    candidates = [f"{prefix}.{i}" for i in range(1, 255) if f"{prefix}.{i}" != own]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        alive = [ip for ip, ok in zip(candidates, pool.map(lambda ip: _probe_ecp(ip, timeout), candidates)) if ok]
    return set(alive)


def discover(timeout: float = 3.0, quiet: bool = False) -> list[dict[str, str]]:
    ips = _ssdp_find(timeout)
    method = "SSDP"
    if not ips:
        if not quiet:
            print("SSDP sem resposta (multicast bloqueado?); varrendo a rede na porta ECP...", file=sys.stderr)
        ips = _scan_ecp()
        method = "varredura ECP"
    devices = []
    for ip in sorted(ips, key=lambda value: tuple(int(part) for part in value.split("."))):
        try:
            info = device_info(ip)
        except RokuError:
            continue
        devices.append({"ip": ip, **info, "found_by": method})
    return devices


def _install_body(package: Path) -> tuple[bytes, str]:
    boundary = "----roku" + uuid.uuid4().hex
    parts: list[bytes] = []

    def field(name: str, value: str) -> None:
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )

    field("mysubmit", "Install")
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="archive"; filename="{package.name}"\r\n'
            f"Content-Type: application/zip\r\n\r\n"
        ).encode()
        + package.read_bytes()
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), boundary


# /plugin_install e o endpoint do portal de dev; /install fica como fallback
# para firmwares antigos.
INSTALL_PATHS = ("/plugin_install", "/install")


def install(ip: str, package: Path, password: str) -> str:
    body, boundary = _install_body(package)
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    not_found: list[str] = []

    for path in INSTALL_PATHS:
        status, response = http(
            f"http://{ip}{path}",
            data=body,
            headers=headers,
            password=password,
            timeout=90,
        )
        html = response.decode("utf-8", "replace")

        if status == 404:
            not_found.append(path)
            continue
        if status == 401:
            raise RokuError(
                "senha do modo desenvolvedor recusada (HTTP 401); o usuario e sempre 'rokudev'"
            )
        if status != 200:
            raise RokuError(f"portal de dev respondeu HTTP {status} em {path}")

        if "Install Success" in html:
            return "Install Success"
        if "Identical" in html:
            return "Identical to previous version"

        messages = re.findall(r"<font color=\"red\">([^<]+)</font>", html)
        detail = messages[0].strip() if messages else html.strip()[:300]
        raise RokuError(f"instalacao falhou: {detail or 'resposta inesperada do portal'}")

    raise RokuError(
        "nenhum endpoint de instalacao respondeu (404 em "
        + ", ".join(not_found)
        + "). Confira 'Enable installer' nas configuracoes de desenvolvedor da TV."
    )


def launch(ip: str, app_id: str = DEV_APP_ID) -> None:
    status, _ = http(f"http://{ip}:{ECP_PORT}/launch/{app_id}", data=b"", timeout=15)
    if status not in (200, 204):
        raise RokuError(f"ECP recusou o launch de '{app_id}' (HTTP {status})")


def stream_logs(ip: str, seconds: float | None = None) -> None:
    sock = socket.socket()
    sock.settimeout(1.0)
    try:
        sock.connect((ip, DEBUG_PORT))
    except OSError as exc:
        raise RokuError(
            f"console de debug (:{DEBUG_PORT}) indisponivel em {ip}: {exc}. "
            "Ative 'Enable debug console' nas configuracoes de desenvolvedor da TV."
        ) from exc

    print(f"--- console {ip}:{DEBUG_PORT} (Ctrl+C para sair) ---")
    end = time.time() + seconds if seconds else None
    try:
        while end is None or time.time() < end:
            try:
                chunk = sock.recv(4096)
            except socket.timeout:
                continue
            if not chunk:
                break
            sys.stdout.write(chunk.decode("utf-8", "replace"))
            sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        sock.close()


# --------------------------------------------------------------------------- #
# bump de versao + release
# --------------------------------------------------------------------------- #
SEMVER_PARTS = ("major", "minor", "build")


def _manifest_int(manifest: dict[str, str], key: str) -> int:
    raw = (manifest.get(key) or "0").strip()
    try:
        return int(raw)
    except ValueError as exc:
        raise RokuError(f"manifest: '{key}={raw}' nao e um numero inteiro") from exc


def next_versions(manifest: dict[str, str], part: str) -> dict[str, str]:
    major = _manifest_int(manifest, "major_version")
    minor = _manifest_int(manifest, "minor_version")
    build = _manifest_int(manifest, "build_version")

    if part == "build":
        build += 1
    elif part == "minor":
        minor, build = minor + 1, 0
    elif part == "major":
        major, minor, build = major + 1, 0, 0
    else:
        raise RokuError(f"parte invalida: {part} (use build, minor ou major)")

    return {"major_version": str(major), "minor_version": str(minor), "build_version": str(build)}


def apply_versions(text: str, versions: dict[str, str]) -> str:
    """Troca so as linhas de versao, preservando comentarios e formato."""
    out: list[str] = []
    seen: set[str] = set()
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        match = re.match(r"^(\s*)([A-Za-z0-9_]+)\s*=\s*(.*)$", body)
        if match and match.group(2) in versions:
            key = match.group(2)
            seen.add(key)
            out.append(f"{match.group(1)}{key}={versions[key]}{ending}")
        else:
            out.append(line)

    missing = [key for key in ("major_version", "minor_version", "build_version") if key not in seen]
    if missing:
        if out and not out[-1].endswith(("\n", "\r")):
            out[-1] += "\n"
        for key in missing:
            out.append(f"{key}={versions[key]}\n")
    return "".join(out)


def git(*args: str, check: bool = True) -> str:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if check and result.returncode != 0:
        raise RokuError(f"git {' '.join(args)} falhou: {(result.stderr or result.stdout).strip()}")
    return result.stdout.strip()


def git_ok(*args: str) -> bool:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).returncode == 0


def github_repo_slug() -> str | None:
    url = git("remote", "get-url", "origin", check=False)
    match = re.match(
        r"(?:https?://(?:[^@/]+@)?github\.com/|git@github\.com:)([^/]+)/([^/]+?)(?:\.git)?/?$", url
    )
    return f"{match.group(1)}/{match.group(2)}" if match else None


def cmd_bump(args: argparse.Namespace) -> int:
    if not git_ok("rev-parse", "--git-dir"):
        raise RokuError("bump precisa rodar dentro de um repositorio git")

    dirty = git("status", "--porcelain", "--untracked-files=no")
    if dirty:
        raise RokuError(
            "ha alteracoes nao commitadas; commite (ou 'git stash') antes de lancar versao:\n"
            + "\n".join(f"  {line}" for line in dirty.splitlines())
        )

    manifest = read_manifest()
    versions = next_versions(manifest, args.part)
    new_version = ".".join(versions[key] for key in ("major_version", "minor_version", "build_version"))
    old_version = app_version(manifest)
    tag = f"v{new_version}"
    branch = git("rev-parse", "--abbrev-ref", "HEAD")

    if branch != "main":
        print(f"  ! branch atual e '{branch}', nao 'main'")
    if git_ok("rev-parse", "-q", "--verify", f"refs/tags/{tag}"):
        raise RokuError(f"a tag {tag} ja existe localmente")
    if git_ok("ls-remote", "--exit-code", "--tags", "origin", tag):
        raise RokuError(f"a tag {tag} ja existe no remoto")

    print(f"versao : {old_version} -> {new_version}  ({args.part})")
    print(f"tag    : {tag}")
    if args.dry_run:
        print("  (dry-run: nada foi alterado)")
        return 0

    original = MANIFEST.read_text(encoding="utf-8")
    MANIFEST.write_text(apply_versions(original, versions), encoding="utf-8")
    try:
        package, _ = build(verbose=False)
        errors, _ = verify_package(package)
        if errors:
            raise RokuError("pacote invalido: " + "; ".join(errors))
    except Exception:
        MANIFEST.write_text(original, encoding="utf-8")
        print("  versao revertida no manifest (nada foi commitado)", file=sys.stderr)
        raise

    git("add", "manifest")
    git("commit", "-m", f"release {new_version}")
    git("tag", "-a", tag, "-m", f"release {new_version}")
    print(f"  ok commit + tag {tag}")

    if args.no_push:
        print("  para publicar:")
        print(f"    git push origin {branch}")
        print(f"    git push origin {tag}")
        return 0

    try:
        git("push", "origin", branch)
        git("push", "origin", tag)
    except RokuError:
        print(f"  ! push falhou; o commit e a tag {tag} ficaram locais", file=sys.stderr)
        raise

    print(f"  ok push {branch} + {tag}")
    repo = github_repo_slug()
    if repo:
        print(f"     release: https://github.com/{repo}/releases/tag/{tag}")
    print("     acompanhe a CI com: gh run watch")
    return 0


# --------------------------------------------------------------------------- #
# watch: redeploy automatico ao salvar
# --------------------------------------------------------------------------- #
def _snapshot() -> dict[str, int]:
    return {str(path): path.stat().st_mtime_ns for path in package_files()}


def _deploy_once(ip: str, password: str) -> bool:
    try:
        package, _ = build(verbose=False, summary=False)
        errors, _ = verify_package(package)
        if errors:
            raise RokuError("pacote invalido: " + "; ".join(errors))
        result = install(ip, package, password)
        print(f"  ok {time.strftime('%H:%M:%S')} {package.name} -> {result}")
        launch(ip)
        return True
    except RokuError as exc:
        print(f"  x {time.strftime('%H:%M:%S')} {exc}")
        return False


def _start_log_stream(ip: str, stop: threading.Event) -> None:
    try:
        sock = socket.create_connection((ip, DEBUG_PORT), timeout=3)
    except OSError:
        print(f"  ! console {ip}:{DEBUG_PORT} indisponivel (sem logs)")
        return
    sock.settimeout(1.0)

    def worker() -> None:
        with sock:
            while not stop.is_set():
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    return
                if not chunk:
                    return
                sys.stdout.write(chunk.decode("utf-8", "replace"))
                sys.stdout.flush()

    threading.Thread(target=worker, daemon=True).start()


def cmd_watch(args: argparse.Namespace) -> int:
    ip = resolve_ip(args.ip)
    password = args.password or os.environ.get("ROKU_DEV_PASSWORD")
    if not password:
        if not sys.stdin.isatty():
            raise RokuError("defina ROKU_DEV_PASSWORD ou use --password")
        password = getpass(f"senha do modo desenvolvedor ({ip}): ")

    stop = threading.Event()
    if not args.no_logs:
        _start_log_stream(ip, stop)

    print(f"watch: enviando para {ip} (Ctrl+C para parar)")
    _deploy_once(ip, password)

    try:
        last = _snapshot()
    except RokuError:
        last = {}
    print(f"vigiando source/, components/ e manifest (a cada {args.interval:g}s)")

    try:
        while True:
            time.sleep(args.interval)
            try:
                current = _snapshot()
            except RokuError as exc:
                print(f"  ! {exc}")
                continue
            if current == last:
                continue
            time.sleep(args.debounce)
            try:
                last = _snapshot()
            except RokuError:
                last = current
            print("  ~ alteracao detectada")
            _deploy_once(ip, password)
    except KeyboardInterrupt:
        stop.set()
        print("\nwatch: parado")
        return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def cmd_validate(args: argparse.Namespace) -> int:
    manifest = read_manifest()
    files = package_files(tuple(args.include))
    errors, warnings = validate(manifest, files)
    for warn in warnings:
        print(f"  ! {warn}")
    for err in errors:
        print(f"  x {err}")
    if errors:
        return 1
    print(f"  ok manifest valido, {len(files)} arquivo(s) prontos para empacotar")
    return 0


def cmd_package(args: argparse.Namespace) -> int:
    try:
        build(tuple(args.include), verbose=not args.quiet)
    except RokuError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    package = Path(args.file).resolve() if args.file else latest_package()
    try:
        errors, warnings = verify_package(package)
    except RokuError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 1
    print(f"pacote: {package}")
    for warn in warnings:
        print(f"  ! {warn}")
    for err in errors:
        print(f"  x {err}")
    if errors:
        return 1
    with zipfile.ZipFile(package) as archive:
        count = len([n for n in archive.namelist() if not n.endswith("/")])
    size = package.stat().st_size / 1024
    print(f"  ok {count} arquivo(s), {size:.1f} KiB, manifest na raiz, referencias resolvidas")
    return 0


def cmd_devices(args: argparse.Namespace) -> int:
    devices = discover()
    if not devices:
        print("nenhum Roku encontrado. Tente passar --ip direto.", file=sys.stderr)
        return 1
    for device in devices:
        print(f"{device['ip']:<15} {device.get('friendly-device-name') or '?'} "
              f"({device.get('model-name') or '?'}, OS {device.get('software-version') or '?'})")
    return 0


def cmd_deploy(args: argparse.Namespace) -> int:
    ip = resolve_ip(args.ip)
    password = args.password or os.environ.get("ROKU_DEV_PASSWORD")
    if not password:
        if not sys.stdin.isatty():
            raise RokuError("defina ROKU_DEV_PASSWORD ou use --password (senha do modo desenvolvedor)")
        password = getpass(f"senha do modo desenvolvedor ({ip}): ")

    if args.file:
        package = Path(args.file).resolve()
        if not package.is_file():
            raise RokuError(f"arquivo nao encontrado: {package}")
    elif args.no_build:
        package = latest_package()
    else:
        package, _ = build(tuple(args.include), verbose=not args.quiet)

    result = install(ip, package, password)
    print(f"  ok {package.name} -> {ip}: {result}")
    if not args.no_launch:
        launch(ip)
        print(f"  ok launch {DEV_APP_ID}")
        if args.logs:
            time.sleep(1.0)
            stream_logs(ip, args.logs)
    return 0


def cmd_launch(args: argparse.Namespace) -> int:
    ip = resolve_ip(args.ip)
    launch(ip)
    print(f"  ok launch {DEV_APP_ID} em {ip}")
    return 0


def cmd_logs(args: argparse.Namespace) -> int:
    stream_logs(resolve_ip(args.ip), args.seconds)
    return 0


def main(argv: list[str] | None = None) -> int:
    try:  # saida em tempo real tambem quando nao ha terminal (CI, pipes)
        sys.stdout.reconfigure(line_buffering=True)
    except (AttributeError, ValueError):
        pass

    parser = argparse.ArgumentParser(
        prog="roku.py",
        description="Build, validacao e deploy de canais Roku sem dependencias externas.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "exemplos:\n"
            "  python3 tools/roku.py package\n"
            "  python3 tools/roku.py deploy --ip 192.168.2.103 --logs 15\n"
            "  python3 tools/roku.py bump build --dry-run\n"
            "  ROKU_IP=192.168.2.103 ROKU_DEV_PASSWORD=... python3 tools/roku.py deploy\n"
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--ip", help="IP da TV (ou ROKU_IP)")
        p.add_argument("--include", action="append", default=[],
                       help="diretorio extra a incluir no pacote (repetivel)")
        p.add_argument("--quiet", action="store_true", help="sem a lista de arquivos")

    p = sub.add_parser("validate", help="valida manifest, entrypoint e referencias pkg:/")
    common(p)
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("package", help="gera dist/<slug>-<versao>.zip + dist/build.json")
    common(p)
    p.set_defaults(func=cmd_package)

    p = sub.add_parser("verify", help="inspeciona o zip gerado (estrutura, refs, sha256)")
    p.add_argument("--file", help="zip especifico (padrao: o mais recente de dist/)")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("bump", help="sobe a versao, builda, commita, taga e pusha")
    p.add_argument("part", choices=SEMVER_PARTS,
                   help="build (1.0.0->1.0.1), minor (->1.1.0) ou major (->2.0.0)")
    p.add_argument("--dry-run", action="store_true", help="mostra o plano sem alterar nada")
    p.add_argument("--no-push", action="store_true", help="commita e taga, sem enviar ao remoto")
    p.set_defaults(func=cmd_bump)

    p = sub.add_parser("devices", help="descobre Rokus na rede via SSDP")
    p.set_defaults(func=cmd_devices)

    p = sub.add_parser("deploy", help="build + sideload + launch (+ logs)")
    common(p)
    p.add_argument("--file", help="instala um zip especifico em vez de buildar")
    p.add_argument("--no-build", action="store_true", help="usa o zip mais recente de dist/")
    p.add_argument("--password", help="senha do modo desenvolvedor (ou ROKU_DEV_PASSWORD)")
    p.add_argument("--no-launch", action="store_true", help="instala sem abrir o canal")
    p.add_argument("--logs", type=float, nargs="?", const=15.0, metavar="SEGUNDOS",
                   help="abre o console de debug depois do launch")
    p.set_defaults(func=cmd_deploy)

    p = sub.add_parser("watch", help="redeploy automatico ao salvar (Ctrl+C para parar)")
    common(p)
    p.add_argument("--password", help="senha do modo desenvolvedor (ou ROKU_DEV_PASSWORD)")
    p.add_argument("--interval", type=float, default=1.0, metavar="SEG",
                   help="intervalo de checagem (padrao: 1s)")
    p.add_argument("--debounce", type=float, default=0.4, metavar="SEG",
                   help="espera apos detectar mudanca (padrao: 0.4s)")
    p.add_argument("--no-logs", action="store_true", help="nao abre o console 8085")
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("launch", help="abre o canal de dev na TV")
    p.add_argument("--ip", help="IP da TV (ou ROKU_IP)")
    p.set_defaults(func=cmd_launch)

    p = sub.add_parser("logs", help="stream do console de debug (telnet 8085)")
    p.add_argument("--ip", help="IP da TV (ou ROKU_IP)")
    p.add_argument("--seconds", type=float, help="encerra apos N segundos")
    p.set_defaults(func=cmd_logs)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except RokuError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
