# Optional AI integrations

The hardware panels work independently of the **KI-DIENSTE** block. Missing
or stale readings appear as unavailable. Service states are translated into
German for display while helper values remain English. Service cards revert
to unknown on a helper failure or after 60 seconds without a completed poll.
The gateway shows offline only when its unit is confirmed inactive or failed.

## Usage limits

Claude and Codex update every two minutes. Their rows show the percentage
used and local reset times. Bars turn yellow at 75% and red at 90%. Claude’s
reported severity can raise the warning level, and Codex turns red if the
provider marks a limit as reached.

| Row | Data source |
| --- | --- |
| **CLAUDE** | [`claude_usage.py`](../contents/code/claude_usage.py) calls `GET https://api.anthropic.com/api/oauth/usage` with the Claude Code OAuth access token from `~/.claude/.credentials.json`. It can read `~/.claude.json` for the plan label. The tooltip includes per-model weekly limits, weekly share by surface and extra usage. |
| **CODEX · LOKAL** | [`codex_usage.py`](../contents/code/codex_usage.py) calls `GET https://chatgpt.com/backend-api/wham/usage`, the endpoint behind Codex’s `/status`, with the access token from `$CODEX_HOME/auth.json` (default `~/.codex/auth.json`). The API supplies the plan and the window durations determine where each limit appears. Hover for full reset dates, extra limits, credits and banked resets. |
| **CODEX · POOL** | Uses the same endpoint with a Hermes credential-pool token instead of the local Codex login. The widget passes its `poolEntry` to the helper as `--hermes-pool-entry ID`. The helper looks up that entry by ID in `$HERMES_HOME/auth.json` (default `~/.hermes/auth.json`). Set `poolEntry` in `main.qml` to match your pool account. |
| **OLLAMA CLOUD** | [`ollama_cloud_usage.py`](../contents/code/ollama_cloud_usage.py) reads session and weekly quota from `$HERMES_HOME/state/ollama_quota_watch.json` (default `~/.hermes/state/ollama_quota_watch.json`). The separate quota watcher updates it every 30 minutes. Missing readings, readings older than 75 minutes and windows that reset since the sample show `--`. The widget performs no API calls or writes for this row and needs no credentials for it. |

The Claude and Codex usage endpoints are undocumented. The helpers make
read-only usage requests with existing tokens and perform no model calls.
They neither refresh tokens nor write credential files. Refreshing can rotate
credentials used by the login client. An expired token shows
`Token abgelaufen` until the corresponding client or pool refreshes it.
Codex account emails and account IDs from the provider response are omitted
from the widget payload.

## Hermes and Hindsight

- [`hermes_max_think.py`](../contents/code/hermes_max_think.py) reads local
  SQLite history under `~/.hermes` across the default and named profiles.
  The longest completed run excludes assistant tool-call preambles and
  unfinished turns. An unreadable profile makes a partial maximum display
  `≥`, and wholly unavailable timing appears as `--`. The standalone helper
  accepts `--root` and `--db`.
- [`ai_services_status.py`](../contents/code/ai_services_status.py) checks the
  user unit `hermes-gateway.service` and the fixed Hindsight endpoint
  `http://127.0.0.1:9177/health`.
- The Hindsight card counts running and queued consolidation jobs every
  15 seconds using one read-only PostgreSQL snapshot across all banks.
  Install [`hindsight_db.py`](../contents/code/hindsight_db.py) alongside
  `ai_services_status.py`. It uses local pg0 instance
  `hindsight-embed-hermes` and its `psql` or the one on PATH. Missing pg0
  configuration or query failure shows **KEINE DATEN**. Overrides include
  `PG0_HOME`, `HINDSIGHT_PG0_INSTANCE`, `HINDSIGHT_DB_SCHEMA` and `SKYBOX_PSQL`.
- The standalone [`hindsight_observation_health.py`](../contents/code/hindsight_observation_health.py)
  CLI reads paginated memory and scope data without invoking a model. It uses
  `HINDSIGHT_API_URL` (default `http://127.0.0.1:9177`) and
  `HINDSIGHT_HEALTH_BANK` (default `hermes`). A URL override can send HTTP
  requests to a remote host. Review the migration timestamp and baselines
  before using another bank. The service status helper keeps its fixed
  loopback health endpoint.

Pass widget environment overrides to the Plasma shell process. A variable
set only in a terminal applies to helpers run from that terminal.

### Hindsight answer quality

**HINDSIGHT QUALITÄT** shows the latest successful answer-quality benchmark and
its local date and time. **RICHTIG** counts fully correct final answers,
**BELEGE** counts cases where the required evidence reached the answer context,
**VERALTET** counts outdated states presented as current (lower is better),
and **ENTHALTUNG** counts correct “not stored” responses for knowledge absent
from the bank.
An earlier baseline with the same suite version enables ▲/▼ comparisons,
with green for an improvement and yellow for a decline. The tooltip includes
the baseline, paired per-case comparison and generation noise.

The benchmark runs separately. The read-only
[`hindsight_answer_quality.py`](../contents/code/hindsight_answer_quality.py)
helper polls the summary every five minutes without network access. The
producer writes `$XDG_STATE_HOME/skybox-live-monitor/hindsight-answer-quality.json`
(default `~/.local/state/skybox-live-monitor/hindsight-answer-quality.json`).
Use schema `skybox.hindsight-answer-quality.v1` with `suite`, `run` and
`metrics` containing `num` and `den` for `correct`, `evidence`,
`stale_as_current` and `abstain_ok`. Optional fields are `baseline`,
`paired`, `noise` and `last_attempt`. Publish by writing a temporary file
in the same directory and renaming it atomically. Keep test questions out
of the summary and repository.

A missing file displays **NOCH NICHT GEMESSEN** and an invalid file displays
**KEINE DATEN**. A newer failed run shows **FEHLER** with its time while the
last good values stay visible.
