# Local Eject for Hermes Desktop

With one model loaded, click **Eject** to release it immediately or **Switch** to open the picker.
Under **Settings → Plugins → Local Eject → Eject button position**, choose **Left** (default)
or **Right**. The other button moves automatically.

Search by model name, runtime or quantization. Use ↑ and ↓ to highlight an available
model, Enter to select it, and Escape to close the menu. The refresh button scans the catalog
again. Strata entries with missing files stay visible and disabled. Selecting another model
releases the current one before loading your choice. If several models are loaded, use the
menu to choose which to eject first.

![Open Switch, search for Gemma, switch from Strata to llama.cpp and eject the loaded model](docs/local-eject-picker.gif)

*The demo uses the plugin's picker with a sample catalog and simulated model operations.*

## Install and share across chats

Install the package from **Capabilities → Plugins** in the default profile. For a GitHub install
use `johiny/hermes-local-eject` and select a revision containing `desktop/plugin.js`.
Enable the package in Hermes and accept the prompts for the profiles where you want it active.
Hermes Desktop installs the interface automatically. Restart Desktop and the gateway if upgrading
from a previous build.

The default profile provides the dashboard backend for local profiles that inherit it. Each
profile can override this with its own installation. If Hermes offers **Install here**, use it
to add the agent component in that profile. Enable agent hooks separately where required.
The plugin leaves other profiles and their permission settings untouched.

**Upgrading from the standalone UI**  Back up your previous installation first. If Desktop
reports a conflict, remove the old standalone Local Eject entry through the plugin manager
before installing the combined package. Update any profile with an older private copy too.

## Strata

Install Strata separately. Check `strata models list --json` for registered models.
Mount starts a local runtime on the configured loopback endpoint (default `127.0.0.1:8080`).
The first start can create a persistent `hermes-*` Strata profile. A new chat on the same
machine reads live status from Strata. Eject stops a matching plugin-owned instance after
checking its identifiers. For a separately started server it requests model unloading only.
The Strata action leaves the chat provider unchanged. Lifecycle hooks below apply to llama.cpp.

## What runs on your computer

The plugin reads local model paths, queries GPU memory, polls local endpoints and can start
or stop model servers. Clean VRAM unloads local models. Advanced modes can also stop
registered helpers after confirmation. The optional ComfyUI example starts disabled on new installs.
When enabled, HTTP hooks send configured requests to URLs of your choice. Each profile
keeps its own hook settings. The Strata runtime receipt lives under the default Hermes
root at `local-eject/strata-owner.json`. It survives updates and contains runtime IDs.

## llama.cpp runtime

The runtime's native boot lives in `web_server_app.app_lifespan`, and the gateway mounts that
dashboard "on first use". It works — with one hole: the router is a **child of whichever process
spawned it**. When that process is short-lived (a desktop backend that restarts), the router dies
with it while `server.json` keeps pointing at a dead PID. The gateway, which had only *adopted* the
server, never revives it. The chip then reads "Mount" over a port nobody serves.

This plugin closes that hole without patching the Hermes checkout:

| rule | why |
|---|---|
| Boot is idempotent and adopting (`ensure_local_runtime`) | a second host must not spawn a duplicate router |
| Only long-lived hosts may spawn (`gateway run`, `dashboard`, `serve`, `web` in argv) | a one-shot CLI parent takes its child router down on exit — the "dead pid in `server.json`" trap |
| A heal loop polls `/health` every 30 s and spawns on 2 consecutive misses | the router that was adopted can die with its owner; the host that lives rebuilds it and becomes the owner |
| Config reading falls back `load_config()` → plain YAML → regex | `load_config` can raise `No module named 'ruamel'` on a bare interpreter and a single boolean must still be readable |

Measured on a 24 GB RTX 3090: killing the owning host (`taskkill /T /F`) while another long-lived
host was up → `router is not answering; spawning it from this host` at +41 s, `router spawned` and
`recovered` at +43 s, and `server.json.owner_pid` moved to the surviving host.

## Lifecycle hooks — hand the GPU over

24 GB cannot hold an image model and a video model at once, so the side that wants the card has to
tell the other side to let go. Hooks are the switchboard: **user-defined HTTP calls** fired around a
model load. Nothing is hard-coded to ComfyUI — every call comes from a file you edit.

For the default profile, config lives at `%LOCALAPPDATA%\hermes\local-eject\hooks.json` (Linux/macOS:
`~/.hermes/local-eject/hooks.json`). It is created with the default example the first time the plugin
runs. Override the path with `HERMES_LOCAL_EJECT_HOOKS=/abs/path/hooks.json`.

```json
{
  "version": 1,
  "poll_seconds": 5,
  "events": {
    "before_load": [
      {
        "name": "free-comfyui-vram",
        "enabled": false,
        "method": "POST",
        "url": "http://127.0.0.1:8188/free",
        "json": {"unload_models": true, "free_memory": true},
        "timeout": 10,
        "expect": [200, 204]
      }
    ],
    "after_load": [],
    "after_unload": []
  }
}
```

