# Local Eject for Hermes Desktop

Ever had your local LLM write the perfect prompt for ComfyUI, only to hit **Queue** and get `CUDA out of memory`? Or worse, watch your whole PC freeze and spend the next 30 seconds wondering, "Did I just kill it?"

“Just buy a second GPU.” Yeah, I checked my bank account and made a button instead.

**Local Eject** lets you load, switch and unload **llama.cpp** and **Strata** models from the Hermes status bar. When you're done writing that prompt, click **Eject**. ComfyUI gets the VRAM back, your model stays on disk, and you can keep Hermes open.

![Open Switch, search for Gemma, switch from Strata to llama.cpp and eject the loaded model](docs/local-eject-picker.gif)

*The demo uses the plugin's picker with a sample catalog and simulated model operations.*

## Give it a spin

1. Open **Capabilities → Plugins** in your default Hermes profile. Install from GitHub using `johiny/hermes-local-eject` and choose `main`.
2. Enable Local Eject for the profiles you use. Hermes Desktop installs the status bar controls automatically. If you're upgrading, restart Desktop and the gateway.
3. Click **Mount** in the status bar and pick a local model. Already have one loaded? You'll see **Eject** and **Switch** instead.

You'll need a local model and a runtime. Use the llama.cpp runtime built into Hermes or install Strata separately.

## One GPU, several hobbies

**Going from chat to image generation?** Click **Eject** to unload the current model. If you keep hitting it by accident, move it to the other side under **Settings → Plugins → Local Eject → Eject button position**.

**Want to try another model?** Click **Switch** and search by name, runtime or quantization. Try `Q4`. Use ↑ and ↓ to browse, **Enter** to choose or **Esc** to back out. You can browse as long as you like. Your current model stays loaded until you pick another one.

**Where did my model go?** Hit the refresh icon to rescan. A GGUF marked **no preset** is on disk but still needs a llama.cpp preset. A Strata entry marked **Missing files** needs its missing components back. Run `strata models list --json` to see what Strata knows about it.

### Changing the Strata port

Eject the model and stop any externally started Strata server first. Open Settings → Plugins → Local Eject, enter a port from 1 to 65535 and click **Save port**. Local Eject immediately uses `127.0.0.1` on that port across Hermes profiles. On the next launch it updates the selected `hermes-*` Strata profile and verifies the launch plan. Set the same port in your chat provider if needed. The plugin leaves provider settings unchanged.

### What happens when you switch?

Local Eject checks the destination, unloads the current model, then loads your pick. If the new model fails to load, you'll need to mount the old one again. If several models are already loaded, the menu lets you choose which ones to eject first.

- **llama.cpp** also selects the model in the chat you started from, as long as you're still there when it finishes loading. If you hop to another chat, Local Eject leaves that chat alone. Your profile default stays the same.
- **Strata** starts the server if needed and leaves your chat provider alone. Eject stops a server that Local Eject started and can still identify. If you started the server yourself, Eject asks it to unload the model and leaves the server running.

**When another process owns llama.cpp:** Local Eject uses the supervisor provided by Hermes in the current process. If that handle is missing, the picker may still show presets, but it cannot confirm loaded models, run residency hooks or control the other host's router. Use the owning host's Local Models controls. Strata works independently. We're tracking [cross-process support](https://github.com/NousResearch/hermes-agent/issues/173427).

### Does this work across agents?

Yes. Chats using the same runtime share the models in VRAM. **Ejecting a model can affect another chat using it.** Each profile keeps its own hook settings.

Profiles that inherit the default dashboard backend can use it directly. If Hermes offers **Install here**, use it to add the agent component to that profile. Enable agent hooks there if needed. If you've installed a separate copy in a profile, update that copy too.

Upgrading from the old standalone UI? Back up your installation first. If Desktop reports a conflict, remove the standalone Local Eject entry in the plugin manager and install the combined package.

## Still short on VRAM?

**Clean VRAM** runs the selections saved in **Settings → Plugins → Local Eject → Clean VRAM**. By default it unloads llama.cpp and Strata models. Choose either runtime, registered active helpers, verified orphans, ComfyUI or additional local POST requests independently. The menu and command palette use the same settings. A confirmation lists the targets when helpers or custom requests are involved. Changed targets invalidate the preview.

