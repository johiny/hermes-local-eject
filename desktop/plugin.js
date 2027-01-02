/**
 * local-eject — status-bar chip to eject the local llama.cpp model.
 *
 * - The status-bar chip offers direct eject on the left and the picker on the right.
 * - ⌘K commands: "Eject local model" and "Stop llama.cpp server".
 * - Default keybind: mod+alt+e (rebindable in Settings → Keybinds).
 * - Settings ▸ Plugins ▸ Local Eject: language picker (Auto / English /
 *   Español / 日本語 / 中文). Strings ship in all four; English is the
 *   fallback whenever a key is missing.
 *
 * Backend: ~/.hermes/plugins/local-eject/dashboard/plugin_api.py
 */

import {
  atom,
  ConfirmDialog,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  host,
  icons,
  Input,
  KEYBINDS_AREA,
  PALETTE_AREA,
  SegmentedControl,
  STATUSBAR_AREAS,
  Tip,
  cn,
  queryClient,
  usePluginI18n,
  useQuery,
  useValue
} from '@hermes/plugin-sdk'
import { useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const PLUGIN_ID = 'local-eject'
// The provider id the managed llama.cpp runtime registers its models under (hermes_cli/local_runtime).
const LOCAL_PROVIDER = 'llamacpp'
const STATE_KEY = [PLUGIN_ID, 'state']
const LANG_KEY = 'lang'
const LANGS = ['auto', 'en', 'es', 'ja', 'zh']

// ── strings ──────────────────────────────────────────────────

const MESSAGES = {
  en: {
    'chip.mount': 'Mount',
    'operation.busy': 'Another operation is running',
    'strata.missing': 'Missing files',
    'chip.eject': 'Eject',
    'chip.loading': 'Loading',
    'chip.unloading': 'Ejecting',
    'chip.cleaning': 'Cleaning',
    'tip.loading': 'loading the model into VRAM…',
    'tip.unloading': 'freeing the model from VRAM…',
    'tip.cleaning': 'freeing models, the vision sidecar and leftover processes…',
    'settings.ejectSide': 'Eject button position',
    'settings.left': 'Left',
    'settings.right': 'Right',
    'menu.search': 'Search local models…',
    'menu.noResults': 'No matching models',
    'menu.clear': 'Clear search',
    'chip.switch': 'Switch',
    'menu.multiple': 'Eject one model first',
    'tip.loaded': (model, vram) => `${model} loaded${vram ? ` · VRAM ${vram}` : ''} — Select another model`,
    'tip.idle': 'no model loaded — click to mount one into VRAM',
    'tip.down': 'engine is off — click to start it and mount the model',
    'toast.title': 'Local model',
    'toast.mountFailed': 'Could not mount a local model',
    'toast.selectFailed': 'Mounted, but the model picker could not be switched — choose it there',
    'toast.engineDown': 'The local engine is not running — start it (Settings → Local models → Start) and retry',
    'status.loaded': 'loaded',
    'status.loading': 'loading…',
    'status.unloaded': 'unloaded',
    'status.unknown': 'unknown',
    'refresh.label': 'Refresh models',
    'preset.remove': "Delete preset",
    'preset.cancel': "Cancel",
    'preset.warning': "Remove this llama.cpp preset for all agents? The GGUF file stays on disk. Hermes may regenerate the preset.",
    'preset.done': "Preset deleted",
    'preset.reload': "The router still needs to refresh its model list.",
    'preset.idle': "Eject llama.cpp models first.",
    'preset.missing': "Missing file",
    'refresh.hint': 'Scans Strata, presets.ini and local GGUF folders.',
    'refresh.done': count => `${count} local model${count === 1 ? '' : 's'} found`,
    'refresh.meta': (count, time) => `${count} found · scanned ${time}`,
    'refresh.stale': 'The gateway still runs the previous plugin backend — restart it (hermes gateway restart) to rescan models',
    'refresh.title': 'Local models',
    'refresh.staged': 'preset',
    'refresh.unstaged': 'no preset',
    'refresh.empty': 'No local models found',
    'model.unstaged': 'on disk · no preset',
    'menu.empty': 'No model staged to mount',
    'gc.label': 'Clean VRAM',
    'gc.llama': 'Unload llama.cpp models',
    'gc.strata': 'Unload Strata models',
    'gc.helpers': 'Stop registered helpers',
    'gc.orphans': 'Stop verified orphan helpers',
    'gc.comfy': 'Unload ComfyUI models',
    'gc.free_memory': 'Also clear the ComfyUI execution cache',
    'gc.queue': 'ComfyUI waits for an empty queue. Busy queues are skipped.',
    'gc.posts': 'Local POST requests',
    'gc.add': 'Add endpoint',
    'gc.remove': 'Remove',
    'gc.save': 'Save cleanup settings',
    'gc.saved': 'Saved',
    'gc.run': 'Run saved cleanup actions',
    'gc.invalid': 'Invalid JSON object',
    'gc.enabled': 'Enabled',
    'gc.discard': 'Discard edits',
    'gc.preview': 'Checking targets…',
    'gc.confirm': 'Confirm cleanup',
    'gc.back': 'Back',
    'gc.upgrade': 'Reload the Hermes gateway to enable safe cleanup.',
    'palette.gc': 'Clean VRAM',
    'toast.gcTitle': 'VRAM cleaning',
    'toast.gcNone': 'Nothing to clean',
    'toast.stopTitle': 'Local runtime',
    'toast.stopped': 'llama.cpp engine stopped',
    'toast.stopFailed': 'Could not stop the engine',
    'palette.eject': 'Eject local model (free VRAM)',
    'palette.stop': 'Stop llama.cpp server',
    'palette.ejectDetail.idle': 'no model loaded',
    'palette.ejectDetail.loaded': (model, vram) => (vram ? `${model} · VRAM ${vram}` : model),
    'palette.stopDetail.up': 'engine running',
    'palette.stopDetail.down': 'engine stopped',
    'keybind.category': 'Local runtime',
    'keybind.eject': 'Eject local model',
    'settings.title': 'Local Eject',
    'port.label': 'Strata port',
    'port.save': 'Save port',
    'port.hint': 'Use the same port in your chat provider. The next launch updates the Hermes profile in Strata.',
    'port.invalid': 'Enter a port from 1 to 65535.',
    'port.active': 'Eject the model and stop Strata before changing the port.',
    'port.saved': 'Port saved',
    'port.failed': 'Could not save the port',
    'settings.language': 'Language',
    'settings.languageHint':
      'Ships English, Spanish, Japanese and Chinese. "Auto" follows the app language.',
    'settings.auto': 'Auto',
    'settings.idleLabel': 'Mount text',
    'settings.ejectLabel': 'Eject text',
    'settings.idleIcon': 'Mount icon',
    'settings.loadedIcon': 'Eject icon',
    'settings.overrideHint':
      'Empty = the localized default. Custom text and icons apply in every language.',
    'settings.reset': 'Reset to defaults',
    'hooks.title': "Lifecycle hooks",
    'hooks.hint': "HTTP calls sent around a model load — before it loads, once it is loaded, and after it is unloaded. \"Before\" fires for every way a local model starts loading: the chip's Mount, the native model picker, the CLI and cron. Add the endpoints your other apps need to hear about.",
    'hooks.needsRestart': "The hooks backend is not loaded yet — restart the gateway once to pick it up.",
    'hooks.save': "Save hooks",
    'hooks.saving': "Saving…",
    'hooks.saved': "Hooks saved",
    'hooks.saveError': "Could not save the hooks",
    'hooks.test': "Test",
    'hooks.add': "Add hook",
    'hooks.remove': "Remove hook",
    'hooks.name': "Name",
    'hooks.url': "http://127.0.0.1:8188/free",
    'hooks.body': "{\"unload_models\": true, \"free_memory\": true}",
    'hooks.timeout': "seconds",
    'hooks.empty': "no hooks",
    'hooks.badJson': "Body is not valid JSON",
    'hooks.on': "On",
    'hooks.off': "Off",
    'hooks.event.before_load': "Before a model loads",
    'hooks.event.after_load': "After a model loads",
    'hooks.event.after_unload': "After a model unloads"
  },
  es: {
    'chip.mount': 'Cargar',
    'operation.busy': 'Hay otra operación en curso',
    'strata.missing': 'Faltan archivos',
    'chip.eject': 'Expulsar',
    'chip.loading': 'Cargando',
    'chip.unloading': 'Expulsando',
    'chip.cleaning': 'Limpiando',
    'tip.loading': 'cargando el modelo a la VRAM…',
    'tip.unloading': 'liberando el modelo de la VRAM…',
    'tip.cleaning': 'liberando modelos, sidecar de visión y procesos huérfanos…',
    'settings.ejectSide': 'Posición del botón Expulsar',
    'settings.left': 'Izquierda',
    'settings.right': 'Derecha',
    'menu.search': 'Buscar modelos locales…',
    'menu.noResults': 'Sin coincidencias',
    'menu.clear': 'Borrar búsqueda',
    'chip.switch': 'Cambiar',
    'menu.multiple': 'Expulsa primero uno de los modelos',
    'tip.loaded': (model, vram) => `${model} cargado${vram ? ` · VRAM ${vram}` : ''} — Elige otro modelo`,
    'tip.idle': 'sin modelo cargado — click para cargarlo en la VRAM',
    'tip.down': 'motor apagado — click para arrancarlo y cargar el modelo',
    'toast.title': 'Modelo local',
    'toast.mountFailed': 'No se pudo cargar un modelo local',
    'toast.selectFailed': 'Se montó, pero no se pudo cambiar el selector — elígelo ahí',
    'toast.engineDown': 'El motor local no está encendido — arráncalo (Settings → Local models → Start) y reintenta',
    'status.loaded': 'cargado',
    'status.loading': 'cargando…',
    'status.unloaded': 'descargado',
    'status.unknown': 'desconocido',
    'refresh.label': 'Refrescar modelos',
    'preset.remove': "Borrar preset",
    'preset.cancel': "Cancelar",
    'preset.warning': "¿Borrar este preset de llama.cpp para todos los agentes? El archivo GGUF se conserva. Hermes podría volver a generar el preset.",
    'preset.done': "Preset borrado",
    'preset.reload': "El servidor aún debe actualizar su lista de modelos.",
    'preset.idle': "Expulsa primero los modelos de llama.cpp.",
    'preset.missing': "Archivo ausente",
    'refresh.hint': 'Busca modelos en Strata, presets.ini y las carpetas de archivos GGUF.',
    'refresh.done': count => `${count} modelo${count === 1 ? '' : 's'} local${count === 1 ? '' : 'es'} encontrado${count === 1 ? '' : 's'}`,
    'refresh.meta': (count, time) => `${count} encontrados · escaneado ${time}`,
    'refresh.stale': 'El gateway sigue con el backend anterior del plugin — reinícialo (hermes gateway restart) para reescanear los modelos',
    'refresh.title': 'Modelos locales',
    'refresh.staged': 'preset',
    'refresh.unstaged': 'sin preset',
    'refresh.empty': 'No hay modelos locales',
    'model.unstaged': 'en disco · sin preset',
    'menu.empty': 'No hay modelo para montar',
    'gc.label': 'Limpiar VRAM',
    'gc.llama': 'Descargar modelos de llama.cpp',
    'gc.strata': 'Descargar modelos de Strata',
    'gc.helpers': 'Detener auxiliares registrados activos',
    'gc.orphans': 'Detener auxiliares huérfanos verificados',
    'gc.comfy': 'Descargar modelos de ComfyUI',
    'gc.free_memory': 'Vaciar también la caché de ejecución de ComfyUI',
    'gc.queue': 'Se omite ComfyUI si hay trabajos en curso o en cola.',
    'gc.posts': 'Peticiones POST locales',
    'gc.add': 'Añadir endpoint',
    'gc.remove': 'Eliminar',
    'gc.save': 'Guardar limpieza',
    'gc.saved': 'Guardado',
    'gc.run': 'Ejecutar las acciones de limpieza guardadas',
    'gc.invalid': 'Objeto JSON no válido',
    'gc.enabled': 'Activado',
    'gc.discard': 'Descartar cambios',
    'gc.preview': 'Comprobando procesos…',
    'gc.confirm': 'Confirmar limpieza',
    'gc.back': 'Volver',
    'gc.upgrade': 'Reinicia el gateway de Hermes para activar la limpieza segura.',
    'palette.gc': 'Limpiar VRAM',
    'toast.gcTitle': 'Limpieza de VRAM',
    'toast.gcNone': 'No había nada que limpiar',
    'toast.stopTitle': 'Runtime local',
    'toast.stopped': 'Motor llama.cpp detenido',
    'toast.stopFailed': 'No se pudo detener el motor',
    'palette.eject': 'Expulsar modelo local (liberar VRAM)',
    'palette.stop': 'Detener servidor llama.cpp',
    'palette.ejectDetail.idle': 'sin modelo cargado',
    'palette.ejectDetail.loaded': (model, vram) => (vram ? `${model} · VRAM ${vram}` : model),
    'palette.stopDetail.up': 'motor en marcha',
    'palette.stopDetail.down': 'motor detenido',
    'keybind.category': 'Runtime local',
    'keybind.eject': 'Expulsar modelo local',
    'settings.title': 'Local Eject',
    'port.label': 'Puerto de Strata',
    'port.save': 'Guardar puerto',
    'port.hint': 'Usa el mismo puerto en tu proveedor de chat. El próximo inicio actualizará el perfil de Hermes en Strata.',
    'port.invalid': 'Introduce un puerto del 1 al 65535.',
    'port.active': 'Expulsa el modelo y detén Strata antes de cambiar el puerto.',
    'port.saved': 'Puerto guardado',
    'port.failed': 'No se pudo guardar el puerto',
    'settings.language': 'Idioma',
    'settings.languageHint':
      'Incluye inglés, español, japonés y chino. «Auto» sigue el idioma de la app.',
    'settings.auto': 'Auto',
    'settings.idleLabel': 'Texto al cargar',
    'settings.ejectLabel': 'Texto al expulsar',
    'settings.idleIcon': 'Icono al cargar',
    'settings.loadedIcon': 'Icono al expulsar',
    'settings.overrideHint':
      'Vacío = el texto traducido por defecto. El texto y los iconos propios valen para todos los idiomas.',
    'settings.reset': 'Restablecer',
    'hooks.title': "Hooks de ciclo de vida",
    'hooks.hint': "Llamadas HTTP alrededor de una carga de modelo: antes de cargarlo, al terminar y después de expulsarlo. \"Antes\" se dispara con cualquier forma de cargar un modelo local: el botón Mount del chip, el selector nativo, la CLI y cron. Añade los endpoints que tus otras apps necesiten escuchar.",
    'hooks.needsRestart': "El backend de hooks aún no está cargado — reinicia el gateway una vez para activarlo.",
    'hooks.save': "Guardar hooks",
    'hooks.saving': "Guardando…",
    'hooks.saved': "Hooks guardados",
    'hooks.saveError': "No se pudieron guardar los hooks",
    'hooks.test': "Probar",
    'hooks.add': "Añadir hook",
    'hooks.remove': "Quitar hook",
    'hooks.name': "Nombre",
    'hooks.url': "http://127.0.0.1:8188/free",
    'hooks.body': "{\"unload_models\": true, \"free_memory\": true}",
    'hooks.timeout': "segundos",
    'hooks.empty': "sin hooks",
    'hooks.badJson': "El cuerpo no es JSON válido",
    'hooks.on': "Sí",
    'hooks.off': "No",
    'hooks.event.before_load': "Antes de cargar un modelo",
    'hooks.event.after_load': "Al cargar un modelo",
    'hooks.event.after_unload': "Al expulsar un modelo"
  },
  ja: {
    'chip.mount': '読み込み',
    'operation.busy': '別の操作を実行中です',
    'strata.missing': 'ファイル不足',
    'chip.eject': '排出',
    'chip.loading': '読み込み中',
    'chip.unloading': '排出中',
    'chip.cleaning': '掃除中',
    'tip.loading': 'モデルを VRAM に読み込み中…',
    'tip.unloading': 'モデルを VRAM から解放中…',
    'tip.cleaning': 'モデル・ビジョンサイドカー・残存プロセスを解放中…',
    'settings.ejectSide': '排出ボタンの位置',
    'settings.left': '左',
    'settings.right': '右',
    'menu.search': 'ローカルモデルを検索…',
    'menu.noResults': '該当するモデルはありません',
    'menu.clear': '検索をクリア',
    'chip.switch': '切り替え',
    'menu.multiple': '先にモデルを一つ排出してください',
    'tip.loaded': (model, vram) => `${model} 読み込み済み${vram ? ` · VRAM ${vram}` : ''} — モデルを切り替え`,
    'tip.idle': 'モデル未読み込み — クリックで VRAM に読み込み',
    'tip.down': 'エンジン停止中 — クリックで起動してモデルを読み込み',
    'toast.title': 'ローカルモデル',
    'toast.mountFailed': 'ローカルモデルを読み込めませんでした',
    'toast.selectFailed': '読み込みは完了しましたが、モデル選択を切り替えられませんでした — 選択器で選んでください',
    'toast.engineDown': 'ローカルエンジンが停止しています — Settings → Local models → Start で起動して再試行してください',
    'status.loaded': '読込済み',
    'status.loading': '読込中…',
    'status.unloaded': '未読込',
    'status.unknown': '不明',
    'refresh.label': 'モデルを再スキャン',
    'preset.remove': "プリセットを削除",
    'preset.cancel': "キャンセル",
    'preset.warning': "全エージェントの llama.cpp プリセットを削除しますか？ GGUF ファイルは保持されます。Hermes が再生成する場合があります。",
    'preset.done': "プリセットを削除しました",
    'preset.reload': "サーバーのモデル一覧を更新してください。",
    'preset.idle': "先に llama.cpp モデルを解放してください。",
    'preset.missing': "ファイルなし",
    'refresh.hint': 'Strata、presets.ini、ローカルの GGUF フォルダーを検索します。',
    'refresh.done': count => `${count} 件のローカルモデル`,
    'refresh.meta': (count, time) => `${count} 件 · 走査 ${time}`,
    'refresh.stale': 'ゲートウェイが旧バージョンのプラグイン処理のままです — `hermes gateway restart` で再起動すると再スキャンできます',
    'refresh.title': 'ローカルモデル',
    'refresh.staged': 'プリセット',
    'refresh.unstaged': 'プリセット無し',
    'refresh.empty': 'ローカルモデルがありません',
    'model.unstaged': 'ディスク上・プリセット無し',
    'menu.empty': '読み込めるモデルがありません',
    'gc.label': 'VRAM を掃除',
    'gc.llama': 'llama.cpp モデルを解放',
    'gc.strata': 'Strata モデルを解放',
    'gc.helpers': '登録済みの補助プロセスを停止',
    'gc.orphans': '孤立した補助プロセスを停止',
    'gc.comfy': 'ComfyUI モデルを解放',
    'gc.free_memory': 'ComfyUI の実行キャッシュも消去',
    'gc.queue': '処理中または待機中のジョブがある場合はスキップします。',
    'gc.posts': 'ローカル POST',
    'gc.add': '追加',
    'gc.remove': '削除',
    'gc.save': '設定を保存',
    'gc.saved': '保存しました',
    'gc.run': '保存した設定で実行',
    'gc.invalid': 'JSON が無効です',
    'gc.enabled': '有効',
    'gc.discard': '変更を破棄',
    'gc.preview': '確認中…',
    'gc.confirm': '実行',
    'gc.back': '戻る',
    'gc.upgrade': 'Hermes ゲートウェイを再起動してください。',
    'palette.gc': 'VRAM を掃除',
    'toast.gcTitle': 'VRAM 掃除',
    'toast.gcNone': '掃除するものはありません',
    'toast.stopTitle': 'ローカルランタイム',
    'toast.stopped': 'llama.cpp エンジンを停止しました',
    'toast.stopFailed': 'エンジンを停止できませんでした',
    'palette.eject': 'ローカルモデルを排出（VRAM 解放）',
    'palette.stop': 'llama.cpp サーバーを停止',
    'palette.ejectDetail.idle': 'モデル未読み込み',
    'palette.ejectDetail.loaded': (model, vram) => (vram ? `${model} · VRAM ${vram}` : model),
    'palette.stopDetail.up': 'エンジン稼働中',
    'palette.stopDetail.down': 'エンジン停止',
    'keybind.category': 'ローカルランタイム',
    'keybind.eject': 'ローカルモデルを排出',
    'settings.title': 'Local Eject',
    'port.label': 'Strata のポート',
    'port.save': 'ポートを保存',
    'port.hint': 'チャットの接続先にも同じポートを設定してください。次回起動時に Strata の Hermes プロファイルが更新されます。',
    'port.invalid': '1～65535 のポートを入力してください。',
    'port.active': '変更前にモデルを排出し Strata を停止してください。',
    'port.saved': 'ポートを保存しました',
    'port.failed': '保存できませんでした',
    'settings.language': '言語',
    'settings.languageHint':
      '英語・スペイン語・日本語・中国語に対応。「自動」はアプリの言語に従います。',
    'settings.auto': '自動',
    'settings.idleLabel': '読み込み時の表示',
    'settings.ejectLabel': '排出時の表示',
    'settings.idleIcon': '読み込みアイコン',
    'settings.loadedIcon': '排出アイコン',
    'settings.overrideHint': '空欄なら言語ごとの既定値。独自のテキストとアイコンは全言語に適用されます。',
    'settings.reset': '既定に戻す',
    'hooks.title': "ライフサイクルフック",
    'hooks.hint': "モデルの読み込み前・読み込み後・解放後に送る HTTP 呼び出しです。「読み込み前」はチップの Mount・ネイティブのモデル選択・CLI・cron のすべてで発火します。他のアプリに伝えたいエンドポイントを追加してください。",
    'hooks.needsRestart': "フックのバックエンドがまだ読み込まれていません — ゲートウェイを一度再起動してください。",
    'hooks.save': "フックを保存",
    'hooks.saving': "保存中…",
    'hooks.saved': "保存しました",
    'hooks.saveError': "フックを保存できませんでした",
    'hooks.test': "テスト",
    'hooks.add': "フックを追加",
    'hooks.remove': "フックを削除",
    'hooks.name': "名前",
    'hooks.url': "http://127.0.0.1:8188/free",
    'hooks.body': "{\"unload_models\": true, \"free_memory\": true}",
    'hooks.timeout': "秒",
    'hooks.empty': "フックなし",
    'hooks.badJson': "本文が有効な JSON ではありません",
    'hooks.on': "オン",
    'hooks.off': "オフ",
    'hooks.event.before_load': "モデル読み込み前",
    'hooks.event.after_load': "モデル読み込み後",
    'hooks.event.after_unload': "モデル解放後"
  },
  zh: {
    'chip.mount': '加载',
    'operation.busy': '其他操作正在运行',
    'strata.missing': '缺少文件',
    'chip.eject': '弹出',
    'chip.loading': '加载中',
    'chip.unloading': '卸载中',
    'chip.cleaning': '清理中',
    'tip.loading': '正在将模型加载到显存…',
    'tip.unloading': '正在从显存中释放模型…',
    'tip.cleaning': '正在释放模型、视觉 sidecar 与遗留进程…',
    'settings.ejectSide': '弹出按钮位置',
    'settings.left': '左侧',
    'settings.right': '右侧',
    'menu.search': '搜索本地模型…',
    'menu.noResults': '没有匹配的模型',
    'menu.clear': '清空搜索',
    'chip.switch': '切换',
    'menu.multiple': '请先弹出一个模型',
    'tip.loaded': (model, vram) => `${model} 已加载${vram ? ` · VRAM ${vram}` : ''} — 选择其他模型`,
    'tip.idle': '未加载模型 — 点击加载到 VRAM',
    'tip.down': '引擎已停止 — 点击启动并加载模型',
    'toast.title': '本地模型',
    'toast.mountFailed': '无法加载本地模型',
    'toast.selectFailed': '已挂载，但无法切换模型选择器 — 请在选择器中选取',
    'toast.engineDown': '本地引擎未运行 — 请在 Settings → Local models → Start 启动后重试',
    'status.loaded': '已加载',
    'status.loading': '加载中…',
    'status.unloaded': '未加载',
    'status.unknown': '未知',
    'refresh.label': '重新扫描模型',
    'preset.remove': "删除预设",
    'preset.cancel': "取消",
    'preset.warning': "删除所有智能体的此 llama.cpp 预设？GGUF 文件会保留。Hermes 可能会重新生成预设。",
    'preset.done': "已删除预设",
    'preset.reload': "服务器仍需刷新模型列表。",
    'preset.idle': "请先卸载 llama.cpp 模型。",
    'preset.missing': "文件缺失",
    'refresh.hint': '扫描 Strata、presets.ini 和本地 GGUF 文件夹。',
    'refresh.done': count => `发现 ${count} 个本地模型`,
    'refresh.meta': (count, time) => `${count} 个 · 扫描于 ${time}`,
    'refresh.stale': '网关仍在运行旧版插件后端 — 用 `hermes gateway restart` 重启后可重新扫描模型',
    'refresh.title': '本地模型',
    'refresh.staged': '已配置',
    'refresh.unstaged': '未配置',
    'refresh.empty': '未发现本地模型',
    'model.unstaged': '磁盘上 · 无预设',
    'menu.empty': '没有可加载的模型',
    'gc.label': '清理显存',
    'gc.llama': '卸载 llama.cpp 模型',
    'gc.strata': '卸载 Strata 模型',
    'gc.helpers': '停止已注册的辅助进程',
    'gc.orphans': '停止已验证的孤立辅助进程',
    'gc.comfy': '卸载 ComfyUI 模型',
    'gc.free_memory': '同时清空 ComfyUI 执行缓存',
    'gc.queue': '有运行中或排队的任务时跳过 ComfyUI。',
    'gc.posts': '本地 POST 请求',
    'gc.add': '添加端点',
    'gc.remove': '移除',
    'gc.save': '保存清理设置',
    'gc.saved': '已保存',
    'gc.run': '按已保存的设置清理',
    'gc.invalid': 'JSON 对象无效',
    'gc.enabled': '启用',
    'gc.discard': '放弃更改',
    'gc.preview': '正在检查…',
    'gc.confirm': '确认清理',
    'gc.back': '返回',
    'gc.upgrade': '请重启 Hermes 网关以启用安全清理。',
    'palette.gc': '清理显存',
    'toast.gcTitle': '显存清理',
    'toast.gcNone': '没有需要清理的内容',
    'toast.stopTitle': '本地运行时',
    'toast.stopped': 'llama.cpp 引擎已停止',
    'toast.stopFailed': '无法停止引擎',
    'palette.eject': '弹出本地模型（释放 VRAM）',
    'palette.stop': '停止 llama.cpp 服务器',
    'palette.ejectDetail.idle': '未加载模型',
    'palette.ejectDetail.loaded': (model, vram) => (vram ? `${model} · VRAM ${vram}` : model),
    'palette.stopDetail.up': '引擎运行中',
    'palette.stopDetail.down': '引擎已停止',
    'keybind.category': '本地运行时',
    'keybind.eject': '弹出本地模型',
    'settings.title': 'Local Eject',
    'port.label': 'Strata 端口',
    'port.save': '保存端口',
    'port.hint': '聊天服务需使用相同端口。下次启动时会更新 Strata 中的 Hermes 配置。',
    'port.invalid': '请输入 1 到 65535 之间的端口。',
    'port.active': '更改端口前请卸载模型并停止 Strata。',
    'port.saved': '端口已保存',
    'port.failed': '端口保存失败',
    'settings.language': '语言',
    'settings.languageHint': '内置英语、西班牙语、日语和中文。“自动”跟随应用语言。',
    'settings.auto': '自动',
    'settings.idleLabel': '加载文本',
    'settings.ejectLabel': '弹出文本',
    'settings.idleIcon': '加载图标',
    'settings.loadedIcon': '弹出图标',
    'settings.overrideHint': '留空则使用对应语言的默认值。自定义文本和图标适用于所有语言。',
    'settings.reset': '恢复默认',
    'hooks.title': "生命周期钩子",
    'hooks.hint': "在模型加载前、加载后和释放后发送的 HTTP 调用。「加载前」会在所有本地模型加载方式下触发：卡片上的 Mount、原生模型选择器、CLI 和 cron。添加你其他应用需要接收的端点。",
    'hooks.needsRestart': "钩子后端尚未加载——重启一次网关即可启用。",
    'hooks.save': "保存钩子",
    'hooks.saving': "保存中…",
    'hooks.saved': "钩子已保存",
    'hooks.saveError': "无法保存钩子",
    'hooks.test': "测试",
    'hooks.add': "添加钩子",
    'hooks.remove': "删除钩子",
    'hooks.name': "名称",
    'hooks.url': "http://127.0.0.1:8188/free",
    'hooks.body': "{\"unload_models\": true, \"free_memory\": true}",
    'hooks.timeout': "秒",
    'hooks.empty': "没有钩子",
    'hooks.badJson': "正文不是有效的 JSON",
    'hooks.on': "开",
    'hooks.off': "关",
    'hooks.event.before_load': "模型加载前",
    'hooks.event.after_load': "模型加载后",
    'hooks.event.after_unload': "模型释放后"
  }
}

/** Flat dotted keys → the nested tree `ctx.i18n` resolves (it walks `a.b.c`). */
const nest = messages => {
  const tree = {}

  for (const [key, value] of Object.entries(messages)) {
    const parts = key.split('.')
    let node = tree

    for (const part of parts.slice(0, -1)) {
      node[part] = node[part] || {}
      node = node[part]
    }

    node[parts[parts.length - 1]] = value
  }

  return tree
}

const NESTED = Object.fromEntries(Object.entries(MESSAGES).map(([locale, bundle]) => [locale, nest(bundle)]))

/** Forced-language lookup: chosen bundle → English → the key itself. */
const pick = (lang, key, args = []) => {
  const bundle = MESSAGES[lang] || MESSAGES.en
  const value = bundle[key] ?? MESSAGES.en[key] ?? key

  return typeof value === 'function' ? value(...args) : value
}

/** The user's pick: 'auto' (app language) or one of en/es/ja/zh. */
const $lang = atom('auto')

// ── customizable chip ────────────────────────────────────────

/** No plain down arrow in the icon set: flip the up arrow. */
const ArrowDown = props => jsx(icons.ArrowUp, { ...props, className: cn('rotate-180', props.className) })

/** Icons offered in Settings ▸ Plugins ▸ Local Eject. */
const ICONS = {
  'arrow-down': ArrowDown,
  'arrow-up': icons.ArrowUp,
  activity: icons.Activity,
  check: icons.CheckCircle2,
  circle: icons.CircleIcon,
  cpu: icons.Cpu,
  eject: icons.Eject,
  plug: icons.Plug,
  power: icons.Power,
  zap: icons.Zap
}

const ICON_KEYS = Object.keys(ICONS)
const OVR_KEY = 'overrides'
const OVERRIDE_DEFAULTS = { ejectSide: 'left', ejectText: '', idleIcon: 'arrow-up', idleText: '', loadedIcon: 'arrow-down' }

/** Empty string = "use the localized default"; icons fall back to arrow-up/arrow-down. */
const $overrides = atom({ ...OVERRIDE_DEFAULTS })

/** In-flight mount/eject: { kind: 'loading'|'unloading', model?: string, at: number }. */
const $busy = atom(null)

const saveOverrides = (ctx, patch) => {
  const next = { ...$overrides.get(), ...patch }

  $overrides.set(next)
  ctx.storage.set(OVR_KEY, next)
}

// `auto` asks the SDK (app locale); anything else reads our own bundle.
const makeT = pluginT => (key, ...args) => ($lang.get() === 'auto' ? pluginT(key, ...args) : pick($lang.get(), key, args))

// ── model helpers ────────────────────────────────────────────

const shortName = id => {
  if (!id) {
    return 'local'
  }

  // orcarouter_Qwen3.8-27B-Uncensored-Q4_K_M -> Qwen3.8-27B
  const segments = String(id).split('_')
  const seg = segments.length > 1 && segments[1].length >= 4 ? segments[1] : segments[0]
  const parts = seg.split('-')

  while (parts.length > 1 && /^(uncensored|abliterated|q\d|iq\d|f16|bf16|gguf|mxfp)/i.test(parts[parts.length - 1])) {
    parts.pop()
  }

  return parts.join('-').slice(0, 24) || 'local'
}

const gb = mb => (typeof mb === 'number' ? `${(mb / 1024).toFixed(1)} GB` : null)

const QUANT_RE = /(IQ\d+_[A-Z0-9_]+|Q\d+_K(?:_[SML])?|Q\d+_\d+|F16|BF16|MXFP\d+[A-Z0-9_]*)$/i

/** The identity shortName() trims away: source, tuning and quant. */
const modelMeta = id => {
  const raw = String(id || '')
  const bits = []
  const source = raw.match(/^([a-z0-9]+)_(?=[A-Z])/i)

  if (source) {
    bits.push(source[1])
  }

  if (/uncensored/i.test(raw)) {
    bits.push('Uncensored')
  } else if (/abliterated/i.test(raw)) {
    bits.push('Abliterated')
  }

  const quant = raw.match(QUANT_RE)

  if (quant) {
    bits.push(quant[1].toUpperCase())
  }

  return bits.join(' · ')
}

/** Router statuses that mean "this model is in VRAM". */
const RESIDENT = new Set(['loaded', 'ready'])

/** Localized status label, falling back to the raw router status. */
const statusText = (t, status) => {
  const key = `status.${status}`
  const text = t(key)

  return text === key ? String(status || '') : text
}

// ── actions ──────────────────────────────────────────────────

function activeStrata(state) {
  return state?.strata?.find(m => m.status === 'loaded')
}

function focusedChat() {
  return host.state.focusedSessionId?.get?.() || host.state.activeSessionId?.get?.() || null
}

// A short POST queues the request. Poll its own ID even when another chat
// becomes active, so a later operation can never select the wrong model.
async function modelAction(ctx, path, body, kind) {
  if ($busy.get()) throw new Error('Local Eject · ' + makeT(ctx.i18n.t)('operation.busy'))
  const state = queryClient.getQueryData(STATE_KEY)
  if (state && !state.operation_api) throw new Error(makeT(ctx.i18n.t)('refresh.stale'))
  const request = { at: Date.now(), kind, model: body.model_id }
  $busy.set(request)
  try {
    let result = await ctx.rest(path, {
      body: { ...body, background: true }, method: 'POST', timeoutMs: 30_000
    })
    const id = result?.id
    let retries = 0
    while (result?.pending) {
      if (!id || Date.now() - request.at > 1_260_000) throw new Error('Local Eject · timeout')
      $busy.set({ ...request, percent: result.percent })
      await new Promise(resolve => setTimeout(resolve, 1200))
      try {
        result = await ctx.rest('/operation?job_id=' + encodeURIComponent(id), { timeoutMs: 15_000 })
        retries = 0
      } catch (err) {
        if (++retries >= 3) throw err
        continue
      }
      if (result?.id !== id) throw new Error(result?.error || 'Local Eject · operation unavailable')
    }
    const t = makeT(ctx.i18n.t)
    if (path === "/gc" && result?.mode && !result.pending) return result
    if (!result?.ok) {
      const message = result?.error === 'engine_not_running' ? t('toast.engineDown')
        : result?.error || t('toast.mountFailed')
      const done = result?.ejected?.length ? result.ejected.join(', ') + ' ✓ · ' : ''
      throw new Error(done + message)
    }
    return result
  } finally {
    $busy.set(null)
    queryClient.invalidateQueries({ queryKey: STATE_KEY })
  }
}

async function ejectModel(ctx, strata = activeStrata(queryClient.getQueryData(STATE_KEY)), modelId) {
  try {
    const body = strata ? { runtime: 'strata', model_id: strata.id } : { model_id: modelId }
    await modelAction(ctx, '/eject', body, 'unloading')
  } catch (err) {
    host.notifyError(err)
  }
}

const $lastCleanup = atom(null)

function cleanupNames(result, preview) {
  const models = preview ? result.would_eject : result.ejected
  const strata = preview ? result.strata?.loaded : result.strata?.unloaded_models
  const helpers = preview ? result.auxiliaries : [...(result.stopped || []), ...(result.killed || [])]
  return [
    ...(models || []).map(name => 'llama.cpp · ' + name),
    ...(strata || []).map(name => 'Strata · ' + name),
    ...((preview ? result.endpoints : result.accepted) || []).map(url => 'POST ' + url),
    ...(helpers || []).map(row => row.role + ' (PID ' + row.pid + ')')
  ]
}

const $cleanupConfirm = atom(null)
async function cleanVram(ctx, scope = 'chip', plan) {
  const mode = 'configured'
  const t = makeT(ctx.i18n.t)
  try {
    // Never send an execution request to a legacy /gc that kills by command line.
    const state = queryClient.getQueryData(STATE_KEY) || await ctx.rest('/state', { timeoutMs: 30000 })
    if (!state.gc_modes?.includes(mode)) throw new Error(t('gc.upgrade'))
    if (!plan) {
      const preview = await ctx.rest('/gc', { method: 'POST', body: { mode, dry_run: true }, timeoutMs: 30000 })
      if (!preview?.plan || preview.mode !== mode) throw new Error(preview?.error || t('gc.upgrade'))
      if (preview.confirm) {
        $cleanupConfirm.set({ ctx, scope, preview })
        return
      }
      plan = preview.plan
    }
    const res = await modelAction(ctx, '/gc', { dry_run: false, mode, plan }, 'cleaning')
    const names = cleanupNames(res, false)
    const lines = names.map(name => '✓ ' + name)
    if (names.length && Number.isFinite(res.vram_before_mb) && Number.isFinite(res.vram_after_mb)) {
      const delta = res.vram_before_mb - res.vram_after_mb
      lines.push('GPU 0 · ' + res.vram_before_mb + ' → ' + res.vram_after_mb + ' MiB' +
        (delta > 0 ? ' (−' + delta + ' MiB)' : ''))
    }
    if (res.error) lines.push(res.error)
    if (!lines.length) lines.push(t('toast.gcNone'))
    $lastCleanup.set(lines)
    host.notify({
      durationMs: 8000, kind: !res.ok ? 'error' : names.length ? 'success' : 'info',
      message: lines.join(' · '), title: t('toast.gcTitle')
    })
  } catch (err) {
    $lastCleanup.set([String(err?.message || err)])
    host.notifyError(err)
  }
}

function CleanupDialog({ scope }) {
  const item = useValue($cleanupConfirm)
  if (!item || item.scope !== scope) return null
  const { ctx, preview } = item
  const t = makeT(ctx.i18n.t)
  return jsx(ConfirmDialog, {
    open: true, title: t('gc.label'),
    description: [...cleanupNames(preview, true), preview.error].filter(Boolean).join(' · '),
    confirmLabel: t('gc.confirm'), cancelLabel: t('gc.back'), dismissOnConfirm: true,
    onClose: () => $cleanupConfirm.set(null),
    onConfirm: () => {
      $cleanupConfirm.set(null)
      return cleanVram(ctx, scope, preview.plan)
    }
  })
}

const GC_KEY = [PLUGIN_ID, 'cleanup-config']
const gcButton = 'w-fit rounded-md border border-(--border) px-2.5 py-1 text-xs hover:bg-(--ui-control-active-background) disabled:opacity-50'
function CleanupControls({ ctx, t, menu = false, disabled = false }) {
  const busy = useValue($busy)
  const previous = useValue($lastCleanup)
  const props = {
    disabled: disabled || !!busy, title: t('gc.run'),
    className: 'flex items-center gap-2 px-2.5 py-1.5 text-xs hover:bg-(--ui-control-active-background) disabled:opacity-50',
    children: [jsx(icons.Trash2, { className: 'size-3.5' }, 'icon'), t('gc.label')]
  }
  if (menu) return jsx(DropdownMenuItem, { ...props, onSelect: () => void cleanVram(ctx) })
  return jsxs('div', { children: [
    jsx('button', { ...props, type: 'button', onClick: () => void cleanVram(ctx, 'settings') }),
    previous && jsx('div', { role: 'status', className: 'text-xs break-all', children: previous.join(' · ') }),
    jsx(CleanupDialog, { scope: 'settings' })
  ] })
}

function CleanupSettings({ ctx, t }) {
  const { data, isError } = useQuery({
    queryKey: GC_KEY, queryFn: () => ctx.rest('/gc/config'), retry: false, staleTime: 5000
  })
  const [draft, edit] = useState(null)
  const [saving, setSaving] = useState(false)
  const [note, setNote] = useState('')
  if (!data?.config) return jsx('p', { children: t(isError ? 'gc.upgrade' : 'gc.preview') })
  const cfg = draft || { ...data.config, endpoints: data.config.endpoints.map(row => ({
    ...row, body: JSON.stringify(row.body)
  })) }
  const patch = change => { edit({ ...cfg, ...change }); setNote('') }
  const update = (index, change) => patch({ endpoints: cfg.endpoints.map((r,i) => i === index ? { ...r, ...change } : r) })
  const toggle = (key, value = cfg[key], change = next => patch({ [key]: next })) =>
    jsxs('label', { className: 'flex items-center gap-2 text-xs cursor-pointer', children: [
      jsx('input', { type: 'checkbox', checked: value, onChange: e => change(e.target.checked) }), t('gc.' + key)
    ] }, key)
  const save = async () => {
    setSaving(true)
    try {
      const endpoints = cfg.endpoints.map(row => {
        let body
        try { body = JSON.parse(row.body) } catch { throw new Error(t('gc.invalid')) }
        if (!body || typeof body !== 'object' || Array.isArray(body)) throw new Error(t('gc.invalid'))
        return { ...row, body }
      })
      const res = await ctx.rest('/gc/config', { method: 'POST', body: { ...cfg, endpoints } })
      if (!res?.ok) throw new Error(res?.error || t('gc.upgrade'))
      await queryClient.invalidateQueries({ queryKey: GC_KEY })
      edit(null)
      setNote(t('gc.saved'))
    } catch (err) {
      setNote(String(err.message || err))
    } finally { setSaving(false) }
  }
  const button = (key, onClick, disabled = false) => jsx('button', {
    type: 'button', className: gcButton, disabled, onClick, children: t('gc.' + key)
  })
  const hint = key => jsx('p', { className: 'text-[0.6875rem] text-(--ui-text-tertiary)', children: t('gc.' + key) })
  return jsxs('section', { className: 'flex max-w-md flex-col gap-2 border-t border-(--border) pt-4', children: [
    jsx('h3', { className: 'text-sm font-medium', children: t('gc.label') }),
    jsxs('fieldset', { disabled: saving, className: 'flex min-w-0 flex-col gap-2', children: [
      ...['llama','strata','helpers','orphans','comfy'].map(key => toggle(key)),
      cfg.comfy && jsxs('div', { className: 'ml-5 flex flex-col gap-2', children: [
        jsx(Input, { 'aria-label': 'ComfyUI POST URL', value: cfg.comfy_url, onChange: e => patch({ comfy_url: e.target.value }) }),
        toggle('free_memory'), hint('queue')
      ] }),
      jsx('h4', { className: 'mt-2 text-xs font-medium', children: t('gc.posts') }),
      hint('hint'),
      ...cfg.endpoints.map((row,i) => jsxs('div', { className: 'flex flex-col gap-2 rounded-md border border-(--border) p-2', children: [
        jsxs('div', { className: 'flex items-center justify-between', children: [
          toggle('enabled', row.enabled, enabled => update(i, {enabled})),
          button('remove', () => patch({ endpoints: cfg.endpoints.filter((_,j) => j !== i) }))
        ] }),
        jsx(Input, { 'aria-label': 'POST URL ' + (i+1), placeholder: 'http://127.0.0.1:1234/unload', value: row.url,
          onChange: e => update(i, { url: e.target.value }) }),
        jsx('textarea', { 'aria-label': 'JSON ' + (i+1), className: 'w-full rounded border border-(--border) bg-transparent p-2 font-mono text-xs',
          rows: 3, value: row.body, onChange: e => update(i, { body: e.target.value }) })
      ] }, i)),
      button('add', () => patch({ endpoints: [...cfg.endpoints, { enabled: true, url: '', body: '{}' }] }), cfg.endpoints.length >= 10),
      jsxs('div', { className: 'flex gap-2', children: [
        button('save', save, !draft || saving),
        draft && button('discard', () => { edit(null); setNote('') })
      ] })
    ] }),
    note && jsx('span', { role: 'status', className: 'text-xs', children: note }),
    jsx(CleanupControls, { ctx, t, disabled: !!draft || saving })
  ] })
}


async function refreshModels(ctx) {
  const t = makeT(ctx.i18n.t)

  try {
    const res = await ctx.rest('/discover', { body: { force: true }, method: 'POST', timeoutMs: 30_000 })

    host.notify({
      durationMs: 4000,
      kind: 'success',
      message: t('refresh.done', res?.count ?? 0),
      title: t('toast.title')
    })
  } catch (err) {
    const text = String(err?.message || err || '')

    // Same trap as Clean VRAM: a gateway started before this backend 404s the route.
    if (text.includes('404')) {
      host.notify({
        durationMs: 9000,
        kind: 'error',
        message: t('refresh.stale'),
        title: t('toast.title')
      })
    } else {
      host.notifyError(err)
    }
  } finally {
    queryClient.invalidateQueries({ queryKey: STATE_KEY })
  }
}

async function selectInPicker(ctx, modelId, sid) {
  const t = makeT(ctx.i18n.t)
  // No live chat: the app snapshots the persisted composer pick at session.create, so there is
  // nothing to re-point yet. Optional calls keep this alive on an older host build whose plugin
  // SDK lacks focusedSessionId.
  if (!sid || sid !== focusedChat() || !modelId || host.state.model?.get?.() === modelId) {
    return
  }

  // The composer picker's own wire (app/session/hooks/use-model-controls.ts): `<model> --provider
  // <id>` on config.set targets the live session and repaints every surface. Upstream a plain pick
  // is session-scoped policy and does NOT rewrite config.yaml (#90235), so neither do we.
  try {
    await host.request('config.set', {
      key: 'model',
      session_id: sid,
      value: `${modelId} --provider ${LOCAL_PROVIDER}`
    })
  } catch (err) {
    // The mount itself succeeded; only the picker stayed put. Say it once, quietly.
    host.notify({ durationMs: 6000, kind: 'error', message: t('toast.selectFailed'), title: t('toast.title') })
    console.warn(`local-eject: select model after mount failed: ${err?.message || err}`)
  }
}

function currentModels(state) {
  return [
    ...(state?.resident || []).map(model_id => ({ runtime: 'llamacpp', model_id })),
    ...(state?.strata || []).filter(m => m.status === 'loaded').map(m => ({ runtime: 'strata', model_id: m.id }))
  ]
}

async function mountModel(ctx, modelId, runtime = 'llamacpp', state = queryClient.getQueryData(STATE_KEY)) {
  const sid = focusedChat()
  try {
    const sources = currentModels(state)
    if (sources.some(m => m.runtime === runtime && m.model_id === modelId)) return
    if (sources.length > 1) throw new Error(makeT(ctx.i18n.t)('menu.multiple'))
    const source = sources[0]
    const res = await modelAction(ctx, source ? '/switch' : '/mount',
      { model_id: modelId, runtime, source }, 'loading')
    if (res.pending !== false || res.mounted !== modelId) throw new Error(makeT(ctx.i18n.t)('toast.mountFailed'))
    if (runtime !== 'strata') await selectInPicker(ctx, modelId, sid)
  } catch (err) {
    host.notifyError(err)
  }
}

async function stopServer(ctx) {
  const t = makeT(ctx.i18n.t)

  try {
    const res = await ctx.rest('/stop', { body: {}, method: 'POST', timeoutMs: 120_000 })

    host.notify({
      durationMs: 4000,
      kind: res?.ok ? 'success' : 'error',
      message: res?.ok ? t('toast.stopped') : res?.error || t('toast.stopFailed'),
      title: t('toast.stopTitle')
    })
  } catch (err) {
    host.notifyError(err)
  } finally {
    queryClient.invalidateQueries({ queryKey: STATE_KEY })
  }
}

// ── UI ───────────────────────────────────────────────────────

// Mounted inside the menu portal, so each opening starts with a clean filter.
function LocalCatalog({ ctx, data, t, multiple }) {
  const [query, setQuery] = useState('')
  const [highlight, setHighlight] = useState(null)
  const [refreshing, setRefreshing] = useState(false)
  const list = useRef(null)
  const input = useRef(null)
  const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const scan = data.scan || {}
  const files = new Map((scan.entries || []).map(row => [row.id, row]))
  const missing = new Set(scan.missing || [])
  const llama = new Map(Object.entries(data.models || {}))
  for (const [id, file] of files) {
    if (id && !llama.has(id) && file.exists && file.staged !== false) llama.set(id, 'unloaded')
  }
  for (const id of scan.unstaged || []) {
    if (llama.get(id) === 'unloaded' || llama.get(id) === 'stopped') llama.delete(id)
  }
  const groups = [
    ['Strata', (data.strata || []).map(m => ({
      id: m.id, name: m.name || m.id, runtime: 'strata', status: m.status,
      reason: !m.exists && m.status !== 'loaded' ? t('strata.missing') : '',
      detail: m.missing?.join(', ')
    }))],
    ['llama.cpp', [...llama].filter(([id, status]) => !missing.has(id) || RESIDENT.has(status))
      .map(([id, status]) => ({ id, name: id, runtime: 'llamacpp', status }))],
    ['GGUF', [...new Set(scan.unstaged || [])].filter(id => !llama.has(id))
      .map(id => ({ id, name: id, reason: t('model.unstaged') }))]
  ]
  const rows = []
  for (const [group, items] of groups) {
    for (const item of items) {
      const file = item.runtime === 'strata' ? null : files.get(item.id)
      const size = file?.size_mb
      const meta = [
        size ? (size < 1024 ? size + ' MB' : gb(size)) : '',
        file?.ctx ? Number(file.ctx).toLocaleString() + ' ctx' : ''
      ].filter(Boolean).join(' · ')
      const text = [group, item.name, item.id, meta, modelMeta(item.id)].join(' ').toLowerCase()
      if (!terms.every(term => text.includes(term))) continue
      const current = RESIDENT.has(item.status)
      rows.push({ ...item, group, meta, current, key: group + ':' + item.id,
        disabled: !!(current || multiple || item.reason || item.status === 'loading') })
    }
  }
  const choices = rows.filter(row => !row.disabled)
  const index = choices.findIndex(row => row.key === highlight)
  const active = choices[index] || (terms.length ? choices[0] : null)

  const reset = value => {
    setQuery(value)
    setHighlight(null)
    if (list.current) list.current.scrollTop = 0
  }
  const keyDown = event => {
    if (event.key === 'Escape' || event.key === 'Tab') return
    event.stopPropagation()
    if (event.nativeEvent?.isComposing || !choices.length) return
    if (event.key === 'Enter') {
      event.preventDefault()
      if (!event.repeat && active) list.current?.querySelector('[data-kb-active]')?.click()
      return
    }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    event.preventDefault()
    const from = choices.indexOf(active)
    const next = event.key === 'ArrowDown' ? (from + 1) % choices.length
      : from <= 0 ? choices.length - 1 : from - 1
    setHighlight(choices[next].key)
    list.current?.querySelectorAll('[data-pickable]')[next]?.scrollIntoView({ block: 'nearest' })
  }
  const refresh = async () => {
    setRefreshing(true)
    try { await refreshModels(ctx) } finally {
      setRefreshing(false)
      input.current?.focus()
    }
  }
  const content = []
  for (const [group] of groups) {
    const matches = rows.filter(row => row.group === group)
    if (!matches.length) continue
    content.push(jsx('div', {
      'data-slot': 'dropdown-menu-label', 'data-model-picker-heading': 'true',
      className: 'px-2.5 py-1.5 text-xs font-medium text-(--ui-text-tertiary)',
      children: group
    }, group))
    for (const row of matches) {
      const selected = row === active
      content.push(jsxs(DropdownMenuItem, {
        className: cn('gap-2 rounded-none px-2.5 py-1 text-xs',
          selected && 'bg-(--ui-control-active-background) text-foreground'),
        'data-kb-active': selected ? '' : undefined,
        'data-pickable': row.disabled ? undefined : '',
        disabled: row.disabled,
        title: row.detail || row.id,
        style: row.current ? { opacity: 1 } : undefined,
        onSelect: () => { if (!row.disabled) void mountModel(ctx, row.id, row.runtime, data) },
        children: [
          jsx('span', { className: 'min-w-0 flex-1 truncate', children: row.name }),
          row.reason || row.meta ? jsx('span', {
            className: 'shrink-0 text-[0.625rem] tabular-nums text-(--ui-text-tertiary)',
            children: row.reason || row.meta
          }) : null,
          row.current ? jsx(icons.Check, { 'aria-label': statusText(t, 'loaded'), className: 'size-3.5 shrink-0 text-emerald-500' }) : null
        ]
      }, row.key))
    }
  }
  return [
    jsxs('div', {
      'data-slot': 'model-picker-filter-bar', className: 'mp-bar flex items-center gap-2 p-2',
      children: [
        jsxs('div', {
          'data-slot': 'dropdown-menu-search', className: 'mp-search flex min-w-0 flex-1 items-center gap-2 px-2 py-1',
          children: [
            jsx(icons.Search, { 'aria-hidden': true, className: 'mp-search-icon size-3.5 text-(--ui-text-tertiary)' }),
            jsx('input', {
              ref: input, autoFocus: true, spellCheck: false, type: 'text',
              className: 'mp-search-input h-7 min-w-0 flex-1 bg-transparent text-xs text-foreground focus:outline-hidden',
              placeholder: t('menu.search'), 'aria-label': t('menu.search'),
              value: query, onChange: e => reset(e.target.value), onKeyDown: keyDown
            }),
            query && jsx('button', {
              type: 'button', 'aria-label': t('menu.clear'), className: 'shrink-0 text-(--ui-text-tertiary)',
              onClick: () => { reset(''); input.current?.focus() },
              children: jsx(icons.X, { className: 'size-3.5' })
            })
          ]
        }),
        jsx('button', {
          type: 'button', title: t('refresh.label'), 'aria-label': t('refresh.label'),
          className: 'mp-control rounded-md p-2 text-(--ui-text-tertiary) hover:text-foreground',
          style: { minWidth: 0, width: '2.5rem' }, disabled: refreshing,
          onClick: refresh, children: jsx(icons.RefreshCw, { className: cn('size-3.5', refreshing && 'animate-spin') })
        })
      ]
    }, 'search'),
    jsx(DropdownMenuSeparator, { className: 'mx-0' }, 'search-sep'),
    jsx('div', {
      ref: list, 'data-slot': 'model-catalog-menu',
      className: 'dt-portal-scrollbar max-h-[max(150px,30dvh)] overflow-y-auto py-0.5',
      style: { minHeight: 0, maxHeight: 'max(150px, 30dvh)', overflowY: 'auto', overscrollBehavior: 'contain' },
      children: content.length ? content : jsx('div', {
        role: 'status', className: 'px-3 py-3 text-xs text-(--ui-text-tertiary)',
        children: terms.length ? t('menu.noResults') : t('menu.empty')
      })
    }, 'list')
  ]
}


function EjectChip({ ctx }) {
  const pluginT = usePluginI18n(PLUGIN_ID)
  const t = makeT(pluginT)
  useValue($lang)
  const ov = useValue($overrides)
  const busyState = useValue($busy)

  const { data } = useQuery({
    queryFn: () => ctx.rest('/state', { timeoutMs: 30000 }),
    queryKey: STATE_KEY,
    placeholderData: previous => previous,
    refetchInterval: busyState ? 3000 : 8000,
    retry: false,
    staleTime: 4000
  })

  // `data` is undefined on the first render and whenever a poll fails while the
  // gateway is restarting — reading through it crashed the whole contribution
  // boundary ("Cannot read properties of undefined (reading 'resident')").
  if (!data || data.enabled === false) {
    return null
  }

  const strata = data.strata || []
  const active = activeStrata(data)
  const resident = [...(active ? ['Strata · ' + active.name] : []), ...(data.resident || [])]
  const loaded = resident.length > 0
  const vram = gb(data.vram?.used_mb)
  const model = active ? resident[0] : loaded ? shortName(resident[0]) : 'local'
  const idleLabel = ov.idleText?.trim() || t('chip.mount')
  const ejectLabel = ov.ejectText?.trim() || t('chip.eject')
  const multiple = resident.length > 1
  const split = resident.length === 1
  const label = multiple ? resident.length + ' · ' + t('chip.switch') : loaded ? t('chip.switch') : idleLabel
  const StatusIcon = ICONS[loaded ? ov.loadedIcon : ov.idleIcon] || icons.ArrowUp
  const models = Object.entries(data.models || {})
  const tipLabel = loaded
    ? t('tip.loaded', resident.join(', '), vram)
    : data.server
      ? t('tip.idle')
      : t('tip.down')

  // In-flight work beats the polled state: while a model loads or unloads the router keeps
  // reporting the *previous* status, so the chip would look frozen for up to a poll interval.
  // Two sources: the router saying "loading" (whoever triggered it) and our own request.
  const loadingModel = models.find(([, status]) => status === 'loading')?.[0] || strata.find(m => m.status === 'loading')?.id || null
  const clientBusy = busyState || data.operation
  const unloadingModel = models.find(([, status]) => status === 'unloading')?.[0]
  const busyKind = clientBusy?.kind || (loadingModel ? 'loading' : unloadingModel ? 'unloading' : null)
  const busyModel = clientBusy?.model || loadingModel || unloadingModel

  if (busyKind) {
    const percent = clientBusy?.percent ?? data.progress?.[busyModel]
    const busyLabel = t(`chip.${busyKind}`) + (busyModel ? ' ' + shortName(busyModel) : '') +
      (busyKind === 'loading' && Number.isFinite(percent) ? ' · ' + percent + '%' : '')

    return jsx(Tip, {
      label: t(`tip.${busyKind}`),
      children: jsxs('span', {
        className: 'inline-flex h-full cursor-default items-center gap-1.5 px-1.5 text-[0.6875rem] text-(--ui-text-secondary)',
        children: [
          jsx(icons.Loader2, {
            'aria-hidden': true,
            className: 'size-3 shrink-0 animate-spin text-(--ui-text-tertiary)',
            strokeWidth: 2
          }),
          jsx('span', { children: busyLabel }),
          // Animated ellipsis: `animate-pulse` ships in the built CSS, `animate-bounce` does not,
          // and a CSS animation keeps running without re-rendering the chip every 400 ms.
          jsx('span', {
            'aria-hidden': true,
            className: 'inline-flex',
            children: [0, 1, 2].map(index =>
              jsx(
                'span',
                {
                  className: 'animate-pulse',
                  style: { animationDelay: `${index * 220}ms`, animationDuration: '1.1s' },
                  children: '·'
                },
                String(index)
              )
            )
          })
        ]
      })
    })
  }

  // Native model-pill chrome: same row metrics, a quiet hover and the chevron
  // that says "there is a list" — the same three ingredients ModelPill uses.
  const chipClass = cn(
    'inline-flex h-full min-w-0 items-center gap-1 rounded-md px-2 text-xs font-normal',
    'text-(--ui-text-tertiary) hover:bg-(--chrome-action-hover) hover:text-foreground',
    loaded && 'text-(--ui-text-secondary) hover:text-foreground'
  )

  const chipBody = [
    !split && jsx(StatusIcon, {
      'aria-hidden': true,
      className: cn('size-3 shrink-0', loaded ? 'text-emerald-500' : 'text-(--ui-text-quaternary)'),
      strokeWidth: 1.75
    }),
    split ? jsx('span', { className: 'min-w-0 truncate', children: model }) : null,
    jsx('span', { className: 'shrink-0', children: split ? '· ' + label : label }),
    jsx(icons.ChevronDown, {
      'aria-hidden': true,
      className: 'size-2.5 shrink-0 opacity-50',
      strokeWidth: 1.75
    })
  ]

  const picker = jsxs(DropdownMenu, {
    children: [
      jsxs(DropdownMenuTrigger, {
        className: cn(chipClass, 'data-[state=open]:text-(--ui-text-primary)'),
        title: tipLabel,
        'aria-label': split ? t('chip.switch') + ' · ' + model : label,
        children: chipBody
      }),
      jsxs(DropdownMenuContent, {
        align: 'end',
        className: 'w-72 p-0',
        'data-model-picker-surface': 'true',
        onEntryFocus: event => event.preventDefault(),
        style: {
          display: 'flex', flexDirection: 'column',
          backgroundColor: 'color-mix(in srgb, var(--portal-surface-floating, var(--ui-bg-elevated)) 92%, transparent)',
          backdropFilter: 'blur(18px) saturate(125%)'
        },
        side: 'top',
        sideOffset: 8,
        children: [
          multiple ? jsx(DropdownMenuItem, { disabled: true, children: t('menu.multiple') }) : null,
          jsx(LocalCatalog, { ctx, data, t, multiple }),
          ...(multiple ? [
            jsx(DropdownMenuSeparator, {}, 'eject-sep'),
            ...currentModels(data).map(({ runtime, model_id }) => {
              const row = runtime === 'strata' ? strata.find(m => m.id === model_id) : null
              return jsx(DropdownMenuItem, {
                className: 'gap-2 rounded-none px-2.5 py-1.5 text-xs',
                title: model_id,
                onSelect: () => void ejectModel(ctx, row, model_id),
                children: ejectLabel + ' · ' + (row ? 'Strata · ' + row.name : 'llama.cpp · ' + shortName(model_id))
              }, 'eject:' + runtime + ':' + model_id)
            })
          ] : []),
          jsx(DropdownMenuSeparator, { className: 'mx-0' }, 'gc-sep'),
          jsx(CleanupControls, { ctx, t, menu: true })
        ]
      })
    ]
  })

  if (!split) return jsxs('span', { children: [picker, jsx(CleanupDialog, { scope: 'chip' })] })

  // Keep the button outside the menu trigger. Capture the displayed ID so a
  // refresh between render and click cannot turn a single eject into eject-all.
  const targetId = active?.id ?? data.resident[0]
  const ejectTitle = ejectLabel + ' · ' + (active ? 'Strata' : 'llama.cpp') + ' · ' + targetId
  const eject = jsxs('button', {
    type: 'button',
    title: ejectTitle,
    'aria-label': ejectTitle,
    className: cn(chipClass, 'shrink-0'),
    onClick: () => void ejectModel(ctx, active || null, targetId),
    children: [
      jsx(StatusIcon, { 'aria-hidden': true, className: 'size-3 shrink-0 text-emerald-500', strokeWidth: 1.75 }),
      jsx('span', { children: ejectLabel })
    ]
  })
  const divider = jsx('span', { 'aria-hidden': true, className: 'h-3 shrink-0 border-l border-(--border)' })
  return jsxs('div', {
    role: 'group',
    'aria-label': model,
    className: 'inline-flex h-full min-w-0 items-center',
    children: [...(ov.ejectSide === 'right' ? [picker, divider, eject] : [eject, divider, picker]), jsx(CleanupDialog, { scope: 'chip' })]
  })
}

const LANGUAGE_OPTIONS = [
  { id: 'auto', label: 'Auto' },
  { id: 'en', label: 'English' },
  { id: 'es', label: 'Español' },
  { id: 'ja', label: '日本語' },
  { id: 'zh', label: '中文' }
]

function TextRow({ label, onChange, placeholder, value }) {
  return jsxs('div', {
    className: 'flex flex-col gap-1.5',
    children: [
      jsx('div', { className: 'text-[0.8125rem] font-medium', children: label }),
      jsx(Input, {
        className: 'max-w-xs',
        onChange: event => onChange(event.target.value.slice(0, 28)),
        placeholder,
        value
      })
    ]
  })
}

function IconRow({ label, onChange, value }) {
  return jsxs('div', {
    className: 'flex flex-col gap-1.5',
    children: [
      jsx('div', { className: 'text-[0.8125rem] font-medium', children: label }),
      jsx('div', {
        className: 'flex flex-wrap items-center gap-1',
        children: ICON_KEYS.map(key =>
          jsx('button', {
            'aria-pressed': value === key,
            className: cn(
              'inline-flex size-7 items-center justify-center rounded-[5px] transition-colors',
              value === key
                ? 'bg-(--ui-bg-tertiary) text-(--ui-text-primary)'
                : 'text-(--ui-text-tertiary) hover:text-(--ui-text-primary)'
            ),
            onClick: () => onChange(key),
            title: key,
            type: 'button',
            children: jsx(ICONS[key], { 'aria-hidden': true, className: 'size-4', strokeWidth: 1.75 })
          }, key)
        )
      })
    ]
  })
}

// ── lifecycle hooks (settings) ───────────────────────────────
//
// Every mutation edits a DRAFT held in an atom; nothing is sent until Save. The draft is seeded by
// the query, so a failed first fetch leaves it empty and the section renders the "restart the
// gateway" hint instead of pretending the list is empty.

const HOOKS_KEY = [PLUGIN_ID, 'hooks']
const HOOK_EVENTS = ['before_load', 'after_load', 'after_unload']
const $hooksDraft = atom(null)
const $hooksNote = atom('')
const $hooksBusy = atom(false)

const cloneEvents = events => {
  const next = {}
  for (const event of HOOK_EVENTS) {
    next[event] = (events?.[event] || []).map(hook => ({
      name: hook.name || '',
      enabled: hook.enabled !== false,
      method: hook.method || 'POST',
      url: hook.url || '',
      bodyText: hook.json ? JSON.stringify(hook.json) : '',
      timeout: hook.timeout ?? 10,
      headers: hook.headers || {},
      expect: hook.expect || []
    }))
  }
  return next
}

const blankHook = () => ({
  name: '',
  enabled: true,
  method: 'POST',
  url: '',
  bodyText: '',
  timeout: 10,
  headers: {},
  expect: []
})

function HookFields({ hook, onChange, onRemove, t }) {
  return jsxs('div', {
    className: 'flex flex-col gap-2 rounded-md border border-(--border) px-3 py-2.5',
    children: [
      jsxs('div', {
        className: 'flex items-center gap-2',
        children: [
          jsx(Input, {
            className: 'min-w-0 flex-1',
            onChange: event => onChange({ name: event.target.value.slice(0, 40) }),
            placeholder: t('hooks.name'),
            value: hook.name
          }),
          jsx(SegmentedControl, {
            onChange: next => onChange({ enabled: next === 'on' }),
            options: [
              { id: 'on', label: t('hooks.on') },
              { id: 'off', label: t('hooks.off') }
            ],
            sizing: 'content',
            value: hook.enabled ? 'on' : 'off'
          }),
          jsx('button', {
            className:
              'shrink-0 rounded-md border border-(--border) px-2 py-1 text-[0.625rem] text-(--ui-text-tertiary) transition-colors hover:border-(--ui-text-quaternary) hover:text-(--ui-text-primary)',
            onClick: onRemove,
            title: t('hooks.remove'),
            type: 'button',
            children: '✕'
          })
        ]
      }),
      jsx(Input, {
        onChange: event => onChange({ url: event.target.value.trim() }),
        placeholder: t('hooks.url'),
        value: hook.url
      }),
      jsxs('div', {
        className: 'flex items-center gap-2',
        children: [
          jsx(SegmentedControl, {
            onChange: next => onChange({ method: next }),
            options: [
              { id: 'POST', label: 'POST' },
              { id: 'GET', label: 'GET' }
            ],
            sizing: 'content',
            value: hook.method === 'GET' ? 'GET' : 'POST'
          }),
          jsx(Input, {
            className: 'w-16',
            onChange: event => onChange({ timeout: event.target.value }),
            placeholder: t('hooks.timeout'),
            value: String(hook.timeout ?? '')
          })
        ]
      }),
      jsx(Input, {
        className: 'font-mono text-[0.6875rem]',
        onChange: event => onChange({ bodyText: event.target.value }),
        placeholder: t('hooks.body'),
        value: hook.bodyText
      })
    ]
  })
}

function HooksSection({ ctx, t }) {
  const draft = useValue($hooksDraft)
  const note = useValue($hooksNote)
  const busy = useValue($hooksBusy)

  const { data, isError } = useQuery({
    queryFn: async () => {
      const res = await ctx.rest('/hooks/config')

      // Seed the draft once per session: a later refetch must not clobber unsaved edits.
      if (res && res.ok && !$hooksDraft.get()) {
        $hooksDraft.set({ events: cloneEvents(res.events), poll_seconds: res.poll_seconds })
      }

      return res
    },
    placeholderData: previous => previous,
    queryKey: HOOKS_KEY,
    retry: false,
    staleTime: 10_000
  })

  const patch = (event, index, changes) => {
    const current = $hooksDraft.get()

    if (!current) {
      return
    }

    $hooksDraft.set({
      ...current,
      events: {
        ...current.events,
        [event]: current.events[event].map((hook, i) => (i === index ? { ...hook, ...changes } : hook))
      }
    })
  }

  const remove = (event, index) => {
    const current = $hooksDraft.get()

    if (!current) {
      return
    }

    $hooksDraft.set({
      ...current,
      events: { ...current.events, [event]: current.events[event].filter((_, i) => i !== index) }
    })
  }

  const add = event => {
    const current = $hooksDraft.get()

    if (!current) {
      return
    }

    $hooksDraft.set({
      ...current,
      events: { ...current.events, [event]: [...current.events[event], blankHook()] }
    })
  }

  const save = async () => {
    const current = $hooksDraft.get()

    if (!current) {
      return
    }

    const events = {}

    for (const event of HOOK_EVENTS) {
      events[event] = current.events[event].map(hook => {
        let parsed = null

        if (hook.bodyText && hook.bodyText.trim()) {
          try {
            parsed = JSON.parse(hook.bodyText)
          } catch {
            throw new Error(`${t('hooks.badJson')}: ${event} → ${hook.name || hook.url}`)
          }
        }

        return {
          name: hook.name || hook.url,
          enabled: hook.enabled,
          method: hook.method,
          url: hook.url,
          json: parsed,
          headers: hook.headers,
          timeout: Number(hook.timeout) || 10,
          expect: hook.expect
        }
      })
    }

    $hooksBusy.set(true)
    $hooksNote.set('')

    try {
      const res = await ctx.rest('/hooks/save', { body: { events, poll_seconds: current.poll_seconds }, method: 'POST' })

      if (res && res.ok) {
        $hooksDraft.set({ events: cloneEvents(res.events), poll_seconds: res.poll_seconds })
        $hooksNote.set(t('hooks.saved'))
        queryClient.invalidateQueries({ queryKey: HOOKS_KEY })
      } else {
        $hooksNote.set(`${t('hooks.saveError')}: ${res?.error || '?'}`)
      }
    } catch (error) {
      $hooksNote.set(`${t('hooks.saveError')}: ${error?.message || error}`)
    } finally {
      $hooksBusy.set(false)
    }
  }

  const test = async event => {
    $hooksNote.set('')

    try {
      const res = await ctx.rest('/hooks/run', { body: { event }, method: 'POST' })

      if (res && res.ok) {
        const rows = (res.results || []).map(row => `${row.hook}: ${row.ok ? row.status : row.error}`)
        $hooksNote.set(rows.length ? `${event} → ${rows.join(' · ')}` : `${event} → ${t('hooks.empty')}`)
      } else {
        $hooksNote.set(`${event} → ${res?.error || '?'}`)
      }
    } catch (error) {
      $hooksNote.set(`${event} → ${error?.message || error}`)
    }
  }

  // A brand-new backend route 404s until the gateway restarts; say so instead of "no hooks".
  if (!draft) {
    return jsxs('div', {
      className: 'flex flex-col gap-2 border-t border-(--border) pt-4',
      children: [
        jsx('div', { className: 'text-[0.8125rem] font-medium', children: t('hooks.title') }),
        isError || (data && data.ok === false)
          ? jsx('p', {
              className: 'max-w-md text-[0.6875rem] leading-relaxed text-(--ui-text-tertiary)',
              children: t('hooks.needsRestart')
            })
          : null
      ]
    })
  }

  const field = (event, index, hook) =>
    jsx(
      HookFields,
      {
        hook,
        onChange: changes => patch(event, index, changes),
        onRemove: () => remove(event, index),
        t
      },
      `${event}-${index}`
    )

  return jsxs('div', {
    className: 'flex flex-col gap-3 border-t border-(--border) pt-4',
    children: [
      jsx('div', { className: 'text-[0.8125rem] font-medium', children: t('hooks.title') }),
      jsx('p', {
        className: 'max-w-md text-[0.6875rem] leading-relaxed text-(--ui-text-tertiary)',
        children: t('hooks.hint')
      }),
      ...HOOK_EVENTS.map(event =>
        jsxs(
          'div',
          {
            className: 'flex flex-col gap-2',
            children: [
              jsxs('div', {
                className: 'flex items-center justify-between gap-3',
                children: [
                  jsx('div', {
                    className: 'text-[0.75rem] font-medium text-(--ui-text-secondary)',
                    children: t(`hooks.event.${event}`)
                  }),
                  jsxs('div', {
                    className: 'flex shrink-0 items-center gap-2',
                    children: [
                      jsx('button', {
                        className:
                          'rounded-md border border-(--border) px-2 py-1 text-[0.625rem] text-(--ui-text-tertiary) transition-colors hover:border-(--ui-text-quaternary) hover:text-(--ui-text-primary)',
                        onClick: () => void test(event),
                        type: 'button',
                        children: t('hooks.test')
                      }),
                      jsx('button', {
                        className:
                          'rounded-md border border-(--border) px-2 py-1 text-[0.625rem] text-(--ui-text-tertiary) transition-colors hover:border-(--ui-text-quaternary) hover:text-(--ui-text-primary)',
                        onClick: () => add(event),
                        type: 'button',
                        children: `+ ${t('hooks.add')}`
                      })
                    ]
                  })
                ]
              }),
              draft.events[event].length
                ? draft.events[event].map((hook, index) => field(event, index, hook))
                : jsx('span', {
                    className: 'text-[0.625rem] text-(--ui-text-quaternary)',
                    children: t('hooks.empty')
                  })
            ]
          },
          event
        )
      ),
      jsxs('div', {
        className: 'flex items-center gap-3',
        children: [
          jsx('button', {
            className:
              'rounded-md border border-(--border) px-2.5 py-1 text-[0.6875rem] text-(--ui-text-secondary) transition-colors hover:border-(--ui-text-quaternary) hover:text-(--ui-text-primary) disabled:opacity-50',
            disabled: busy,
            onClick: () => void save().catch(error => $hooksNote.set(String(error?.message || error))),
            type: 'button',
            children: busy ? t('hooks.saving') : t('hooks.save')
          }),
          jsx('span', {
            className: 'min-w-0 flex-1 truncate text-[0.625rem] text-(--ui-text-quaternary)',
            children: note
          })
        ]
      })
    ]
  })
}

function DeletePreset({ ctx, row, t, disabled }) {
  const [revision, setRevision] = useState(null)
  const [saving, setSaving] = useState(false)
  const remove = async () => {
    setSaving(true)
    try {
      const result = await ctx.rest('/presets/delete', {
        method: 'POST', timeoutMs: 60000,
        body: { model_id: row.id, revision, confirm: true }
      })
      if (!result?.ok) throw new Error(result?.error || t('refresh.stale'))
      host.notify({ kind: result.reload_pending ? 'info' : 'success',
        title: t('preset.done'), message: result.reload_pending ? t('preset.reload') : row.id })
    } catch (err) {
      host.notifyError(err)
    } finally {
      setSaving(false)
      setRevision(null)
      queryClient.invalidateQueries({ queryKey: STATE_KEY })
    }
  }
  const style = 'shrink-0 rounded-md border border-(--border) px-2 py-1 text-xs disabled:opacity-50'
  return revision ? jsxs('div', {
    className: 'basis-full rounded-md border border-(--border) p-2 text-xs',
    children: [
      jsx('div', { className: 'mb-2 break-all font-medium', children: row.id }),
      jsx('p', { className: 'mb-2 text-(--ui-text-secondary)', children: t('preset.warning') }),
      jsxs('div', { className: 'flex justify-end gap-2', children: [
        jsx('button', { type: 'button', className: style, disabled: saving,
          onClick: () => setRevision(null), children: t('preset.cancel') }),
        jsx('button', { type: 'button', className: style + ' text-red-400', disabled: disabled || saving,
          onClick: remove, children: saving ? '…' : t('preset.remove') })
      ] })
    ]
  }) : jsx('button', {
    type: 'button', disabled, title: t(disabled ? 'preset.idle' : 'preset.remove'),
    'aria-label': t('preset.remove') + ' · ' + row.id,
    className: 'shrink-0 rounded-md p-1.5 text-(--ui-text-tertiary) hover:text-red-400 disabled:opacity-40',
    onClick: () => setRevision(row.revision),
    children: jsx(icons.Trash2, { className: 'size-3.5', 'aria-hidden': true })
  })
}



function StrataPort({ ctx, t, port, busy }) {
  const [draft, edit] = useState(null)
  const [saving, setSaving] = useState(false)
  const [note, setNote] = useState('')
  const value = draft ?? String(port ?? '')
  const valid = /^[0-9]{1,5}$/.test(value) && Number(value) >= 1 && Number(value) <= 65535
  const disabled = !!busy || saving || !valid || Number(value) === port
  const save = async () => {
    if (disabled) return
    setSaving(true)
    setNote('')
    try {
      const res = await ctx.rest('/strata/port', { method: 'POST', body: { port: Number(value) } })
      if (!res?.ok) {
        setNote(({ busy: 'operation.busy', invalid: 'port.invalid', active: 'port.active' })[res?.error] || 'port.failed')
        return
      }
      await queryClient.invalidateQueries({ queryKey: STATE_KEY })
      edit(null)
      setNote('port.saved')
    } catch {
      setNote('port.failed')
    } finally {
      setSaving(false)
    }
  }
  return jsxs('div', {
    className: 'flex max-w-md flex-col gap-1.5',
    children: [
      jsx('label', { htmlFor: 'local-eject-strata-port', className: 'text-[0.8125rem] font-medium', children: t('port.label') }),
      jsxs('div', { className: 'flex items-center gap-2', children: [
        jsx(Input, {
          id: 'local-eject-strata-port', className: 'w-28', inputMode: 'numeric', value, disabled: saving,
          'aria-invalid': !valid,
          onChange: event => { edit(event.target.value); setNote('') },
          onKeyDown: event => {
            if (event.key === 'Enter') { event.preventDefault(); void save() }
          }
        }),
        jsx('button', {
          type: 'button', disabled, onClick: save,
          className: 'rounded-md border border-(--border) px-2.5 py-1 text-[0.75rem] disabled:opacity-50',
          children: t(saving ? 'hooks.saving' : 'port.save')
        })
      ] }),
      jsx('p', { className: 'text-[0.6875rem] leading-relaxed text-(--ui-text-tertiary)', children: t('port.hint') }),
      jsx('span', { role: 'status', className: 'text-[0.75rem]', children: !valid ? t('port.invalid') : note && t(note) })
    ]
  })
}

function PluginSettings({ ctx }) {
  const pluginT = usePluginI18n(PLUGIN_ID)
  const t = makeT(pluginT)
  const lang = useValue($lang)
  const ov = useValue($overrides)

  // Same key as the chip: React Query shares the cache, so the scan info costs no extra request.
  const { data } = useQuery({
    queryFn: () => ctx.rest('/state', { timeoutMs: 30000 }),
    queryKey: STATE_KEY,
    placeholderData: previous => previous,
    refetchInterval: 15_000,
    retry: false,
    staleTime: 4000
  })
  const scan = data?.scan || {}
  const scanReady = typeof scan.count === 'number'
  const request = useValue($busy)
  const busy = request || data?.operation
  const mountLabel = currentModels(data).length ? t('chip.switch') : t('chip.mount')
  const found = [
    ...(data?.strata || []).map(row => ({ ...row, runtime: 'strata' })),
    ...(scan.entries || []).filter(row => row.exists !== false || row.staged).map(row => ({
      ...row, status: data.models?.[row.id], staged: row.staged || RESIDENT.has(data.models?.[row.id])
    }))
  ]

  const options = LANGUAGE_OPTIONS.map(option =>
    option.id === 'auto' ? { ...option, label: t('settings.auto') } : option
  )

  const changeLang = next => {
    $lang.set(LANGS.includes(next) ? next : 'auto')
    ctx.storage.set(LANG_KEY, $lang.get())
  }

  return jsxs('div', {
    className: 'flex flex-col gap-5',
    children: [
      data && ('strata_port' in data
        ? jsx(StrataPort, { ctx, t, busy, port: data.strata_port })
        : jsx('p', { children: t('refresh.stale') })),
      jsx(CleanupSettings, { ctx, t }),
      jsxs('div', {
        className: 'flex flex-col gap-1.5',
        children: [
          jsx('div', { className: 'text-[0.8125rem] font-medium', children: t('settings.language') }),
          jsx(SegmentedControl, { onChange: changeLang, options, sizing: 'content', value: lang }),
          jsx('p', {
            className: 'max-w-md text-[0.6875rem] leading-relaxed text-(--ui-text-tertiary)',
            children: t('settings.languageHint')
          })
        ]
      }),
      jsx('div', { className: 'h-px w-full max-w-md bg-(--ui-stroke-secondary)' }),
      jsx(TextRow, {
        label: t('settings.idleLabel'),
        onChange: next => saveOverrides(ctx, { idleText: next }),
        placeholder: t('chip.mount'),
        value: ov.idleText || ''
      }),
      jsx(TextRow, {
        label: t('settings.ejectLabel'),
        onChange: next => saveOverrides(ctx, { ejectText: next }),
        placeholder: t('chip.eject'),
        value: ov.ejectText || ''
      }),
      jsxs('div', {
        className: 'flex flex-col gap-1.5',
        children: [
          jsx('div', { className: 'text-[0.8125rem] font-medium', children: t('settings.ejectSide') }),
          jsx(SegmentedControl, {
            options: ['left', 'right'].map(id => ({ id, label: t('settings.' + id) })),
            onChange: ejectSide => saveOverrides(ctx, { ejectSide }),
            value: ov.ejectSide
          })
        ]
      }),
      jsx(IconRow, {
        label: t('settings.idleIcon'),
        onChange: next => saveOverrides(ctx, { idleIcon: next }),
        value: ov.idleIcon
      }),
      jsx(IconRow, {
        label: t('settings.loadedIcon'),
        onChange: next => saveOverrides(ctx, { loadedIcon: next }),
        value: ov.loadedIcon
      }),
      jsxs('div', {
        className: 'flex flex-col gap-2',
        children: [
          jsx('p', {
            className: 'max-w-md text-[0.6875rem] leading-relaxed text-(--ui-text-tertiary)',
            children: t('settings.overrideHint')
          }),
          jsx('button', {
            className:
              'w-fit text-[0.6875rem] text-(--ui-text-tertiary) underline-offset-2 hover:text-(--ui-text-primary) hover:underline',
            onClick: () => saveOverrides(ctx, { ...OVERRIDE_DEFAULTS }),
            type: 'button',
            children: t('settings.reset')
          })
        ]
      }),
      jsxs('div', {
        className: 'flex flex-col gap-2',
        children: [
          jsxs('div', {
            className: 'flex items-center justify-between gap-3',
            children: [
              jsx('div', { className: 'text-[0.8125rem] font-medium', children: t('refresh.title') }),
              jsx('button', {
                className:
                  'w-fit shrink-0 rounded-md border border-(--border) px-2.5 py-1 text-[0.6875rem] text-(--ui-text-secondary) transition-colors hover:border-(--ui-text-quaternary) hover:text-(--ui-text-primary)',
                onClick: () => void refreshModels(ctx),
                type: 'button',
                children: t('refresh.label')
              })
            ]
          }),
          jsx('p', {
            className: 'max-w-md text-[0.6875rem] leading-relaxed text-(--ui-text-tertiary)',
            children: t('refresh.hint')
          }),
          jsx('div', {
            className: 'flex max-w-md flex-col gap-1 rounded-md border border-(--border) px-3 py-2',
            children: !scanReady
              ? jsx('span', {
                  className: 'text-[0.6875rem] leading-relaxed text-(--ui-text-quaternary)',
                  children: t('refresh.stale')
                })
              : found.length
                ? found.map((row, index) =>
                  jsxs(
                    'div',
                    {
                      className: 'flex flex-wrap items-center gap-1.5',
                      children: [
                        jsxs('span', {
                          className: 'flex min-w-0 flex-1 flex-col',
                          children: [
                            jsx('span', { className: 'truncate text-[0.6875rem]', children: row.name || shortName(row.id) }),
                            jsx('span', {
                              className: 'truncate text-[0.625rem] text-(--ui-text-quaternary)',
                              children: row.runtime === 'strata' ? 'Strata' : ['llama.cpp', modelMeta(row.id), row.size_mb && gb(row.size_mb)].filter(Boolean).join(' · ')
                            })
                          ]
                        }),
                        row.runtime === 'strata' ? jsx('button', {
                          type: 'button',
                          className: 'shrink-0 rounded-md border border-(--border) px-2 py-1 text-xs disabled:opacity-60',
                          title: row.missing?.join(', ') || row.id,
                          disabled: (!row.exists && row.status !== 'loaded') || row.status === 'loading' ||
                            !!busy ||
                            (row.status !== 'loaded' && currentModels(data).length > 1),
                          onClick: () => row.status === 'loaded'
                            ? void ejectModel(ctx, row)
                            : void mountModel(ctx, row.id, 'strata', data),
                          children: row.status === 'loaded' ? t(busy?.kind === 'unloading' && busy.model === row.id ? 'chip.unloading' : 'chip.eject')
                            : !row.exists ? t('strata.missing')
                            : row.status === 'loading' || busy?.model === row.id ? t('chip.loading')
                            : mountLabel
                        }) : row.exists === false && !RESIDENT.has(row.status) ? jsx('span', { children: t('preset.missing'), className: 'text-xs' }) : row.staged ? jsx('button', {
                          type: 'button',
                          className: 'shrink-0 rounded-md border border-(--border) px-2 py-1 text-xs disabled:opacity-60',
                          title: row.id,
                          disabled: !!busy || ['loading', 'unloading'].includes(row.status) || (!RESIDENT.has(row.status) && currentModels(data).length > 1),
                          onClick: () => RESIDENT.has(row.status)
                            ? void ejectModel(ctx, null, row.id)
                            : void mountModel(ctx, row.id, 'llamacpp', data),
                          children: busy?.model === row.id ? t(`chip.${busy.kind}`)
                            : RESIDENT.has(row.status) ? t('chip.eject') : mountLabel
                        }) : jsx('span', {
                          className: 'shrink-0 text-[0.625rem] text-(--ui-text-quaternary)',
                          children: `${row.size_mb ? gb(row.size_mb) : '—'} · ${
                            row.staged ? t('refresh.staged') : t('refresh.unstaged')
                          }`
                        }),
                        row.revision && row.id !== '*' ? jsx(DeletePreset, {
                          ctx, row, t, disabled: !!busy || !!data.resident?.length ||
                            Object.values(data.models || {}).some(status => ['loading', 'unloading'].includes(status))
                        }) : null
                      ]
                    },
                    `model-${row.id}-${index}`
                  )
                )
              : jsx('span', {
                  className: 'text-[0.6875rem] text-(--ui-text-quaternary)',
                  children: t('refresh.empty')
                })
          }),
          jsx('span', {
            className: 'text-[0.625rem] text-(--ui-text-quaternary)',
            children:
              typeof scan.count === 'number'
                ? t('refresh.meta', found.length, String(scan.scanned_at || '—'))
                : ''
          })
        ]
      }),
      jsx(HooksSection, { ctx, t })
    ]
  })
}

// ── plugin ───────────────────────────────────────────────────

export default {
  id: PLUGIN_ID,
  name: 'Local Eject',
  register(ctx) {
    // Persisted choice; English is the built-in default (auto + an en app).
    const stored = ctx.storage.get(LANG_KEY, 'auto')

    $lang.set(LANGS.includes(stored) ? stored : 'auto')

    const storedOverrides = ctx.storage.get(OVR_KEY, {}) || {}

    $overrides.set({
      ejectSide: storedOverrides.ejectSide === 'right' ? 'right' : 'left',
      ejectText: typeof storedOverrides.ejectText === 'string' ? storedOverrides.ejectText : '',
      idleIcon: ICONS[storedOverrides.idleIcon] ? storedOverrides.idleIcon : OVERRIDE_DEFAULTS.idleIcon,
      idleText: typeof storedOverrides.idleText === 'string' ? storedOverrides.idleText : '',
      loadedIcon: ICONS[storedOverrides.loadedIcon] ? storedOverrides.loadedIcon : OVERRIDE_DEFAULTS.loadedIcon
    })

    ctx.i18n.register(NESTED)

    ctx.register({
      area: STATUSBAR_AREAS.right,
      id: 'chip',
      order: 115,
      render: () => jsx(EjectChip, { ctx })
    })

    // Palette + keybind labels are static once registered, so re-publish them
    // whenever the language changes (our pick or the app's locale).
    let disposeStatic = null

    const publish = () => {
      const t = makeT(ctx.i18n.t)

      disposeStatic?.()
      disposeStatic = ctx.registerMany([
        {
          area: PALETTE_AREA,
          data: {
            detail: () => {
              const read = makeT(ctx.i18n.t)
              const state = queryClient.getQueryData(STATE_KEY)

              if (!state) {
                return ''
              }

              const active = activeStrata(state)
              const resident = active ? [active.name] : state.resident || []

              return resident.length
                ? read('palette.ejectDetail.loaded', shortName(resident[0]), gb(state.vram?.used_mb))
                : read('palette.ejectDetail.idle')
            },
            detailVariant: 'state',
            id: `${PLUGIN_ID}.eject`,
            keywords: ['eject', 'unload', 'vram', 'llama', 'local', 'expulsar', 'liberar', '排出', '弹出'],
            label: t('palette.eject'),
            run: () => void ejectModel(ctx)
          },
          id: 'palette-eject'
        },
        {
          area: PALETTE_AREA,
          data: {
            detail: () => {
              const read = makeT(ctx.i18n.t)
              const state = queryClient.getQueryData(STATE_KEY)

              return state ? read(state.server ? 'palette.stopDetail.up' : 'palette.stopDetail.down') : ''
            },
            detailVariant: 'state',
            id: `${PLUGIN_ID}.stop`,
            keywords: ['stop', 'server', 'llama', 'detener', 'apagar', '停止'],
            label: t('palette.stop'),
            run: () => void stopServer(ctx)
          },
          id: 'palette-stop'
        },
        {
          area: PALETTE_AREA,
          data: {
            detail: () => makeT(ctx.i18n.t)('refresh.hint'),
            detailVariant: 'state',
            id: `${PLUGIN_ID}.refresh`,
            keywords: ['refresh', 'reload', 'scan', 'modelos', 'refrescar', 'モデル', '扫描'],
            label: t('refresh.label'),
            run: () => void refreshModels(ctx)
          },
          id: 'palette-refresh'
        },
        {
          area: PALETTE_AREA,
          data: {
            detail: () => makeT(ctx.i18n.t)('gc.run'),
            detailVariant: 'state',
            id: `${PLUGIN_ID}.gc`,
            keywords: ['gc', 'clean', 'vram', 'limpiar', 'ゾンビ', '清理'],
            label: t('palette.gc'),
            run: () => void cleanVram(ctx)
          },
          id: 'palette-gc'
        },
        {
          area: KEYBINDS_AREA,
          data: {
            category: t('keybind.category'),
            defaults: ['mod+alt+e'],
            id: `${PLUGIN_ID}.eject-key`,
            label: t('keybind.eject'),
            run: () => void ejectModel(ctx)
          },
          id: 'keybind-eject'
        }
      ])
    }

    publish()
    ctx.i18n.onLocaleChange(publish)
    ctx.onDispose($lang.subscribe(publish))

    ctx.registerSettingsPage?.({
      id: 'settings',
      icon: 'zap',
      order: 120,
      render: () => jsx(PluginSettings, { ctx }),
      title: ctx.i18n.t('settings.title')
    })
  }
}