| event | when it fires |
|---|---|
| `before_load` | right before a local model starts loading: the plugin's own `POST /mount`, **and** any other trigger — the desktop model picker, `/model`, the CLI, cron, subagents — via the `pre_api_request` plugin hook, when the model is not resident yet. This is the one that matters when ComfyUI is sitting on the VRAM llama.cpp is about to need |
| `after_load` | when a model becomes resident — including loads this plugin did not start (a message hit `--models-autoload`) |
| `after_unload` | when a model stops being resident |

Per hook: `name`, `enabled` (default true), `method` (default POST), `url`, `json` (body),
`headers`, `timeout` (default 10 s), `expect` (status codes; default any 2xx). A `{model}` placeholder
inside any string value of `json` is replaced with the model id.

Design rules, on purpose:

- A failing hook is **logged, never raised**: a closed ComfyUI must not break a load. Measured: a dead
  endpoint returns `ok:false` / `URLError: timed out` in its own timeout while the load proceeds.
- Status is polled for `after_*` events instead of hooking the router, so autoload is covered too.
- The config is re-read when its mtime changes — edit, save, no restart.

### `before_load` from the native selector

The chip's `/mount` fires the hooks itself. Everything else — the desktop model picker, `/model`, the
CLI, cron, subagents — never touches this plugin's routes: the router boots with `--models-autoload`,
so a model reaches the GPU as a side effect of the first `/v1/chat/completions` that names it, and
Hermes has no call site that "loads" it.

So the plugin hangs off the one place every turn passes through before its request goes out:
the `pre_api_request` plugin hook (`native_load.py`). When that request targets the managed router
and the model is not resident yet, `before_load` fires **synchronously**, before llama-server starts
allocating.

| property | value |
|---|---|
| gate | `provider` ∈ {`llamacpp`, `llama.cpp`, `llama-cpp`, `local`}, or a loopback `base_url` on the managed router's port (`server.json`, else `local_runtime.port`). LM Studio and other local engines are out of scope |
| budget | 25 s inside the callback (the host abandons hook callbacks after 30 s) |
| one shot | remembered per model for 120 s, re-armed as soon as the router reports it resident — retries, tool-loop iterations and post-compression re-sends do not re-free |
| skipped when | the router already reports `loading` (freeing VRAM mid-allocation cannot help), the catalog is unreadable, or the request is remote |
| cost | only the first message of a cold model waits for the hooks |

`after_load` / `after_unload` need nothing extra: the residency watcher polls `/models`, so it sees
native loads exactly like the chip's.

Test it without touching a real workflow:

```bash
curl -s http://127.0.0.1:8642/api/plugins/local-eject/hooks | jq        # what is configured + recent results
curl -s -X POST http://127.0.0.1:8642/api/plugins/local-eject/hooks/run \
     -H 'Content-Type: application/json' -d '{"event":"before_load"}' | jq
```

### Editing the hooks in the app

**Settings ▸ Plugins ▸ Local Eject → Lifecycle hooks** (the desktop half, `desktop/plugin.js`): one
group per event, each hook with name, on/off, method (POST/GET), URL, timeout and JSON body. `+ Add
hook` appends, `✕` removes, `Test` fires that event immediately and prints each hook's status (or its
error) in the note line, and `Save hooks` writes the file through
`POST /hooks/save` (validated: URL must be http(s), method from a fixed list, timeout 0.5–300 s,
body must parse as JSON — the error names the offending hook).

Two honest details:

- Edits live in a **draft** inside the settings page; nothing is written until Save, so a half-typed
  URL cannot break a load.
- The section is served by a **new backend route**: until the gateway is restarted once after
  installing this version, it renders "the hooks backend is not loaded yet" instead of an empty
  list — an empty list would read as "my hooks are gone".

> Heads-up: `POST /free` with `unload_models` frees ComfyUI's models. If you render **while** chatting
> with a local model, that is exactly the hand-off you want; if ComfyUI is mid-job, it is not. Disable
> the hook (`"enabled": false`) or move it to `after_load` if you would rather the chat model wait.

YAML is accepted too (same schema, `events:` at the top) **only when the host interpreter has PyYAML** —
the desktop ships one that does not, which is why JSON is the primary format.

## Environment switches

| variable | effect |
|---|---|
| `HERMES_NO_LOCAL_RUNTIME_BOOT=1` | disables both boot and healing for this process |
| `HERMES_NO_LOCAL_RUNTIME_PRELOAD=1` | reserved (no preload code ships today) |
| `HERMES_LOCAL_EJECT_NATIVE=0` | disables the `pre_api_request` leg only: hooks fire from the chip's Mount, never from a native/CLI/cron load |
| `LOCAL_EJECT_STRATA_URL` | address of a Strata server to free in the same pass (default `http://127.0.0.1:8080`) |

## Routes

