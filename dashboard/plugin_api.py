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
import socket
import subprocess
import sys
import threading
import time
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
    """server.json written by whichever process owns the router."""
    try:
        from hermes_cli.local_runtime.supervisor import state_path

        path = state_path()
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _router_base() -> str:
    """The router root, without the OpenAI-compatible `/v1` suffix.

    `server.json` publishes `base_url` for chat clients (`http://host:port/v1`);
    the router's own management routes (`/models/load`, `/models/unload`) live at
    the root, so appending them to `base_url` as-is 404s.
    """
    base = _alive_base()
    if base:
        return base
    state = _state() or {}
    raw = str(state.get("base_url") or "").rstrip("/")
    if not raw:
        raise RuntimeError("local llama.cpp server is not running")
    return raw[: -len("/v1")] if raw.endswith("/v1") else raw


def _candidate_bases() -> list[str]:
    """Every root URL the router could be on, best guess first.

    `server.json` is written by whichever process owns the router, and a spawn that dies
    leaves an ephemeral port and `"port": null` behind — the file then points at nothing
    while a perfectly healthy router answers on `local_runtime.port`. The chip showed
    "Mount" over an already-loaded model because of exactly that, so probe the configured
    port too instead of trusting the file alone.
    """
    out: list[str] = []

    def add(value: object) -> None:
        text = str(value or "").strip().rstrip("/")
        if text.endswith("/v1"):
            text = text[: -len("/v1")]
        if text and text not in out:
            out.append(text)

    add((_state() or {}).get("base_url"))
    try:
        from hermes_cli.config import load_config

        section = (load_config() or {}).get("local_runtime") or {}
        port = section.get("port") or 0
        if isinstance(port, int) and port > 0:
            add(f"http://127.0.0.1:{port}")
        for extra in section.get("detect_ports") or []:
            add(f"http://127.0.0.1:{extra}")
    except Exception:
        logger.debug("local-eject: no local_runtime config", exc_info=True)
    add("http://127.0.0.1:8080")
    add("http://127.0.0.1:18434")
    return out


_ALIVE_TTL_S = 4.0
_alive_lock = threading.Lock()
_alive_cache: tuple[float, str | None] = (0.0, None)


def _alive_base() -> str | None:
    """First candidate whose `/health` answers, cached for a few seconds."""
    global _alive_cache

    with _alive_lock:
        stamp, value = _alive_cache
        if value and time.time() - stamp < _ALIVE_TTL_S:
            return value
        for base in _candidate_bases():
            try:
                with urllib.request.urlopen(base + "/health", timeout=3) as response:
                    if response.status == 200:
                        if base.rstrip("/") == _STRATA_URL and _strata_live():
                            continue
                        _alive_cache = (time.time(), base)
                        return base
            except Exception:
                continue
        _alive_cache = (time.time(), None)
        return None


def _router_call(path: str, payload: dict | None = None, timeout: float = 60, *, base=None) -> Any:
    state = _state() or {}
    url = (base or _router_base()) + path
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST" if body is not None else "GET")
    request.add_header("Authorization", f"Bearer {state.get('api_key', '')}")
    if body is not None:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8")
    return json.loads(raw) if raw.strip() else {}


