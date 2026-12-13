# Skybox Live Monitor

![Skybox Live Monitor](screenshots/dashboard-preview.jpg)

A compact, vertical real-time system dashboard for **KDE Plasma 6**. It is designed for a dedicated status display and shows CPU, GPU, VRAM, RAM, network throughput, disk space, and the most relevant active processes.

All visible labels are German (KI-DIENSTE, GPU-AUSLASTUNG, NETZWERK, DATENTRÄGER, HOST, KEINE DATEN, …);
the canonical service states exchanged with the helpers (`OPERATIONAL`, `DEGRADED`, `OFFLINE`,
`NOT_CONFIGURED`) stay English in `monitor_logic.js` and are translated only at the display edge.
Memory figures use one unit family everywhere (GiB / MiB).

## Highlights

- CPU temperature display (like GPU card — no percentage, no progress bar)
- CPU and RAM cards label their thread count, so a per-process 52% next to an
  aggregate 4% CPU reading is unambiguous
- Independent telemetry for NVIDIA GPU 0 and GPU 1: utilization, temperature,
  VRAM, power and per-GPU compute processes (up to four largest consumers). The
  two GPU cards share the full dashboard width in one row, with the live GPU model name and
  VRAM as `used / total GiB` always visible (the bar still shows percent filled;
  hover for exact MiB). CPU and RAM share the row below
- GPU cards are assigned by nvidia-smi UUID (`gpuSlotUuids` in `main.qml`:
  GPU 0 = RTX PRO 4000 Blackwell, GPU 1 = RTX 3060 Ti), not by index. nvidia-smi
  renumbers the GPUs it can see, so while the Blackwell is passed through to a VM
  its card stays empty instead of showing the 3060 Ti. An unknown GPU (e.g. a
  replaced card) takes a free slot; a different GPU entering a slot clears its graph
- Compact CPU and RAM process summaries (up to four largest consumers)
- Narrow cards show compact MiB/GiB memory figures so process names remain readable;
  hover a row for the full process name or the source reading (RAM: unrounded
  RSS in KiB; GPU: unrounded VRAM in MiB)
- GPU utilization is sampled every 500 ms via a lightweight `nvidia-smi` query;
  VRAM, temperature, power and process lists remain on their two-second cadence.
  Each GPU card shows **SPITZE 30 s** (rolling 30-second peak), the highest observed whole-GPU utilization
  in the rolling window, without holding the current percentage above idle.
  Missing/stale samples show `--`, and GPU UUID changes reset the window.
  The `hindsight-api` process carries the descriptive **EMBED / RERANK** role
  label (not an activity indicator or process-specific utilization measurement).
- Two-minute multi-GPU and network history charts, with one shared unit per
  network panel so axis and live value always agree; the panels use independent
  auto-scales, called out above the charts
- Header shows the age of the oldest successful CPU-process, GPU, or network
  poll (not the separately polled services, disk, or other system sensors)
- Disk usage in `df` semantics, including the filesystem reserve
- NVIDIA VRAM telemetry via `nvidia-smi`
- Claude plan usage row (**CLAUDE MAX**) in the KI-DIENSTE block: 5-hour session and
  weekly limit in percent with bar and local reset time, the same numbers as the
  "Plan usage limits" page on claude.ai. Polled every 2 min; yellow from 75 %, red
  from 90 % or when the API reports a non-normal severity. The tooltip adds the
  per-model weekly limits, the weekly share per surface and the extra-usage state.
- Codex plan usage row (**CODEX PLUS**, the plan comes from the API) directly under
  the Claude row, in the same form: 5-hour session and weekly limit of the ChatGPT
  account that Codex is logged in with, the numbers Codex shows in `/status`.
  Windows are placed by their published length, not their position. Polled every
  2 min; yellow from 75 %, red from 90 % or when the API reports the limit as
  reached. The tooltip adds window lengths, full reset dates, extra limits
  (code review, model-specific), credits and banked limit resets.
- **OLLAMA CLOUD** shows the percentage used for the session and week, with
  bars and local reset times. It reads `$HERMES_HOME/state/ollama_quota_watch.json`
  (default `~/.hermes/state/ollama_quota_watch.json`), updated every 30 minutes
  by the existing quota watcher. No API request, credentials, or writes from
  the widget. Missing readings, readings older than 75 minutes and windows
  that have reset since the last sample show `--`.