The dashboard half is mounted by the host at `/api/plugins/local-eject/`:

| route | purpose |
|---|---|
| `GET  /state` | is a model resident, which one, engine health |
| `POST /mount` | load the selected model |
| `POST /eject` | unload it and free the VRAM |
| `POST /gc` | Preview or run cleanup using `clean`, `deep` or `zombies` |
| `POST /presets/delete` | Remove one llama.cpp preset using its exact `model_id`, current scan `revision` and `confirm: true` |

### Tracking operations

Use POST `/switch` with `runtime`, `model_id`, and a `source` containing its own runtime and model ID. The operation validates the destination, checks that the selected source is still the only loaded model, then confirms ejection before loading. A failed load can leave the previous model unloaded. Send an explicit model ID with Mount. A model missing from the router will fail without
loading a substitute. With `"background": true`, Mount, Eject and Clean VRAM return
a pending ID. Poll `GET /operation?job_id=<id>` until `pending` is false. Check `ok`,
`error` and, for partial ejections, `ejected` and `failed`. With no background flag,
the response waits for completion. Desktop uses background requests.

The default Hermes root holds a lock file and the last eight operation results in
`local-eject/operations.json`. The lock coordinates Local Eject actions across profile
processes. Other clients can still use the servers independently. Loading percentages
are shown when llama.cpp supplies telemetry. Session selection follows a confirmed
llama.cpp load only if the original chat is still focused.

### Removing a preset

Under Settings → Local models, use the trash button next to a llama.cpp
preset and confirm its name. Eject loaded llama.cpp models first. This
removes the shared INI entry even if the file is missing. GGUF files stay
on disk and Hermes may regenerate presets when it rebuilds its catalog.
Strata models are unaffected.

### VRAM cleanup

* **Clean VRAM** unloads resident llama.cpp and Strata models. This affects
  shared models across chats, including models on the configured Strata server.
* **Deep Clean** also stops registered helpers whose launcher is still alive.
* **Clean Zombies** only stops registered helpers whose launcher is confirmed
  dead. It leaves model servers alone.

The two advanced actions show names and PIDs before confirmation. For HTTP,
send `{"mode":"deep","dry_run":true}` to `POST /gc`, review the response,
then send the same mode with `dry_run` false and the returned `plan` string.
A changed selection requires another preview. The settings panel lists results,
errors and the observed GPU 0 usage change when available. Other GPU workloads
can affect that reading.

Run `python vram_gc.py --mode deep` in the Hermes environment for a preview.
Use `--json` for details. Adding `--apply` executes immediately on current targets.

#### Registering a helper

In the launcher, immediately after starting a dedicated, restartable child
process, register its role with Hermes. For example, an embeddings plugin can use

```python
from hermes_cli.process_identity import register_child

registered = register_child(proc.pid, "local-eject:aux:embeddings")
```

Use a descriptive role such as `audio`, `vision` or `embeddings`. Keep secrets
out of command-line arguments because Hermes records launch metadata.
Registration is opt-in for each launch. A failed registration leaves the
helper unmanaged. Existing unregistered processes remain untouched.
Helpers younger than 120 seconds are skipped by default
(`LOCAL_EJECT_GC_GRACE_S`). The plugin rechecks process identity before
stopping a helper and never recursively terminates its children.

### Strata cleanup

Local Eject checks `GET /v1/models` before and after `POST /v1/unload`
on `LOCAL_EJECT_STRATA_URL`. The unload endpoint can also serve as a
`before_load` hook when both runtimes share one card:

```json
{"name": "eject-strata", "method": "POST",
 "url": "http://127.0.0.1:8080/v1/unload", "json": {}, "timeout": 180}
```

Management routes of the router itself live at the **root** of its base URL, not under `/v1` —
a detail that cost a 404 loop while writing this.

## llama.cpp Mount also selects the model

Picking a model in the chip is picking it for the chat, so the UI half re-points the native picker
instead of making the user choose the same model twice. It sends the composer picker's own RPC —
`config.set { key: 'model', value: '<model> --provider llamacpp' }` with the focused session id —
which is session-scoped policy: the live chat hot-swaps (or queues the pick if it is mid-turn) and
every surface repaints. It does **not** write `config.yaml`; upstream, a plain pick stopped
rewriting the profile default (#90235), and Settings → Model stays the explicit "set as default"
door. No live chat yet means nothing to re-point: the app snapshots the persisted pick at
`session.create`.

Silent on success (the chip and the picker both show the result), one toast if the mount landed but
the pick did not.

## Caveats

- It imports Hermes internals (`hermes_cli.local_runtime.bootstrap`, `hermes_cli.config.load_config`),
  so a Hermes upgrade can break it. Everything is wrapped so a failure degrades to "no plugin
  behaviour" rather than a host that will not start.
- `--models-autoload` (upstream, not set here) is what makes a message load a staged model; with
  `models_max: 1` there is exactly one warm model at a time.

## License

MIT — see [LICENSE](LICENSE).