ComfyUI checks `GET /prompt` and skips busy queues. It posts `{"unload_models":true,"free_memory":true}` to `http://127.0.0.1:8188/free` by default when enabled. Turn off cache clearing for model unloading alone. A successful POST means the server accepted the request. GPU 0 measurements include other applications and may precede asynchronous cleanup.

Add up to ten local HTTP POST URLs with a port, path and JSON object. Only localhost and 127.0.0.1 are supported. Requests go directly to loopback without redirects. Use trusted cleanup endpoints only. Do not enter secrets. The settings are stored in plain text in `local-eject/cleanup.json` under the shared Hermes root. Failures are reported per target.

### Just want to tidy up the list?

Go to **Settings → Plugins → Local Eject → Local models**. Eject any loaded llama.cpp models, then click the trash icon next to the preset and confirm its name. This removes the shared preset even if its file is missing. It keeps the GGUF on disk, so Hermes may recreate the preset the next time it rebuilds the catalog.

## Let ComfyUI give the VRAM back

Now for the other half of the problem. You've finished rendering, you want to chat again, and ComfyUI is still holding onto the GPU.

Open **Settings → Plugins → Local Eject → Lifecycle hooks**. Under **Before a model loads**, turn on `free-comfyui-vram`, check the address and click **Save hooks**. The next time llama.cpp needs to load a model, Local Eject will ask ComfyUI to free its models first.

> The example starts disabled. Wait for your render to finish before trying it. **Test** sends real requests to the enabled hooks for that event.

You can use any app with an HTTP endpoint. Click **+ Add hook** to set the URL, method, timeout and JSON body. Changes stay in the editor until you save. If an app is offline, Local Eject logs the error and lets the model load proceed.

| Event | When it runs |
| --- | --- |
| `before_load` | Before llama.cpp starts loading a model that isn't already in memory. |
| `after_load` | Once the model is in memory, including automatic loads. |
| `after_unload` | Once the model leaves memory. |

## What runs on your machine?

Local Eject reads model paths, checks GPU memory, polls local servers and can start or stop runtimes. Hooks send HTTP requests to the addresses you configure. The first Strata launch can create a persistent `hermes-*` profile. Local Eject saves the IDs it needs to recognize that server in `local-eject/strata-owner.json` under the default Hermes root.

**Automatic recovery is off by default.** Local Eject can still start an enabled llama.cpp runtime when Hermes starts or when you click **Mount**. If you stop the server, the plugin won't periodically try to bring it back.

Want it to come back after a crash? Set `LOCAL_EJECT_AUTO_RECOVERY=1` before starting the Hermes host. Local Eject will check the router every 30 seconds and request recovery after two consecutive failures. This can also undo a manual stop. To turn recovery off again, remove the variable or set it to `0`, then restart the host.

Upgrading from a version with recovery enabled? Fully restart Hermes Desktop and the gateway once. Reloading the plugin alone can leave the previous recovery thread running.

**CLI environment.** Local Eject gives each command a fresh environment. `nvidia-smi` gets temporary directory paths and, on Windows, system paths. Strata also gets selected paths for executables, user files and configuration, locale settings, GPU selection and component policy. The exact list lives in `_cli_env` in [the dashboard backend](dashboard/plugin_api.py).

API keys, tokens, proxy credentials and Python import overrides are excluded. If your Strata setup depends on a custom environment variable, check that list before launching. Both tools still run as your user and can read files accessible to that account. Use trusted executables and configuration files.

## For folks who like to tinker

<details>
<summary>Hook configuration, ComfyUI and Strata examples</summary>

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

Each hook accepts `name`, `enabled` (defaults to true), `method` (defaults to POST), `url`, `json`, `headers`, `timeout` (0.5–300 seconds, default 10) and `expect` (defaults to any 2xx response). Put `{model}` in a JSON string to insert the model ID. Local Eject picks up saved changes without a restart. YAML also works if the host has PyYAML.

If Strata and llama.cpp share a card, you can add this to `before_load` to unload Strata before llama.cpp starts loading.

```json
{"name": "eject-strata", "method": "POST",
 "url": "http://127.0.0.1:8080/v1/unload", "json": {}, "timeout": 180}
```

To inspect the current configuration and recent results, run the first command below. The second **runs** the enabled `before_load` hooks.

