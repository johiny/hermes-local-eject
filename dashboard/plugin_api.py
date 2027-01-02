"""local-eject — backend half.

Ejects the model the managed llama.cpp runtime is holding and, when needed, turns the whole engine
off. It runs inside the gateway process, so it reuses the supervisor Settings → Local models uses
(no invented ports or api-keys).

Routes (mounted at /api/plugins/local-eject/):
  GET  /state      -> {server, models, resident, vram}
  GET  /operation  -> current or recent result by job_id for background requests
  POST /switch     -> validate target, eject the named source, then load under one lock
  POST /mount      -> {ok, mounted}; fires the `before_load` lifecycle hooks first
  POST /eject      -> {ok, ejected, vram_before_mb, vram_after_mb}
  POST /stop       -> {ok}
  GET  /hooks      -> configured lifecycle hooks and their most recent results
  POST /hooks/run  -> {ok, results}; fire one event on demand (body: {event, model?})
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from fastapi import APIRouter

logger = logging.getLogger(__name__)

router = APIRouter()


def _hooks():
    """Import `lifecycle_hooks.py` from the plugin root by path, cached.

    The dashboard mounts this module under a name of its own choosing and `local-eject` is not a
    valid Python identifier, so a relative import is not guaranteed here.
    """
    cached = sys.modules.get("local_eject_lifecycle_hooks")
    if cached is not None:
        return cached
    import importlib.util

    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("local_eject_lifecycle_hooks", root / "lifecycle_hooks.py")
    if spec is None or spec.loader is None:
        raise ImportError("lifecycle_hooks.py not found next to the plugin")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _native():
    """Import `native_load.py` (the `pre_api_request` half) by path, cached — same reason as above."""
    cached = sys.modules.get("local_eject_native_load")
    if cached is not None:
        return cached
    import importlib.util

    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("local_eject_native_load", root / "native_load.py")
    if spec is None or spec.loader is None:
        raise ImportError("native_load.py not found next to the plugin")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module

_RESIDENT = ("loaded", "ready")
_VRAM_TTL_S = 3.0
_vram_lock = threading.Lock()
_vram_cache: tuple[float, dict[str, int] | None] = (0.0, None)

# Files that live next to chat models but are not chat models.
_NOT_A_MODEL = ("mmproj", "encoder", "clip", "vision", "embed")
_SCAN_TTL_S = 15.0
_scan_lock = threading.Lock()
_scan_cache: tuple[float, dict[str, Any] | None] = (0.0, None)


# ── runtime plumbing ─────────────────────────────────────────


def _supervisor():
    """The managed runtime owned by THIS process, or None (another process owns it)."""
    try:
        from hermes_cli.local_runtime import bootstrap

        return bootstrap.get_supervisor()
    except Exception:  # pragma: no cover - the gateway always has it
        logger.debug("local-eject: no bootstrap module", exc_info=True)
        return None


def _state() -> dict[str, Any] | None:
    """Only non-secret metadata. A marker alone never grants process control."""
    sup = _supervisor()
    if sup is not None:
        return {"pid": getattr(getattr(sup, "proc", None), "pid", None)}
    try:
        from hermes_cli.local_runtime.supervisor import state_path

        if state_path().is_file():
            return {"unverified": True}
    except Exception:
        pass
    return None


def _models() -> dict[str, str] | None:
    """Every model the router knows about, or None when it does not answer at all.

    None is the honest "engine is not serving" signal: the chip hides instead of
    claiming the rig is free because a stale state file exists.
    """
    return _client()[1]


def _presets_path() -> Path:
    """`presets.ini` next to `server.json` — the router's own model list."""
    try:
        from hermes_cli.local_runtime.supervisor import state_path

        return state_path().parent / "presets.ini"
    except Exception:
        return _runtime_root / "runtimes" / "llamacpp" / "presets.ini"


def _presets() -> dict[str, dict[str, str]]:
    """`{model_id: {path, ctx}}` from the router presets, empty when unreadable."""
    import configparser
    import hashlib

    path = _presets_path()
    if not path.is_file():
        return {}
    parser = configparser.ConfigParser(interpolation=None)
    try:
        raw = path.read_bytes()
        parser.read_string(raw.decode("utf-8-sig"))
        revision = hashlib.sha256(raw).hexdigest()
    except Exception:
        logger.debug("local-eject: presets.ini unreadable", exc_info=True)
        return {}
    presets: dict[str, dict[str, str]] = {}
    for section in parser.sections():
        presets[section] = {
            "revision": revision,
            "path": (parser.get(section, "model", fallback="") or "").strip(),
            "ctx": (parser.get(section, "ctx-size", fallback="") or "").strip(),
        }
    return presets


def _model_dirs() -> list[Path]:
    """Folders worth scanning: wherever the presets point, plus `hermes/models`."""
    candidates = [Path(meta["path"]).parent for meta in _presets().values() if meta["path"]]
    candidates.append(_runtime_root / "models")
    seen: set[str] = set()
    out: list[Path] = []
    for folder in candidates:
        key = str(folder).lower()
        if key in seen or not folder.is_dir():
            continue
        seen.add(key)
        out.append(folder)
    return out


def _disk_models() -> list[dict[str, Any]]:
    """Chat GGUFs on disk (mmproj/encoders/embeddings filtered out)."""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for folder in _model_dirs():
        try:
            files = sorted(folder.glob("*.gguf"))
        except OSError:
            continue
        for file in files:
            name = file.name.lower()
            if any(skip in name for skip in _NOT_A_MODEL):
                continue
            key = str(file).lower()
            if key in seen:
                continue
            seen.add(key)
            try:
                size = file.stat().st_size
            except OSError:
                continue
            rows.append({"id": file.stem, "path": str(file), "size_mb": round(size / 1048576)})
    return sorted(rows, key=lambda row: row["id"].lower())


