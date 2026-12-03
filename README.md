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
  fact counts, over every bank, every 15 seconds. They are counted in ONE SQL
  statement against Hindsight's local Postgres (one MVCC snapshot), so a job
  changing status during the poll is counted exactly once and no two banks are
  read at different moments. A failed read shows **KEINE DATEN**, not zero jobs.
- Hindsight observation health: the card reports the quality signals that
  survive a bank rebuild — **MERGE** (share of observations that merged more than
  one raw fact; higher is better, because consolidation that never merges only
  copies raw facts), **BACKLOG** (raw facts that no observation references and that
  carry no `consolidated_at`; must stay 0 — the remaining unreferenced-but-processed
  facts are an upstream bookkeeping artifact), **SCOPE n Δ d** (distinct observation
  scopes and their trend — `observation_scopes` comes from the source fact's tags
  and consolidation only merges inside one scope), **DRIFT n** (scopes whose tag set
  only wraps an existing one: a tag permutation that splits a pool which already
  existed) and **LAG** (how far the newest observation trails the newest raw fact).
  **UNTAG p%** is the share of observations sitting in the single untagged catch-all
  scope, so the scope count is never read without the concentration behind it.
  Thresholds arrive in the helper payload. The color is healthy only when MERGE
  reaches its target, the backlog is 0, LAG is small and the scope count did not
  grow into tag drift between two valid polls — a rising count without new drift is
  a new topic and stays healthy; an unknown trend is muted. The tooltip adds the
  consolidation throughput of the payload's window (LAG alone stays near zero as
  long as any recent fact got consolidated), the all-time tagless/single-proof
  percentages and a deterministic sample audit of the unreferenced facts
  (`contents/code/hindsight_observation_health.py --orphan-audit` prints the sampled
  rows). The frozen pre-reset reference (1009 observations, 37.6% merges) was dropped
  in favour of a rolling merge trend of the card's own polls, which is memory only
  and restarts with the widget. Every figure is a share of the whole bank, read
  in ONE SQL statement inside a `REPEATABLE READ READ ONLY` transaction, so all
  figures belong to one committed state of the bank. The list API cannot give
  that: it trims each page to 1,000 rows and every page is a different moment.
  Without database access the row says why instead of showing figures
  (**KEIN ZUGANG ZUR HINDSIGHT-DATENBANK**, **HINDSIGHT-DATENBANK NICHT
  ERREICHBAR**, **BANK NICHT VORHANDEN**).
- Hindsight database access (`contents/code/hindsight_db.py`): both Hindsight
  helpers read the embedded pg0 instance's connection details from
  `~/.pg0/instances/hindsight-embed-hermes/instance.json` at run time
  (`HINDSIGHT_PG0_INSTANCE`, `PG0_HOME`, `HINDSIGHT_DB_SCHEMA`, `SKYBOX_PSQL`
  override). The helpers accept a plain database name (letters, digits, `_`,
  `-`, and `.`, starting with an ASCII letter, digit, or `_`), not a connection
  string or URI. They contact `127.0.0.1` only, pass the password to `psql` through
  its environment only, and run read-only sessions with a statement timeout. The
  snapshot tests (`tests/test_hindsight_db.py`) start a throwaway PostgreSQL and
  commit concurrent writes in the middle of the helpers' statement; CI sets
  `SKYBOX_REQUIRE_PG=1` so they cannot silently skip.
- Manual **Qwen 3.8 start/stop button** in the KI-DIENSTE (AI services) header. It reads the
  real Qwen server unit (not the always-on gateway), treats a sleeping model as
  still ON, and calls the existing `~/.local/bin/qwen38-start` / `qwen38-stop`
  scripts for the Blackwell GPU handoff. The button is disabled while switching
  or when status is unknown; failures are visible on the button and explained
  in its tooltip. Stopping interrupts Qwen requests and frees the GPU; Hindsight
  runs on Ollama Cloud, so no local backend is restored, started or probed.
  Boot settings and gateway configuration are not changed.
- Gateway query failures appear as UNKNOWN; OFFLINE requires a confirmed inactive
  or failed gateway state.
- No analytics uploads; Hindsight uses a local HTTP health check and local
  PostgreSQL reads for bank and queue metrics.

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
| [ai_services_status.py](contents/code/ai_services_status.py) | User unit `hermes-gateway.service`; fixed `http://127.0.0.1:9177/health` for service health; local pg0 snapshot for consolidation jobs |
| [claude_usage.py](contents/code/claude_usage.py) | Read-only `GET https://api.anthropic.com/api/oauth/usage` (undocumented) with the Claude Code OAuth access token from `~/.claude/.credentials.json`. The token is never refreshed (that would rotate the refresh token and log out Claude Code); an expired token shows `Token abgelaufen` until Claude Code refreshes it. No model call, no usage cost |
| [codex_usage.py](contents/code/codex_usage.py) | Read-only `GET https://chatgpt.com/backend-api/wham/usage` (undocumented; the endpoint behind Codex' `/status` limits) with the ChatGPT access token from `$CODEX_HOME/auth.json` (default `~/.codex/auth.json`). The token is never refreshed and the file is never written (a refresh rotates the refresh token and would log out Codex); an expired token shows `Token abgelaufen` until Codex refreshes it. With `--hermes-pool-entry ID` the token instead comes from that entry (matched by id) of the Hermes credential pool in `$HERMES_HOME/auth.json` (default `~/.hermes/auth.json`), read the same way: never refreshed, never written. Account e-mail and IDs from the response are not passed to the widget. No model call, no usage cost |
| [hindsight_observation_health.py](contents/code/hindsight_observation_health.py) | Local pg0 snapshot for bank metrics; `HINDSIGHT_HEALTH_BANK` (default `hermes`) |
| [hindsight_db.py](contents/code/hindsight_db.py) | Shared local pg0 access for both helpers: `PG0_HOME` (default `~/.pg0`), `HINDSIGHT_PG0_INSTANCE` (default `hindsight-embed-hermes`), `HINDSIGHT_DB_SCHEMA` (default `public`), `SKYBOX_PSQL` (optional executable override) |

Environment overrides must be visible to the Plasma shell process, not just a terminal running a helper. The observation helper reads the whole bank and derives its scope data from the same snapshot without invoking an LLM. Its migration timestamp and baselines are specific to the original `hermes` bank; reassess them for another installation.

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