- The last **CODEX** row shows Marion's account from the Hermes credential pool.
  The widget never refreshes the pool token and shows `Token abgelaufen` when
  it is expired.
- Longest completed Hermes run across the default and named profiles;
  assistant tool-call preambles and unfinished turns do not count as completion
  One unreadable profile does not discard other readings: a partial maximum is
  marked `≥` with a tooltip, and wholly unavailable timing appears as `--`.
- GPU and network history show gaps when readings fail or expire; unavailable
  network readings are labelled rather than repeated as new measurements
- Default-route interface detection supports gateway, VPN and PPP routes and
  validates the interface against local sysfs
- Service cards return to UNKNOWN on helper failures or after 60 seconds without
  a completed service poll; root disk capacity comes exclusively from the same
  statvfs reading as its used/free values
- The Hindsight status card shows running and queued consolidation **jobs**, not
  fact counts. Every 15 seconds it reads all banks in one read-only PostgreSQL
  snapshot. Missing pg0 configuration or a failed query shows **KEINE DATEN**,
  never zero jobs. Install `hindsight_db.py` alongside `ai_services_status.py`.
  The helper uses the local pg0 instance `hindsight-embed-hermes` on loopback
  and its `psql` or the one on PATH. Overrides: `PG0_HOME`, `HINDSIGHT_PG0_INSTANCE`,
  `HINDSIGHT_DB_SCHEMA`, `SKYBOX_PSQL`.
- **HINDSIGHT QUALITÄT** shows the latest answer-quality benchmark of the Hindsight
  bank, e.g. `RICHTIG 38/52 · BELEGE 41/52 · VERALTET 4/20 · ENTHALTUNG 7/8` and
  the local date/time of the last successful check. RICHTIG counts fully correct
  final answers, BELEGE cases whose required evidence reached the answer context,
  VERALTET answers that presented an outdated state as current (lower is better),
  ENTHALTUNG correct "not stored" answers to questions without stored knowledge.
  Against an earlier baseline of the same suite version each value gets ▲/▼ and is
  green when better, yellow when worse; the tooltip adds the baseline values, the
  paired per-case comparison and the generation noise. The benchmark runs outside
  the widget; the row only reads its summary every 5 minutes with the local,
  read-only helper `hindsight_answer_quality.py` (no network). The producer writes
  `$XDG_STATE_HOME/skybox-live-monitor/hindsight-answer-quality.json` (default
  `~/.local/state/…`, schema `skybox.hindsight-answer-quality.v1`: `suite`, `run`,
  `metrics` with `num`/`den` for `correct`, `evidence`, `stale_as_current`,
  `abstain_ok`, optional `baseline`, `paired`, `noise`, `last_attempt`); write it
  atomically (temporary file in the same directory, then rename), because a partly
  written file reads as invalid. Arrows need an earlier baseline run. Without a
  file the row shows **NOCH NICHT GEMESSEN**, an invalid file shows **KEINE DATEN**,
  and a newer failed run shows **FEHLER** with its time while the last good
  values stay visible. Test questions never belong in this file or the repo.
  The standalone `hindsight_observation_health.py` CLI and separate job-status
  display are unaffected.
- Manual **Qwen 4 start/stop button** in the KI-DIENSTE (AI services) header. It reads the
  real Qwen 4 Abliterated SC117 Basalt unit `qwen4-basalt.service` (not the always-on gateway), treats a
  server with an unloaded model (`/health` `loaded: false`) as still ON, and calls the
  existing `~/.local/bin/qwen4-start` / `qwen4-stop` scripts for the Blackwell GPU
  handoff. After a start error an active but still loading model can be stopped.
  The button is disabled while switching or when status is unknown; failures
  are visible on the button and explained in its tooltip. Stopping interrupts Qwen
  requests and frees the GPU; the persistent gateway and every other GPU holder stay
  untouched, and no boot setting is changed.
- Gateway query failures appear as UNKNOWN; OFFLINE requires a confirmed inactive
  or failed gateway state.
- No analytics uploads; local system probes and Hindsight HTTP health queries

## Requirements