def discover(force: bool = False) -> dict[str, Any]:
    """Re-read presets + disk so deleted or newly copied models show up.

    The UI polls this through /state with a short TTL; the Refresh button calls it with
    force=True. A preset whose file no longer exists stays listed (the router still
    advertises it) but is reported as `exists: false` so the menu can grey it out.
    """
    global _scan_cache

    with _scan_lock:
        cached_ts, cached = _scan_cache
        if not force and cached is not None and time.time() - cached_ts < _SCAN_TTL_S:
            return cached

        presets = _presets()
        on_disk = {row["id"].lower(): row for row in _disk_models()}
        entries: list[dict[str, Any]] = []

        for model_id, meta in presets.items():
            path = Path(meta["path"]) if meta["path"] else None
            exists = bool(path and path.is_file())
            size_mb = 0
            if exists:
                try:
                    size_mb = round(path.stat().st_size / 1048576)
                except OSError:
                    exists = False
            entries.append(
                {
                    "ctx": meta.get("ctx") or "",
                    "revision": meta.get("revision"),
                    "exists": exists,
                    "id": model_id,
                    "path": meta["path"],
                    "size_mb": size_mb,
                    "staged": True,
                }
            )
            on_disk.pop(model_id.lower(), None)
            if path:
                on_disk.pop(path.stem.lower(), None)

        for row in on_disk.values():
            entries.append({**row, "ctx": "", "exists": True, "staged": False})

        strata = strata_models()

        payload = {
            "count": len(entries) + len(strata),
            "strata": strata,
            "dirs": [str(folder) for folder in _model_dirs()],
            "entries": entries,
            "missing": [row["id"] for row in entries if not row["exists"]],
            "scanned_at": time.strftime("%H:%M:%S"),
            "unstaged": [row["id"] for row in entries if not row["staged"]],
        }
        _scan_cache = (time.time(), payload)
        return payload


def _cli_env(*, strata=False):
    """Build a fresh child environment. Never forward arbitrary prefixes."""
    names = ("TEMP", "TMP", "TMPDIR")
    if os.name == "nt":
        # NVML on Windows can fail to initialize without ProgramFiles.
        names += ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PROGRAMFILES")
    if strata:
        names += (
            "PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE",
            "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME",
            "XDG_RUNTIME_DIR", "CUDA_VISIBLE_DEVICES", "CUDA_DEVICE_ORDER",
            "HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES", "NVIDIA_VISIBLE_DEVICES",
            "STRATA_INSTALL_DIR", "STRATA_COMPONENTS_DIR", "STRATA_SETTINGS_FILE",
            "STRATA_PROFILE_DIR", "STRATA_RUNTIME_DIR", "STRATA_PRESET_DIR",
            "STRATA_TUNE_DIR", "STRATA_REQUIRE_SIGNED_COMPONENTS", "STRATA_NO_ACQUIRE",
        )
        if os.name == "nt":
            names += ("USERPROFILE", "LOCALAPPDATA", "APPDATA", "PROGRAMDATA",
                      "PROGRAMFILES(X86)", "PATHEXT")
    return {key: os.environ[key] for key in names if key in os.environ}