```bash
curl -s http://127.0.0.1:8642/api/plugins/local-eject/hooks | jq        # what is configured + recent results
curl -s -X POST http://127.0.0.1:8642/api/plugins/local-eject/hooks/run \
     -H 'Content-Type: application/json' -d '{"event":"before_load"}' | jq
```

</details>

<details>
<summary>How llama.cpp starts, recovers and handles automatic loads</summary>

Hermes can start the llama.cpp router from a short-lived Desktop process. When that process exits, the router can go with it, leaving a stale PID in `server.json`. That's how you end up staring at **Mount** with nothing listening on the other end.

Hermes handles router reuse. Only a long-lived Hermes host (`gateway run`, `dashboard`, `serve` or `web`) with recovery enabled runs the periodic `/health` check. This relies on Hermes internals, so changes to Hermes can affect recovery.

With `--models-autoload`, sending a message can bring an ejected model right back. With `models_max: 1`, the router keeps one model warm at a time.

**Mount** calls `before_load` directly. For the native picker, CLI, cron and subagents, `native_load.py` uses the Hermes `pre_api_request` hook so the first request can wait for VRAM. The watcher polls the supervisor for both `after_*` events.

| property | value |
|---|---|
| gate | `provider` ∈ {`llamacpp`, `llama.cpp`, `llama-cpp`, `local`}, or a loopback `base_url` on the managed router's port (supervisor, else `local_runtime.port`). LM Studio and other local engines are out of scope |
| budget | 25 s inside the callback (the host abandons hook callbacks after 30 s) |
| one shot | remembered per model for 120 s, re-armed as soon as the router reports it resident — retries, tool-loop iterations and post-compression re-sends do not re-free |
| skipped when | the router already reports `loading` (freeing VRAM mid-allocation cannot help), the catalog is unreadable, or the request is remote |
| cost | only the first message of a cold model waits for the hooks |

After a successful llama.cpp mount, the picker uses the focused session's `config.set` with `<model> --provider llamacpp`. Hermes can queue the change during a turn. To change the default for future chats, use **Settings → Model**.

## Environment switches

| variable | effect |
|---|---|
| `LOCAL_EJECT_AUTO_RECOVERY=1` | Enables periodic llama.cpp recovery for this host. Off by default. |
| `HERMES_NO_LOCAL_RUNTIME_BOOT=1` | Disables background startup and recovery even if recovery was enabled. Explicit Mount still works for an enabled runtime. |
| `HERMES_NO_LOCAL_RUNTIME_PRELOAD=1` | reserved (no preload code ships today) |
| `HERMES_LOCAL_EJECT_NATIVE=0` | disables the `pre_api_request` leg only: hooks fire from the chip's Mount, never from a native/CLI/cron load |
| `LOCAL_EJECT_STRATA_URL` | Initial Strata address (default `http://127.0.0.1:8080`). A saved port in Settings → Plugins → Local Eject takes precedence. |

</details>

<details>
<summary>Dashboard API and background jobs</summary>

All routes below use the prefix `/api/plugins/local-eject`.

| Route | Purpose |
| --- | --- |
| `GET /state` | Check the catalog, loaded models, GPU memory and current operation. |
| `POST /discover` | Rescan local models. |
| `POST /mount` | Load a specific model. |
| `POST /switch` | Unload the current model and load the selected one. |
| `POST /eject` | Unload a model. |
| `GET /gc/config`, `POST /gc/config` | Read or replace the saved cleanup selections. |
| `POST /gc` | Preview and apply `configured` with its plan. Legacy CLI modes remain available. |
| `POST /presets/delete` | Remove a llama.cpp preset using its exact `model_id`, current scan `revision` and `confirm: true`. |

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

For advanced cleanup, send `{"mode":"deep","dry_run":true}` to `POST /gc`. Review the targets, then send the same mode with `dry_run` set to false and the returned `plan` string. Use `zombies` for orphaned helpers only.

Local Eject checks Strata's `GET /v1/models` before and after `POST /v1/unload`. If you're debugging a 404 from llama.cpp, its management routes live at the server root. Skip the `/v1` prefix there.

</details>

<details>
<summary>Command-line cleanup and registering your own helper</summary>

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

</details>

## Found a bug?

[Open an issue](https://github.com/johiny/hermes-local-eject/issues) and tell us which runtime you used, what you clicked and what happened. If it's a VRAM issue, your GPU and the models you were trying to fit on it help too.

## License

MIT — see [LICENSE](LICENSE).