- KDE Plasma 6 (Wayland or X11), including the Plasma executable data engine
- Python 3 for bundled helpers; Linux `/proc` and `/sys`, `ip`, and standard shell utilities
- NVIDIA GPU and `nvidia-smi` for GPU/VRAM metrics (other panels still work without it)

## Install

```bash
kpackagetool6 --type Plasma/Applet --install .
```

To update an existing installation:

```bash
kpackagetool6 --type Plasma/Applet --upgrade .
```

Then add **Skybox Vertical System Dashboard** from Plasma's *Add Widgets* dialog.

The optional Qwen button uses installed user scripts. Their versioned start/stop
sources are in `runtime/`; see [Qwen control](docs/QWEN_CONTROL.md) for deployment,
rollback and the stable GPU UUID configuration. A widget upgrade alone does not
update scripts under `~/.local/bin`.

After upgrading, remove and re-add the widget if Plasma still uses the old code. If necessary, restart the shell from the user session:

```bash
systemctl --user restart plasma-plasmashell.service
```

This briefly restarts the desktop shell; save ongoing desktop work first. No global cache deletion is required for installation.

## Optional AI panels and data sources

The hardware panels work independently of the AI integrations. Missing tools or endpoints appear as unavailable/error states; a failed credential query must not be interpreted as a real zero count.

| Helper | Data source / configuration |
|---|---|
| [hermes_max_think.py](contents/code/hermes_max_think.py) | Local SQLite history under `~/.hermes`, including named profiles; standalone `--root` / `--db` overrides |
| [ai_services_status.py](contents/code/ai_services_status.py) | User unit `hermes-gateway.service`, and fixed `http://127.0.0.1:9177/health` |
| [claude_usage.py](contents/code/claude_usage.py) | Read-only `GET https://api.anthropic.com/api/oauth/usage` (undocumented) with the Claude Code OAuth access token from `~/.claude/.credentials.json`. The token is never refreshed (that would rotate the refresh token and log out Claude Code); an expired token shows `Token abgelaufen` until Claude Code refreshes it. No model call, no usage cost |
| [codex_usage.py](contents/code/codex_usage.py) | Read-only `GET https://chatgpt.com/backend-api/wham/usage` (undocumented; the endpoint behind Codex' `/status` limits) with the ChatGPT access token from `$CODEX_HOME/auth.json` (default `~/.codex/auth.json`). The token is never refreshed and the file is never written (a refresh rotates the refresh token and would log out Codex); an expired token shows `Token abgelaufen` until Codex refreshes it. With `--hermes-pool-entry ID` the token instead comes from that entry (matched by id) of the Hermes credential pool in `$HERMES_HOME/auth.json` (default `~/.hermes/auth.json`), read the same way: never refreshed, never written. Account e-mail and IDs from the response are not passed to the widget. No model call, no usage cost |
| [hindsight_observation_health.py](contents/code/hindsight_observation_health.py) | `HINDSIGHT_API_URL` (default `http://127.0.0.1:9177`) and `HINDSIGHT_HEALTH_BANK` (default `hermes`) |

Environment overrides must be visible to the Plasma shell process, not just a terminal running a helper. `HINDSIGHT_API_URL` affects observation health only; the service status helper retains its fixed loopback endpoint. Overriding the API URL can cause remote HTTP requests. The observation helper reads paginated memory and scope data without invoking an LLM, and its migration timestamp/baselines are specific to the original `hermes` bank; reassess them for another installation.

The widget needs no embedded API key. Keep local services and their access policies under your own control.

QML polling and panel integration live in [contents/ui/main.qml](contents/ui/main.qml); reusable chart calculations live in [monitor_logic.js](contents/code/monitor_logic.js).

## Tests

Install pytest in a project-local environment if it is unavailable. The helper tests use local fixtures/mocks; they do not prove that a widget renders correctly in your desktop session.

```bash
python3 -m pytest -q
node --check contents/code/monitor_logic.js
qmllint contents/ui/main.qml contents/ui/QwenControl.qml
```

The Python regression suite is the main test suite and covers GPU telemetry error contracts, process parsing, and QML integration. `qmllint` may report unresolved Plasma types when run outside Plasma's import environment; run the widget inside Plasma as the final integration check.

## License

MIT. See [LICENSE](LICENSE).