def _vram() -> dict[str, int] | None:
    """GPU memory used/total via nvidia-smi (cached: the chip polls this)."""
    global _vram_cache
    now = time.monotonic()
    with _vram_lock:
        stamp, cached = _vram_cache
        if cached is not None and now - stamp < _VRAM_TTL_S:
            return cached
    exe = shutil.which("nvidia-smi")
    result: dict[str, int] | None = None
    if exe:
        try:
            out = subprocess.run(  # noqa: S603 - fixed argv, no shell
                [exe, "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                env=_cli_env(), stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if out.returncode == 0 and out.stdout.strip():
                used, total = out.stdout.strip().splitlines()[0].split(",")[:2]
                result = {"used_mb": int(float(used)), "total_mb": int(float(total))}
        except Exception:
            logger.debug("local-eject: nvidia-smi probe failed", exc_info=True)
    with _vram_lock:
        _vram_cache = (now, result)
    return result


# ── Strata (a second, non-router runtime) ────────────────────
# Strata serves its own model from :8080 and keeps no entry in server.json, so the
# router helpers above never see it. Override the address with LOCAL_EJECT_STRATA_URL.

def _strata_port():
    try:
        port = json.loads((_job_dir() / "strata-port.json").read_text("utf-8"))
        if type(port) is int and 1 <= port <= 65535:
            return port
    except (OSError, ValueError):
        pass
    return None


def _strata_url():
    port = _strata_port()
    if port:
        return f"http://127.0.0.1:{port}"
    return (os.environ.get("LOCAL_EJECT_STRATA_URL") or "http://127.0.0.1:8080").rstrip("/")


@router.post("/strata/port")
def save_strata_port(body: dict):
    import tempfile
    port = body.get("port")
    if type(port) is not int or not 1 <= port <= 65535:
        return {"ok": False, "error": "invalid"}
    lock = _claim()
    if lock is None:
        return {"ok": False, "error": "busy"}
    with lock:
        if _strata_live():
            return {"ok": False, "error": "active"}
        folder = _job_dir()
        with tempfile.NamedTemporaryFile("w", dir=folder, delete=False) as out:
            json.dump(port, out)
        try:
            os.replace(out.name, folder / "strata-port.json")
        finally:
            Path(out.name).unlink(missing_ok=True)
    return {"ok": True, "port": port}


def _strata_call(path: str, payload: dict | None = None, timeout: float = 8) -> Any:
    body = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(
        f"{_strata_url()}{path}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8", "replace")
    return json.loads(raw) if raw.strip() else {}


def strata_status():
    """Metrics are optional. A failed probe cannot confirm an unload."""
    info = dict(url=_strata_url(), reachable=False, loaded=[], busy=False)
    try:
        rows = _strata_call("/v1/models", timeout=4)["data"]
        owned = [m for m in rows if m.get("owned_by") == "strata"]
        states = {m["id"]: m["status"]["value"] for m in owned}
        info.update(reachable=bool(owned),
                    loaded=[m for m, s in states.items() if s in _RESIDENT],
                    inactive=[m for m, s in states.items() if s in ("unloaded", "stopped")],
                    busy=any(s in ("loading", "unloading") for s in states.values()))
    except urllib.error.URLError as exc:
        if not isinstance(getattr(exc, "reason", None), ConnectionRefusedError):
            info["error"] = str(exc)[:160]
    except Exception as exc:
        info["error"] = str(exc)[:160]
    return info


def strata_unload(dry_run=True, expected=None):
    info = strata_status()
    if dry_run:
        return info
    if (not info["reachable"] or info["busy"] or info.get("error")
            or (expected is not None and sorted(info["loaded"]) != expected)):
        raise RuntimeError("Strata state changed or unavailable")
    if not info["loaded"]:
        return info
    _strata_call("/v1/unload", {}, timeout=180)
    after = strata_status()
    if (not after["reachable"] or after["loaded"] or after["busy"] or after.get("error")
            or not set(info["loaded"]).issubset(after.get("inactive", []))):
        raise RuntimeError("Strata unload not confirmed")
    return {**after, "unloaded": True, "unloaded_models": info["loaded"]}


def _strata_cli(*args, timeout=20):
    root = Path(os.environ.get("LOCALAPPDATA", "")) / "Strata" / "terminal" / "current"
    exe = root / "python" / "python.exe"
    if os.name == "nt" and root.is_absolute() and exe.is_file():
        command = [str(exe), "-E", "-s", "-X", "utf8", str(root / "strata.py")]
    elif os.name != "nt" and (tool := shutil.which("strata")):
        command = [tool]
    else:
        raise RuntimeError("Strata CLI unavailable")
    result = subprocess.run(
        [*command, *args, "--json"], capture_output=True, stdin=subprocess.DEVNULL,
        env=_cli_env(strata=True),
        timeout=timeout, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        data = json.loads(result.stdout)
    except ValueError:
        raise RuntimeError(result.stderr.strip()[-240:] or "Strata CLI failed")
    if result.returncode or not data.get("ok"):
        raise RuntimeError(str(data.get("error") or data.get("message") or "Strata CLI failed")[:240])
    return data


def strata_models():
    try:
        return [
            dict(id=m["id"], name=m.get("display_name") or m.get("name") or m["id"],
                 exists=m["component_status"] == "present", runtime="strata",
                 missing=[f.get("file") for f in m.get("missing", [])])
            for m in _strata_cli("models", "list")["models"]
        ]
    except Exception:
        logger.debug("Strata catalog unavailable", exc_info=True)
        return []


def _strata_live():
    try:
        rows = _strata_call("/v1/models", timeout=2)["data"]
        return {m["id"]: m["status"]["value"] for m in rows if m.get("owned_by") == "strata"}
    except Exception:
        return {}


_strata_lock = threading.Lock()


def _runtime_home():
    # This identifies a machine-local runtime, independent of the active chat.
    # Keep it outside the package so reinstalls and updates preserve ownership.
    try:
        from hermes_constants import get_default_hermes_root
        home = get_default_hermes_root()
    except ImportError:
        home = (Path(os.environ["LOCALAPPDATA"]) / "hermes"
                if os.name == "nt" and os.getenv("LOCALAPPDATA") else Path.home() / ".hermes")
    return home


_runtime_root = _runtime_home()
_owner_file = _runtime_root / "local-eject" / "strata-owner.json"


def _plan_strata(model):
    import hashlib
    rows = _strata_cli("models", "list")["models"]
    row = next((m for m in rows if m["id"] == model), None)
    if not row or row["component_status"] != "present":
        raise ValueError("Strata · modelo desconocido o incompleto")
    config = row["source_config"]
    profiles = _strata_cli("profile", "list")["profiles"]
    profile = next((p["id"] for p in profiles if p["id"].startswith("hermes-")
                    and p["source_config"] == config), None)
    if not profile:
        profile = "hermes-" + hashlib.sha256(config.encode()).hexdigest()[:16]
        _strata_cli("profile", "create", profile, "--from-config", config)
    args = ["--profile", profile]
    plan = _strata_cli("runtime", "start", *args, "--plan")["plan"]["launch"]
    opts = plan["effective"]
    port = _strata_port()
    if (port and plan["source_config"] == config and opts["host"] in ("localhost", "127.0.0.1")
            and int(opts["port"]) != port):
        _strata_cli("profile", "set", profile, f"port={port}")
        plan = _strata_cli("runtime", "start", *args, "--plan")["plan"]["launch"]
        opts = plan["effective"]
    if (plan["source_config"] != config or opts["host"] not in ("localhost", "127.0.0.1")
            or _strata_url() not in (f"http://localhost:{opts['port']}", f"http://127.0.0.1:{opts['port']}")):
        raise ValueError("Strata · revisa el perfil y el puerto en Local Eject")
    return args


def _start_strata(model, plan=None):
    args = plan or _plan_strata(model)
    run = _strata_cli("runtime", "start", *args, "--wait", "300", timeout=350)
    owner = {k: run[k] for k in ("profile", "owner_id", "instance_id")}
    owner["model"] = model
    _owner_file.parent.mkdir(exist_ok=True)
    import tempfile
    with tempfile.NamedTemporaryFile(mode="w", dir=_owner_file.parent, encoding="utf-8",
                                     delete=False) as tmp:
        json.dump(owner, tmp)
    try:
        os.replace(tmp.name, _owner_file)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def _strata_action(body, eject=False, *, plan=None, require_stop=False):
    model = body.get("model_id")
    if not _strata_lock.acquire(blocking=False):
        return {"ok": False, "error": "Strata · operación en curso"}
    try:
        if not isinstance(model, str) or not model:
            raise ValueError("Strata · selecciona un modelo")
        live = _strata_live()
        if live and model not in live:
            raise ValueError("Strata · otro modelo ocupa el servidor")
        if eject:
            if not live:
                raise ValueError("Strata · servidor no disponible")
            owner = json.loads(_owner_file.read_text("utf-8")) if _owner_file.exists() else {}
            if owner.get("model") == model:
                current = _strata_cli("runtime", "status", "--profile", owner["profile"])
                if any(current.get(key) != owner[key] for key in ("owner_id", "instance_id")):
                    _owner_file.unlink(missing_ok=True)
                    owner = {}
            if owner.get("model") == model:
                _strata_cli("runtime", "stop", "--profile", owner["profile"],
                            "--if-owner-id", owner["owner_id"], "--if-instance-id", owner["instance_id"],
                            "--wait", "120", timeout=140)
                _owner_file.unlink(missing_ok=True)
            else:
                if require_stop:
                    raise RuntimeError("Stop the external Strata server before changing its model")
                _strata_call("/v1/unload", {}, timeout=180)
            if _strata_live().get(model) == "loaded":
                raise RuntimeError("Strata · el modelo sigue cargado")
            return {"ok": True, "ejected": [model], "runtime": "strata"}
        if not live:
            _start_strata(model, plan)
        elif live[model] != "loaded":
            _strata_call("/v1/load", {}, timeout=300)
        if _strata_live().get(model) != "loaded":
            raise RuntimeError("Strata · no se confirmó la carga del modelo")
        return {"ok": True, "mounted": model, "runtime": "strata"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:260], "runtime": "strata"}
    finally:
        _strata_lock.release()



# Only auxiliaries explicitly registered by their launcher are eligible.
# Never infer ownership from a process name, model flag, port or a missing parent.
_AUX_PREFIX = "local-eject:aux:"
_GC_MODES = ("configured", "clean", "deep", "zombies")
_GC_GRACE_S = max(0, float(os.environ.get("LOCAL_EJECT_GC_GRACE_S", "120")))


def _aux_entries():
    from hermes_cli import process_identity as identity

    # Let Hermes scope the ledger to this installation. Copy only identity
    # fields into reports, never command lines or other launch parameters.
    return [e for e in identity.ledger_entries(verified_only=True)
            if isinstance(e.get("purpose"), str) and e["purpose"].startswith(_AUX_PREFIX)]


def _aux_process(entry, mode):
    """Return a verified, eligible process or None. Uncertainty protects it."""
    import psutil
    from hermes_cli import process_identity as identity

    pid = entry.get("pid")
    parent = entry.get("spawner_pid")
    created = entry.get("create_time")
    born = entry.get("spawner_create")
    if (not isinstance(pid, int) or pid <= 1 or pid == os.getpid()
            or not isinstance(parent, int) or parent <= 1 or parent == pid
            or not created or not born or not 0 < born <= created
            or time.time() - created < _GC_GRACE_S
            or not entry["purpose"].removeprefix(_AUX_PREFIX).strip()):
        return None
    orphan = identity.spawner_is_dead(entry)
    if orphan is not (mode == "zombies"):
        return None
    proc = psutil.Process(pid)
    if identity.process_birth(proc) != created or not proc.is_running():
        return None
    if not orphan or os.name == "nt":
        if proc.ppid() != parent:
            return None
    if not orphan and identity.process_birth(psutil.Process(parent)) != born:
        return None
    if any(p.pid == pid for p in psutil.Process().parents()):
        return None
    router = int((_state() or {}).get("pid") or 0)
    if router and (pid == router or any(p.pid == router for p in proc.parents())):
        return None
    return proc


def _aux_plan(mode):
    if mode == "clean":
        return []
    import psutil
    rows = {}
    for entry in _aux_entries():
        try:
            proc = _aux_process(entry, mode)
            if proc is not None:
                rows[proc.pid] = dict(pid=proc.pid, created=entry["create_time"],
                                      owner=entry["spawner_pid"],
                                      role=entry["purpose"][len(_AUX_PREFIX):])
        except (psutil.Error, OSError, TypeError, ValueError):
            continue
    return sorted(rows.values(), key=lambda row: row["pid"])


def _stop_aux(row, mode):
    # Repeat identity and ownership checks immediately before signaling.
    import psutil

    for entry in _aux_entries():
        if (entry["pid"] != row["pid"] or entry.get("create_time") != row["created"]
                or entry.get("spawner_pid") != row["owner"]
                or entry.get("purpose") != _AUX_PREFIX + row["role"]):
            continue
        proc = _aux_process(entry, mode)
        if proc is None:
            break
        proc.terminate()
        try:
            proc.wait(timeout=6)
        except psutil.TimeoutExpired:
            if mode != "zombies":
                raise
            proc = _aux_process(entry, mode)
            if proc is None:
                break
            proc.kill()
            proc.wait(timeout=5)
        return
    raise RuntimeError("Process changed or no longer eligible")


def _fresh_vram():
    global _vram_cache
    with _vram_lock:
        _vram_cache = (0.0, None)
    return (_vram() or {}).get("used_mb")


_GC_DEFAULT = dict(llama=True, strata=True, helpers=False, orphans=False, comfy=False,
                   comfy_url="http://127.0.0.1:8188/free", free_memory=True, endpoints=[])


def _endpoint(url):
    import re
    from urllib.parse import urlsplit
    if not isinstance(url, str) or not re.fullmatch(
            r"http://(?:127\.0\.0\.1|localhost):[0-9]{1,5}/[a-zA-Z0-9_./~-]+", url):
        raise ValueError("Use http://127.0.0.1:PORT/path or http://localhost:PORT/path")
    parsed = urlsplit(url)
    if not parsed.port or ".." in parsed.path.split("/"):
        raise ValueError("Invalid port or path")
    return parsed.port, parsed.path


def _validate_gc(cfg):
    if not isinstance(cfg, dict) or set(cfg) != set(_GC_DEFAULT):
        raise ValueError("Invalid cleanup settings")
    for key, default in _GC_DEFAULT.items():
        if type(cfg[key]) is not type(default):
            raise ValueError(f"Invalid {key}")
    _endpoint(cfg["comfy_url"])
    if len(cfg["endpoints"]) > 10:
        raise ValueError("Maximum 10 endpoints")
    seen = {_endpoint(cfg["comfy_url"])} if cfg["comfy"] else set()
    for row in cfg["endpoints"]:
        if (not isinstance(row, dict) or set(row) != {"enabled", "url", "body"}
                or type(row["enabled"]) is not bool or not isinstance(row["body"], dict)
                or len(json.dumps(row["body"], allow_nan=False)) > 16384):
            raise ValueError("Each POST needs a JSON object (max 16 KiB)")
        key = _endpoint(row["url"])
        if row["enabled"]:
            if key in seen:
                raise ValueError("Duplicate endpoint")
            seen.add(key)
    return cfg


def _gc_settings():
    try:
        return _validate_gc(json.loads((_job_dir() / "cleanup.json").read_text("utf-8")))
    except FileNotFoundError:
        return {**_GC_DEFAULT, "endpoints": []}


@router.get("/gc/config")
def gc_config():
    return {"ok": True, "config": _gc_settings()}


@router.post("/gc/config")
def gc_save(body: dict):
    import tempfile
    try:
        cfg = _validate_gc(body)
        lock = _claim()
        if lock is None:
            return {"ok": False, "error": "Local Eject busy"}
        with lock:
            folder = _job_dir()
            with tempfile.NamedTemporaryFile("w", dir=folder, delete=False) as out:
                json.dump(cfg, out)
            try:
                os.replace(out.name, folder / "cleanup.json")
            finally:
                Path(out.name).unlink(missing_ok=True)
        return {"ok": True, "config": cfg}
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


def _local_request(port, path, payload=None):
    # No proxy, DNS resolution of user input, redirects, credentials or shell commands.
    from http.client import HTTPConnection
    conn = HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        if payload is None:
            conn.request("GET", path)
        else:
            conn.request("POST", path, json.dumps(payload).encode(), {"Content-Type": "application/json"})
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise RuntimeError(f"HTTP {response.status}")
        if payload is None:
            return json.loads(response.read(16384))
    finally:
        conn.close()


def _cleanup_posts(cfg):
    posts = []
    if cfg["comfy"]:
        posts.append((cfg["comfy_url"], {"unload_models": True, "free_memory": cfg["free_memory"]}, True))
    posts.extend((r["url"], r["body"], False) for r in cfg["endpoints"] if r["enabled"])
    return posts


def _gc_execute(mode, dry_run, expected=None):
    import hashlib

    before = _fresh_vram()
    failed = {}
    result = dict(ok=True, mode=mode, dry_run=dry_run, ejected=[], stopped=[], killed=[],
                  failed=failed, vram_before_mb=before, vram_after_mb=before)
    try:
        cfg = _gc_settings() if mode == "configured" else None
        posts = _cleanup_posts(cfg) if cfg else []
        if cfg:
            helpers = [dict(row, mode=kind) for key, kind in (("helpers", "deep"), ("orphans", "zombies"))
                       if cfg[key] for row in _aux_plan(kind)]
        else:
            helpers = _aux_plan(mode)
    except Exception as exc:
        return {**result, "ok": False, "error": f"Cannot verify cleanup settings or auxiliary registry: {exc}"}
    models = {}
    strata = {}
    if (cfg["llama"] if cfg else mode != "zombies"):
        client, catalog = _client()
        models = catalog or {}
        if catalog is None and _state():
            failed["llama.cpp"] = "Cannot verify router status"
    if (cfg["strata"] if cfg else mode != "zombies"):
        strata = strata_status()
        if strata.get("error"):
            failed["Strata"] = strata["error"]
    if any(s in ("loading", "unloading") for s in models.values()) or strata.get("busy"):
        return {**result, "ok": False, "error": "Model transition in progress"}

    resident = sorted(m for m, status in models.items() if status in _RESIDENT)
    targets = dict(mode=mode, llama=resident, strata=sorted(strata.get("loaded", [])), helpers=helpers)
    if cfg:
        targets["config"] = cfg
        result.update(endpoints=[url for url, _, _ in posts], accepted=[],
                      confirm=bool(helpers or any(not comfy for _, _, comfy in posts)))
    fingerprint = hashlib.sha256(json.dumps(targets, sort_keys=True).encode()).hexdigest()
    result.update(plan=fingerprint, would_eject=resident, auxiliaries=helpers, strata=strata)
    if expected is not None and expected != fingerprint:
        return {**result, "ok": False, "error": "Cleanup targets changed. Preview again."}
    if not dry_run:
        if targets["strata"]:
            try:
                result["strata"] = strata_unload(False, targets["strata"])
            except Exception as exc:
                failed["Strata"] = str(exc)[:200]
        for model in resident:
            try:
                _unload(client, model)
                result["ejected"].append(model)
            except Exception as exc:
                failed["llama.cpp · " + model] = str(exc)[:200]
        for row in helpers:
            try:
                kind = row.get("mode", mode)
                _stop_aux(row, kind)
                result["killed" if kind == "zombies" else "stopped"].append(row)
            except Exception as exc:
                failed[f"{row['role']} ({row['pid']})"] = str(exc)[:200]
        for url, payload, comfy in posts:
            try:
                port, path = _endpoint(url)
                if comfy or path.rstrip("/").endswith("/free"):
                    queue = _local_request(port, path.rstrip("/").rsplit("/", 1)[0] + "/prompt")
                    if queue["exec_info"]["queue_remaining"] != 0:
                        raise RuntimeError("ComfyUI · queue busy")
                _local_request(port, path, payload)
                result["accepted"].append(url)
            except Exception as exc:
                failed[url] = str(exc)[:160]
        if helpers or resident or targets["strata"] or posts:
            time.sleep(1)
            result["vram_after_mb"] = _fresh_vram()
    if failed:
        result.update(ok=False, error=" · ".join(f"{k}: {v}" for k, v in failed.items()))
    return result


def gc(dry_run=True, include_sidecar=None, *, mode="clean", background=False, plan=None):
    if mode not in _GC_MODES:
        return {"ok": False, "error": "Unknown cleanup mode"}
    if include_sidecar is False and mode != "clean":
        return {"ok": False, "error": "Auxiliary cleanup disabled"}
    if dry_run:
        return _gc_execute(mode, True)
    return _run_action("cleaning", {"background": background},
                       lambda: _gc_execute(mode, False, plan))


@router.post("/gc")
def gc_route(body: dict | None = None):
    body = body or {}
    mode = body.get("mode", "clean")
    preview = body.get("dry_run", False) is not False
    if mode != "clean" and not preview and not body.get("plan"):
        return {"ok": False, "error": "Preview this cleanup before applying it"}
    return gc(dry_run=preview, mode=mode, plan=body.get("plan"),
              include_sidecar=body.get("include_sidecar"), background=body.get("background"))



def _without_preset(raw, model_id):
    """Keep unrelated sections, comments, decision records, BOM and line endings."""
    import codecs
    import configparser

    text = raw.decode("utf-8-sig")
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(text)
    if model_id not in parser.sections() or model_id == "*":
        raise ValueError("Preset not found")
    parser.remove_section(model_id)
    keep = []
    skipping = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        header = parser.SECTCRE.match(stripped)
        if header:
            skipping = header["header"] == model_id
        if stripped.startswith("# hermes-decision:"):
            decision = json.loads(stripped.partition(":")[2])
            if decision.get("model_id") == model_id:
                continue
        if not skipping or not stripped or stripped.startswith(("#", ";")):
            keep.append(line)
    result = "".join(keep)
    check = configparser.ConfigParser(interpolation=None)
    check.read_string(result)
    if check != parser:
        raise ValueError("Ambiguous preset file")
    return (codecs.BOM_UTF8 if raw.startswith(codecs.BOM_UTF8) else b"") + result.encode("utf-8")


@router.post("/presets/delete")
def delete_preset(body: dict):
    global _scan_cache
    import hashlib
    import tempfile

    target = body.get("model_id")
    if not isinstance(target, str) or not target or target == "*" or body.get("confirm") is not True:
        return {"ok": False, "error": "Invalid preset confirmation"}
    lock = _claim()
    if lock is None:
        return {"ok": False, "error": "Another model operation is running"}
    try:
        path = _presets_path()
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != body.get("revision"):
            return {"ok": False, "error": "Presets changed. Refresh models and try again."}
        updated = _without_preset(raw, target)
        client, models = _client()
        if models is None and _state():
            return {"ok": False, "error": "Cannot verify llama.cpp status"}
        if any(s not in ("unloaded", "stopped", "failed", "error") for s in (models or {}).values()):
            return {"ok": False, "error": "Eject llama.cpp models before removing a preset"}
        with _scan_lock:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                pending = Path(tmp.name)
            try:
                pending.write_bytes(updated)
                shutil.copymode(path, pending)
                if path.read_bytes() != raw:
                    return {"ok": False, "error": "Presets changed. Refresh models and try again."}
                os.replace(pending, path)
            finally:
                pending.unlink(missing_ok=True)
            _scan_cache = (0.0, None)
        reload_pending = False
        if client is not None:
            try:
                client.reload_presets()
                reload_pending = target in client.models(timeout_s=5)
            except Exception:
                reload_pending = True
        return {"ok": True, "reload_pending": reload_pending}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}
    finally:
        lock.close()




@router.post("/discover")
def discover_route(body: dict | None = None) -> dict[str, Any]:
    """Force a rescan of presets.ini + the model folders (the Refresh button)."""
    return discover(force=bool((body or {}).get("force", True)))


@router.get("/state")
def state() -> dict[str, Any]:
    scan = discover()
    result = _router_state(scan)
    from urllib.parse import urlsplit
    try:
        result["strata_port"] = urlsplit(_strata_url()).port or 80
    except ValueError:
        result["strata_port"] = None
    live = _strata_live()
    catalog = {m["id"]: m for m in scan["strata"]}
    for mid in live:
        catalog.setdefault(mid, dict(id=mid, name=mid, exists=True, runtime="strata"))
        result["models"].pop(mid, None)
    result["resident"] = [m for m in result["resident"] if m not in live]
    result["strata"] = [dict(m, status=live.get(mid, "unloaded")) for mid, m in catalog.items()]
    job = operation()
    result["gc_modes"] = list(_GC_MODES)
    result["operation_api"] = 1
    result["operation"] = job if job["pending"] else None
    result["enabled"] = bool(result["enabled"] or catalog or job["pending"] or scan["entries"])
    result["progress"] = {m: _progress(m) for m, status in result["models"].items() if status == "loading"}
    return result


def _router_state(scan) -> dict[str, Any]:
    models = _models()
    enabled = _supervisor() is not None or _state() is not None
    summary = {
        "count": scan["count"],
        "dirs": scan["dirs"],
        "entries": scan["entries"],
        "missing": scan["missing"],
        "scanned_at": scan["scanned_at"],
        "unstaged": scan["unstaged"],
    }
    if models is None:
        return {
            "enabled": enabled,
            "server": False,
            "models": {},
            "resident": [],
            "scan": summary,
            "vram": _vram(),
        }
    resident = [model_id for model_id, status in models.items() if status in _RESIDENT]
    return {
        "enabled": True,
        "server": True,
        "models": models,
        "resident": resident,
        "scan": summary,
        "vram": _vram(),
    }


def _runtime_enabled() -> bool:
    """Whether `local_runtime.enabled` is on (config is the only authority)."""
    try:
        from hermes_cli.config import load_config

        section = (load_config() or {}).get("local_runtime") or {}
        return bool(section.get("enabled"))
    except Exception:
        return False


# Shared by all plugin hosts on the machine. The OS releases the lock even
# when a gateway exits in the middle of an operation.
def _job_dir():
    try:
        from hermes_constants import get_default_hermes_root
        root = get_default_hermes_root()
    except ImportError:
        root = (Path(os.environ["LOCALAPPDATA"]) / "hermes"
                if os.name == "nt" and os.getenv("LOCALAPPDATA") else Path.home() / ".hermes")
    return root / "local-eject"


def _claim():
    folder = _job_dir()
    folder.mkdir(parents=True, exist_ok=True)
    lock = (folder / "operations.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return lock
    except OSError:
        lock.close()
        return None


def _history():
    try:
        return json.loads((_job_dir() / "operations.json").read_text("utf-8"))
    except FileNotFoundError:
        return []


def _publish(job):
    # Only the lock holder writes. Retain recent results so a new request
    # cannot swallow the previous client's final acknowledgement.
    import tempfile
    folder = _job_dir()
    rows = [job] + [r for r in _history() if r["id"] != job["id"]][:7]
    with tempfile.NamedTemporaryFile("w", dir=folder, encoding="utf-8", delete=False) as out:
        json.dump(rows, out)
    try:
        for attempt in range(6):
            try:
                os.replace(out.name, folder / "operations.json")
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(.03)
    finally:
        Path(out.name).unlink(missing_ok=True)


def _progress(model):
    try:
        from hermes_cli.local_runtime.load_progress import get_loading_progress
        return get_loading_progress().get(model, {}).get("percent")
    except Exception:
        return None


@router.get("/operation")
def operation(job_id: str = ""):
    rows = _history()
    job = next((r for r in rows if r["id"] == job_id), None) if job_id else next(iter(rows), None)
    if not job:
        return {"pending": False, "ok": False, "error": "Operation not found"}
    if job["pending"]:
        lock = _claim()
        if lock is not None:
            try:
                job = next((r for r in _history() if r["id"] == job["id"]), job)
                if job["pending"]:
                    return dict(job, pending=False, ok=False, error="Operation interrupted")
            finally:
                lock.close()
        elif rows[0]["id"] != job["id"]:
            return dict(job, pending=False, ok=False, error="Operation interrupted")
        if job["kind"] == "loading" and job["runtime"] == "llamacpp":
            job["percent"] = _progress(job["model"])
    return job


def _run_action(kind, body, action):
    import contextvars
    import uuid
    job = dict(id=uuid.uuid4().hex, kind=kind, runtime=body.get("runtime") or "llamacpp",
               model=body.get("model_id"), pending=True, started=time.time())
    lock = _claim()
    if lock is None:
        return {"ok": False, "error": "Another local model operation is already running"}

    def worker():
        try:
            try:
                result = action()
            except Exception as exc:
                logger.warning("local-eject %s failed: %s", kind, exc)
                result = {"ok": False, "error": str(exc)[:400] or type(exc).__name__}
            final = {**job, **result, "pending": False}
            _publish(final)
            return final
        finally:
            lock.close()

    try:
        _publish(job)
        if body.get("background") is True:
            ctx = contextvars.copy_context()
            threading.Thread(target=ctx.run, args=(worker,), daemon=True,
                             name="local-eject-" + kind).start()
            return job
    except Exception:
        lock.close()
        raise
    return worker()


_UNAVAILABLE = (
    "Hermes cannot access the llama.cpp supervisor in this process. "
    "Manage the server from its owning Hermes host."
)


def _client():
    """Hermes owns both the endpoint and authentication for every operation."""
    sup = _supervisor()
    if sup is not None:
        try:
            return sup, dict(sup.models(timeout_s=5))
        except Exception:
            logger.debug("Managed runtime status unavailable")
    return None, None


_CONFIRM_SECONDS = 30


def _confirm(sup, model, loading):
    deadline = time.monotonic() + _CONFIRM_SECONDS
    while True:
        models = sup.models(timeout_s=5)
        status = models.get(model)
        if loading and status in _RESIDENT:
            return
        if not loading and status in ("unloaded", "stopped"):
            return
        if status in ("failed", "error") or time.monotonic() >= deadline:
            raise RuntimeError(f"{model}: expected {'loaded' if loading else 'unloaded'}, got {status}")
        time.sleep(.4)


def _prepare_llama(target):
    sup, models = _client()
    if models is None:
        if _state() is not None:
            raise RuntimeError(_UNAVAILABLE)
        if not _runtime_enabled():
            raise RuntimeError("engine_not_running")
        from hermes_cli.config import load_config
        from hermes_cli.local_runtime.bootstrap import ensure_local_runtime

        # Another host may own the runtime. Never fall back to raw HTTP.
        sup = ensure_local_runtime(load_config())
        if sup is None:
            sup, models = _client()
        else:
            models = sup.models(timeout_s=15)
        if models is None:
            raise RuntimeError(_UNAVAILABLE if _state() else "engine_not_running")
    if target not in models:
        raise RuntimeError(f"llama.cpp: {target} is not staged on the router")
    if any(s in ("loading", "unloading") for s in models.values()):
        raise RuntimeError("llama.cpp is already loading or unloading a model")
    preset = _presets().get(target)
    if preset and preset.get("path") and not Path(preset["path"]).is_file():
        raise RuntimeError(f"llama.cpp: missing file for {target}")
    return sup, models


def _mount_llama(target):
    sup, models = _prepare_llama(target)
    if models[target] in _RESIDENT:
        return {"ok": True, "already": True, "mounted": target}
    try:
        _hooks().run("before_load", target)
    except Exception:
        logger.warning("before_load hook failed", exc_info=True)
    sup.load_model(target, timeout_s=900)
    _confirm(sup, target, True)
    return {"ok": True, "already": False, "mounted": target}


@router.post("/mount")
def mount(body: dict | None = None) -> dict[str, Any]:
    body = body or {}
    wanted = body.get("model_id")
    if not isinstance(wanted, str) or not wanted.strip():
        return {"ok": False, "error": "Select a model"}
    if body.get("runtime") not in (None, "llamacpp", "strata"):
        return {"ok": False, "error": "Unknown runtime"}
    return _run_action("loading", body, lambda: (
        _strata_action(body) if body.get("runtime") == "strata" else _mount_llama(wanted)
    ))


def _unload(sup, model):
    sup.unload_model(model)
    _confirm(sup, model, False)


def _eject_llama(wanted):
    global _vram_cache
    sup, models = _client()
    if models is None:
        raise RuntimeError(_UNAVAILABLE if _state() else "engine_not_running")
    if wanted is not None and wanted not in models:
        raise RuntimeError(f"llama.cpp: unknown model {wanted}")
    if wanted and models[wanted] not in (*_RESIDENT, "unloaded", "stopped"):
        raise RuntimeError(f"{wanted}: {models[wanted]}")
    if any(s in ("loading", "unloading") for s in models.values()):
        raise RuntimeError("llama.cpp is already loading or unloading a model")
    targets = [m for m, s in models.items() if s in _RESIDENT and (wanted is None or wanted == m)]
    before = _vram()
    ejected, failed = [], {}
    for model in targets:
        try:
            _unload(sup, model)
            ejected.append(model)
        except Exception as exc:
            failed[model] = str(exc)[:240]
    with _vram_lock:
        _vram_cache = (0.0, None)
    after = _vram()
    return dict(ok=not failed, ejected=ejected, failed=failed,
                error=" · ".join(f"{m}: {e}" for m, e in failed.items()) or None,
                vram_before_mb=(before or {}).get("used_mb"),
                vram_after_mb=(after or {}).get("used_mb"))


def _switch_model(body):
    source = body["source"]
    previous, target = source["model_id"], body["model_id"]
    src, dest = source["runtime"], body["runtime"]
    # Validate the destination before touching the model in use. Never infer
    # the source from a later poll: another agent may have changed it.
    plan = None
    live = _strata_live()
    if dest == "llamacpp":
        _, models = _prepare_llama(target)
    else:
        _, models = _client()
        if target not in live:
            if live and src != "strata":
                raise RuntimeError("Another Strata server is occupying the endpoint")
            plan = _plan_strata(target)
    models = models or {}
    if any(s in ("loading", "unloading") for s in [*models.values(), *live.values()]):
        raise RuntimeError("A model is already loading or unloading")
    current = {("llamacpp", m) for m, status in models.items() if status in _RESIDENT}
    current.update(("strata", m) for m, status in live.items() if status == "loaded")
    if (dest, target) in current:
        return {"ok": True, "already": True, "mounted": target}
    if current != {(src, previous)}:
        raise RuntimeError("The active model changed. Refresh the model list and try again.")

    if src == "strata":
        result = _strata_action(source, eject=True, require_stop=dest == "strata")
    else:
        result = _eject_llama(previous)
    if not result.get("ok") or previous not in result.get("ejected", []):
        raise RuntimeError(result.get("error") or f"Could not confirm ejection of {previous}")
    try:
        if dest == "strata":
            result = _strata_action(body, plan=plan)
        else:
            result = _mount_llama(target)
    except Exception as exc:
        result = {"ok": False, "error": str(exc)[:400]}
    return {**result, "ejected": [previous]}


@router.post("/switch")
def switch_model(body: dict | None = None):
    body = body or {}
    for item in (body, body.get("source")):
        if (not isinstance(item, dict) or item.get("runtime") not in ("strata", "llamacpp")
                or not isinstance(item.get("model_id"), str) or not item["model_id"].strip()):
            return {"ok": False, "error": "Select a source and destination model"}
    return _run_action("loading", body, lambda: _switch_model(body))


@router.post("/eject")
def eject(body: dict | None = None) -> dict[str, Any]:
    body = body or {}
    if body.get("runtime") not in (None, "llamacpp", "strata"):
        return {"ok": False, "error": "Unknown runtime"}
    return _run_action("unloading", body, lambda: (
        _strata_action(body, eject=True) if body.get("runtime") == "strata"
        else _eject_llama(body.get("model_id"))
    ))



@router.post("/stop")
def stop() -> dict[str, Any]:
    return _run_action("unloading", {}, _stop)


def _stop() -> dict[str, Any]:
    """Stop the llama.cpp engine entirely (what 'kill the server' does by hand)."""
    supervisor = _supervisor()
    if supervisor is not None:
        try:
            from hermes_cli.local_runtime import bootstrap

            bootstrap.shutdown_local_runtime()
            return {"ok": True, "via": "supervisor"}
        except Exception as exc:
            logger.warning("local-eject: shutdown_local_runtime failed: %s", exc)
    return {"ok": False, "error": _UNAVAILABLE}


# ── lifecycle hooks ──────────────────────────────────────────
@router.get("/hooks")
def hooks_status() -> dict[str, Any]:
    """Configured hooks, the file they came from, what fired recently, and the native-selector leg."""
    try:
        payload = {"ok": True, **_hooks().status()}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    try:
        payload["native"] = _native().status()
    except Exception as exc:  # noqa: BLE001 - the chip must still render without this leg
        payload["native"] = {"enabled": False, "error": str(exc)}
    return payload


@router.get("/hooks/config")
def hooks_config() -> dict[str, Any]:
    """The editable tree the settings page renders (hooks exactly as stored)."""
    try:
        return {"ok": True, **_hooks().raw_config()}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


@router.post("/hooks/save")
def hooks_save(body: dict | None = None) -> dict[str, Any]:
    """Persist the hooks the settings page edited. Body: {events: {...}, poll_seconds?}"""
    payload = body or {}
    events = payload.get("events")
    if not isinstance(events, dict):
        return {"ok": False, "error": "events is required (object keyed by event name)"}
    try:
        saved = _hooks().save_config(events, payload.get("poll_seconds"))
        return {"ok": True, **saved}
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


@router.post("/hooks/run")
def hooks_run(body: dict | None = None) -> dict[str, Any]:
    """Fire one event now — the manual test for "does ComfyUI really free the VRAM?".

    Body: {"event": "before_load" | "after_load" | "after_unload", "model": "<optional id>"}
    """
    payload = body or {}
    event = str(payload.get("event") or "before_load")
    model = payload.get("model")
    try:
        module = _hooks()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"hooks module unavailable: {exc}"}
    if event not in module.EVENTS:
        return {"ok": False, "error": f"event must be one of {list(module.EVENTS)}"}
    results = module.run(event, model)
    return {"ok": True, "event": event, "results": results, "count": len(results)}