def _router_models(base=None, timeout=15) -> dict[str, str]:
    raw = _router_call("/models", timeout=timeout, base=base)
    models: dict[str, str] = {}
    if not isinstance(raw.get("data"), list):
        raise RuntimeError("Invalid llama.cpp model list")
    for entry in raw["data"]:
        status = entry.get("status")
        value = status.get("value") if isinstance(status, dict) else status
        if entry.get("id"):
            models[str(entry["id"])] = str(value or "unknown")
    return models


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

    path = _presets_path()
    if not path.is_file():
        return {}
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding="utf-8")
    except Exception:
        logger.debug("local-eject: presets.ini unreadable", exc_info=True)
        return {}
    presets: dict[str, dict[str, str]] = {}
    for section in parser.sections():
        presets[section] = {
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
# router helpers above never see it. It does expose /v1/unload and /metrics, which is
# all a "free the card" action needs. Override the address with LOCAL_EJECT_STRATA_URL.

_STRATA_URL = (os.environ.get("LOCAL_EJECT_STRATA_URL") or "http://127.0.0.1:8080").rstrip("/")


def _strata_call(path: str, payload: dict | None = None, timeout: float = 8) -> Any:
    body = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(
        f"{_STRATA_URL}{path}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8", "replace")
    return json.loads(raw) if raw.strip() else {}


def strata_status() -> dict[str, Any]:
    """What Strata says about itself, or `reachable: False`. Never raises."""
    try:
        engine = (_strata_call("/metrics", timeout=4) or {}).get("engine") or {}
        models = _strata_call("/v1/models", timeout=4) or {}
        loaded = [
            str(item.get("id"))
            for item in models.get("data") or []
            if item.get("owned_by") == "strata" and str((item.get("status") or {}).get("value")) == "loaded"
        ]
        return {
            "reachable": True,
            "url": _STRATA_URL,
            "loaded": loaded,
            "vram_free_mb": engine.get("vram_free_mib"),
            "expert_cache_mb": engine.get("expert_cache_mib"),
        }
    except Exception as exc:  # noqa: BLE001 - a missing server is a normal state
        return {"reachable": False, "url": _STRATA_URL, "error": str(exc)[:160]}


def strata_unload(dry_run: bool = True) -> dict[str, Any]:
    """Ask Strata to drop its model so a render can have the card.

    `POST /v1/unload` waits for a running answer to finish (up to the timeout) and then
    frees the VRAM; the next request reloads the model lazily.
    """
    info = strata_status()
    info["dry_run"] = dry_run
    info["unloaded"] = False
    if not info["reachable"] or not info.get("loaded") or dry_run:
        return info
    try:
        _strata_call("/v1/unload", {}, timeout=180)
        info["unloaded_models"] = list(info.get("loaded") or [])
        info["unloaded"] = True
        info["loaded"] = []
        logger.info("local-eject: gc unloaded Strata (%s)", _STRATA_URL)
    except Exception as exc:  # noqa: BLE001
        info["error"] = str(exc)[:160]
        logger.warning("local-eject: gc could not unload Strata: %s", exc)
    return info


def _strata_cli(*args, timeout=20):
    root = Path(os.environ.get("LOCALAPPDATA", "")) / "Strata" / "terminal" / "current"
    exe = root / "python" / "python.exe"
    if os.name == "nt" and exe.is_file():
        command = [str(exe), "-E", "-s", "-X", "utf8", str(root / "strata.py")]
    elif os.name != "nt" and (tool := shutil.which("strata")):
        command = [tool]
    else:
        raise RuntimeError("Strata CLI unavailable")
    result = subprocess.run(
        [*command, *args, "--json"], capture_output=True, stdin=subprocess.DEVNULL,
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
    if (plan["source_config"] != config or opts["host"] not in ("localhost", "127.0.0.1")
            or _STRATA_URL != f"http://{opts['host']}:{opts['port']}"):
        raise ValueError("Strata · revisa el perfil y LOCAL_EJECT_STRATA_URL")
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



# ── zombie GC ────────────────────────────────────────────────
#
# Rules (deliberately conservative — this kills processes):
#   * the router named by server.json and its children are NEVER touched;
#   * a process younger than _GC_GRACE_S seconds is left alone: it may still be booting;
#   * an orphaned llama-server (dead parent) is killed only when it is
#     - a vision sidecar (`--mmproj`) from a previous gateway, or
#     - a stalled router with no LISTENING port.
# An orphan that still listens and is not a sidecar (e.g. the :8020 turn-taking
# server) is reported but left alive: nobody can prove you are not using it.

_GC_GRACE_S = float(os.environ.get("LOCAL_EJECT_GC_GRACE_S", "120"))


def _port_of(cmdline: str) -> int | None:
    """The `--port N` a llama-server was started with, if any."""
    tokens = cmdline.split()
    for index, token in enumerate(tokens):
        if token == "--port" and index + 1 < len(tokens) and tokens[index + 1].isdigit():
            return int(tokens[index + 1])
        if token.startswith("--port=") and token.split("=", 1)[1].isdigit():
            return int(token.split("=", 1)[1])
    return None


def _bound(port: int | None) -> bool:
    """True when something is LISTENING on that port.

    Neither `netstat -ano` (reports pid 0 without elevation) nor
    `psutil.net_connections()` (empty for other processes on Windows) can map a
    port to a pid here, so probe the port the process itself declares.
    """
    if not port:
        return False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.0):
            return True
    except OSError:
        return False


def _proc_rows() -> list[dict[str, Any]]:
    import psutil

    rows: list[dict[str, Any]] = []
    for proc in psutil.process_iter(["pid", "name", "ppid", "create_time", "cmdline"]):
        info = proc.info or {}
        if str(info.get("name") or "").lower() != "llama-server.exe":
            continue
        cmdline = " ".join(info.get("cmdline") or [])
        port = _port_of(cmdline)
        rows.append(
            {
                "pid": int(info["pid"]),
                "ppid": int(info.get("ppid") or 0),
                "age_s": round(time.time() - float(info.get("create_time") or time.time()), 1),
                "cmdline": cmdline,
                "port": port,
                "listening": _bound(port),
            }
        )
    return rows


def _gc_plan() -> dict[str, Any]:
    """Classify every llama-server as keep-or-zombie without touching anything."""
    import psutil

    state = _state() or {}
    router_pid = int(state.get("pid") or 0)
    protected: set[int] = set()
    if router_pid:
        protected.add(router_pid)
        try:
            protected.update(child.pid for child in psutil.Process(router_pid).children(recursive=True))
        except Exception:
            pass

    keep: list[dict[str, Any]] = []
    zombies: list[dict[str, Any]] = []
    for row in _proc_rows():
        pid = row["pid"]
        if pid in protected:
            keep.append({**row, "reason": "router" if pid == router_pid else "model"})
            continue
        if row["age_s"] < _GC_GRACE_S:
            keep.append({**row, "reason": "starting"})
            continue
        parent_alive = True
        try:
            psutil.Process(row["ppid"]) if row["ppid"] else None
        except Exception:
            parent_alive = False
        if parent_alive:
            keep.append({**row, "reason": "owned"})
            continue
        is_sidecar = "--mmproj" in row["cmdline"]
        if is_sidecar:
            zombies.append({**row, "reason": "orphan-sidecar"})
        elif not row["listening"]:
            zombies.append({**row, "reason": "orphan-no-endpoint"})
        else:
            keep.append({**row, "reason": "orphan-listening"})

    stale_router = bool(router_pid) and all(k["pid"] != router_pid for k in keep)
    return {
        "keep": keep,
        "zombies": zombies,
        "stale_router": stale_router,
        "router_pid": router_pid,
    }


def gc(dry_run: bool = True, include_sidecar: bool = True) -> dict[str, Any]:
    """Free VRAM: unload every resident model, stop the vision sidecar, kill zombie processes.

    The order matters: the sidecar and the models hold the VRAM, the orphans only hold it when
    nothing else does, and the reported delta is measured after all of it.
    """
    import psutil

    global _vram_cache

    before = _vram()
    plan = _gc_plan()
    supervisor, models = _client()
    models = models or {}
    resident = [mid for mid, status in models.items() if status in _RESIDENT]
    sidecar_pids = [
        row["pid"] for row in _proc_rows()
        if include_sidecar and "--mmproj" in row["cmdline"]
        # A router child carries --mmproj too when the preset declares a projector (a local VLM
        # served by the managed runtime). It is a model, not the 4B sidecar: ejecting it belongs
        # to the graceful unload path below, never to a hard kill.
        and row["ppid"] != plan["router_pid"]
    ]

    result: dict[str, Any] = {
        "ok": True,
        "dry_run": dry_run,
        "router_pid": plan["router_pid"],
        "would_eject": resident,
        "would_stop": sidecar_pids,
        "candidates": plan["zombies"],
        "kept": plan["keep"],
        "stale_router": plan["stale_router"],
        "ejected": [],
        "stopped": [],
        "killed": [],
        "strata": None,
        "vram_before_mb": (before or {}).get("used_mb"),
        "vram_after_mb": (before or {}).get("used_mb"),
    }
    if dry_run:
        result["strata"] = strata_status()
        return result

    # 0. Strata, when it is the one holding the card (it is not a router child)
    result["strata"] = strata_unload(dry_run=False)
    if result["strata"].get("reachable") and result["strata"].get("error"):
        result.update(ok=False, error=result["strata"]["error"])

    # 1. the vision sidecar (a 4B + mmproj child of the gateway: ~3 GB that a render needs)
    for pid in sidecar_pids:
        try:
            proc = psutil.Process(pid)
            for child in proc.children(recursive=True):
                child.kill()
            proc.kill()
            proc.wait(timeout=8)
            result["stopped"].append(pid)
            logger.info("local-eject: gc stopped the vision sidecar (pid %s)", pid)
        except Exception as exc:
            logger.warning("local-eject: gc could not stop the sidecar %s: %s", pid, exc)

    # 2. every resident model
    for model_id in resident:
        try:
            _unload(supervisor, model_id)
            result["ejected"].append(model_id)
            logger.info("local-eject: gc unloaded %s", model_id)
        except Exception as exc:
            result["ok"] = False
            result.setdefault("failed", {})[model_id] = str(exc)[:240]
            result["error"] = str(result["failed"])
            logger.warning("local-eject: gc could not unload %s: %s", model_id, exc)

    # 3. orphans left by a previous gateway
    for zombie in plan["zombies"]:
        try:
            proc = psutil.Process(zombie["pid"])
            for child in proc.children(recursive=True):
                child.kill()
            proc.kill()
            proc.wait(timeout=5)
            result["killed"].append({"pid": zombie["pid"], "reason": zombie["reason"]})
            logger.info("local-eject: gc killed pid %s (%s)", zombie["pid"], zombie["reason"])
        except Exception as exc:
            logger.warning("local-eject: gc could not kill %s: %s", zombie["pid"], exc)

    if result["stopped"] or result["ejected"] or result["killed"] or (result["strata"] or {}).get("unloaded"):
        time.sleep(2)
        with _vram_lock:
            _vram_cache = (0.0, None)
        after = _vram()
        result["vram_after_mb"] = (after or {}).get("used_mb")
    return result


# ── routes ───────────────────────────────────────────────────


@router.post("/gc")
def gc_route(body: dict | None = None) -> dict[str, Any]:
    payload = body or {}
    if payload.get("dry_run"):
        return gc(True, bool(payload.get("include_sidecar", True)))
    return _run_action("cleaning", payload, lambda: gc(False, bool(payload.get("include_sidecar", True))))


@router.post("/discover")
def discover_route(body: dict | None = None) -> dict[str, Any]:
    """Force a rescan of presets.ini + the model folders (the Refresh button)."""
    return discover(force=bool((body or {}).get("force", True)))


@router.get("/state")
def state() -> dict[str, Any]:
    scan = discover()
    result = _router_state(scan)
    live = _strata_live()
    catalog = {m["id"]: m for m in scan["strata"]}
    for mid in live:
        catalog.setdefault(mid, dict(id=mid, name=mid, exists=True, runtime="strata"))
        result["models"].pop(mid, None)
    result["resident"] = [m for m in result["resident"] if m not in live]
    result["strata"] = [dict(m, status=live.get(mid, "unloaded")) for mid, m in catalog.items()]
    job = operation()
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
        return bool(section.get("enabled", True))
    except Exception:
        return True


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


class _HttpRouter:
    """Keep one endpoint for the command and all postcondition checks."""

    def __init__(self):
        self.base = _router_base()

    def models(self, timeout_s=15):
        return _router_models(self.base, timeout_s)

    def load_model(self, model, timeout_s=900):
        _router_call("/models/load", {"model": model}, timeout_s, base=self.base)

    def unload_model(self, model):
        _router_call("/models/unload", {"model": model}, 120, base=self.base)


def _client():
    """Choose one responding router for both the command and its confirmation."""
    sup = _supervisor()
    if sup is not None:
        try:
            models = dict(sup.models(timeout_s=5))
            if models:
                return sup, models
        except Exception:
            pass
    try:
        http = _HttpRouter()
        return http, http.models()
    except Exception:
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
        if not _runtime_enabled():
            raise RuntimeError("engine_not_running")
        from hermes_cli.config import load_config
        from hermes_cli.local_runtime.bootstrap import ensure_local_runtime

        # ensure_local_runtime starts the server itself. None can also mean
        # another process won the boot lock, so try the HTTP endpoint again.
        sup = ensure_local_runtime(load_config(), force=True)
        global _alive_cache
        with _alive_lock:
            _alive_cache = (0.0, None)
        if sup is None:
            sup, models = _client()
        else:
            models = sup.models(timeout_s=15)
        if models is None:
            raise RuntimeError("engine_not_running")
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
        raise RuntimeError("engine_not_running")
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
    state = _state() or {}
    pid = state.get("pid")
    if not pid:
        return {"ok": False, "error": "no local server pid found"}
    try:
        import psutil

        proc = psutil.Process(int(pid))
        for child in proc.children(recursive=True):
            child.terminate()
        proc.terminate()
        return {"ok": True, "via": "pid", "pid": int(pid)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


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
