# Manual Qwen 4 control

The KI-DIENSTE (AI services) header contains one state-dependent start/stop button:
`○ QWEN 4 STARTEN` (off), `● QWEN 4 STOPPEN` (running or sleeping), `◐ QWEN 4 STARTET …` /
`◐ QWEN 4 STOPPT …` (switching, disabled), `▲ QWEN 4 FEHLER · …` (last action failed),
`✕ QWEN 4 FEHLT` (backend not installed), `? QWEN 4 UNBEKANNT` (state unreadable, disabled).
The symbol is the same state vocabulary as the service rows.

## Runtime

- `contents/ui/QwenControl.qml` owns the button and independent 3-second status polling.
- `contents/code/qwen_control.py` reads `qwen4-strata.service` and invokes only
  `~/.local/bin/qwen4-start` / `qwen4-stop`.
- The engine is Qwen 4 (Strata, Docker) on `http://127.0.0.1:11443`. A server whose model
  is unloaded is still ON: `loaded: false` only means the idle-unload released the VRAM,
  and the next request loads the model again.
- States: `running` (unit active, container running, model loaded or unknown),
  `sleeping` (unit active, container running, `/health` reports `loaded: false`),
  `stopped` (unit inactive), `starting` / `stopping` (systemd transition), `failed`
  (unit failed, or the unit is active while its container is not running), `unavailable`
  (unit not installed), `unknown` (systemctl or Docker state unreadable). `sleeping`
  counts as ON everywhere; Stop stays available in `sleeping` and in `failed`.
- Actions disable the button, use a per-user process lock and return verified service
  state. An active unit also requires a confirmed running `qwen4-strata` container;
  Docker query failures produce UNKNOWN. Unique executable-source request IDs discard
  disconnected/stale completions before buffer mutation.
- Stopping interrupts Qwen requests and frees the Blackwell. It never stops other
  holders of the GPU and never changes boot settings or model configuration. The
  persistent `qwen38-gateway.service` is not touched: it stays active when Qwen 4 is OFF
  and when it is ON.

## Strata runtime (Qwen 4)

- `~/.config/systemd/user/qwen4-strata.service` is a systemd user unit with
  `Type=oneshot` + `RemainAfterExit=yes`, on-demand only (no boot autostart). `active`
  (exited) means ON, `inactive` means OFF, `failed` means a failed start.
- Its `ExecStart` is the wrapper `~/.local/bin/qwen4-strata`, which runs the Strata
  image as container `qwen4-strata` on port `11443` with the `qwen4-strata-data`
  volume, the API key file `/home/m3kky/.config/qwen4-strata/api_key` and the settings
  family `qwen4-35b-a3b`, build `Balanced`, context 131072. `ExecStop` stops the
  container and `ExecStopPost` removes it.
- `qwen4-start` starts the unit and waits until `GET http://127.0.0.1:11443/health`
  answers. Exit codes: `0` ready, `1` not ready or refused, `64` usage.
- `qwen4-stop` stops the unit and verifies that the container is gone. Exit codes:
  `0` settled, `64` usage, `75` unresolved cleanup.
- Before starting, the wrapper requires at least 22000 MiB free VRAM on the RTX PRO
  4000 Blackwell (`QWEN4_REQUIRED_FREE_MIB`). Below that it refuses, names the holder
  from `nvidia-smi` and stops nothing. Qwen 3.8 (`qwen38`), the coder profile's
  Inkling 2 engine and games share the same card, so none of them can run at the same
  time as a loaded Qwen 4.
- The model is unloaded after 600 s without requests (`idle-unload=600`). The server
  and its container stay up; the next request reloads the model.
- The helper reads only `model` and `loaded` from `/health`. The endpoint needs no
  authentication and returns JSON such as
  `{"status": "ok", "max_context": 131072, "model": "qwen4-35b-a3b-balanced",
  "family": "qwen4", "images": false, "api_key": true, "image_generation": false,
  "loaded": false, "service": "strata"}`. Reading `/health` neither loads the model
  nor keeps it loaded.
- A `loaded` value that is exactly the boolean `false` produces `sleeping` with the
  tooltip `Qwen ist eingeschaltet und entladen (Leerlauf); die nächste Anfrage lädt
  das Modell.` Any other value, including `0`, `"false"` or a missing field, keeps
  `running`. If `/health` is unreachable while the unit and container are up, the
  state stays `running` and the tooltip says `Qwen-Dienst ist aktiv; Modell-API noch
  nicht erreichbar.`

## Pinned model

The button controls exactly one build: family `qwen4-35b-a3b`, build `Balanced`, served
model ID `qwen4-35b-a3b-balanced` (label `Qwen 4 35B A3B · Strata Balanced`). The
wrapper `~/.local/bin/qwen4-strata` pins family and build through
`QWEN4_FAMILY` / `QWEN4_MODEL`.

- **Where it is enforced:** `PINNED_MODEL_ID` / `PINNED_MODEL_LABEL` in
  `qwen_control.py` mirror the wrapper settings.
- **What the button shows:** every tooltip names the model
  (`Modell: Qwen 4 35B A3B · Strata Balanced (qwen4-35b-a3b-balanced)`). While the
  engine is up, the helper compares `/health.model` with the pin and appends
  `✓ bestätigt`; a different non-empty string replaces the line with
  `⚠ Abweichung: Engine meldet <served>, festgelegt ist <ID>`. A mismatch never
  changes the state, so the button can still stop whatever is running; a missing,
  empty or non-string `model` stays silent (unknown is not drift), and so does an
  unreachable API.
- **Changing the model later** means updating the wrapper's family/build, the
  `PINNED_MODEL_*` constants and this section together.

## Failure recovery

The detached container can exit while the oneshot unit remains `active/exited`. The
status helper therefore checks the exact `qwen4-strata` container through
`docker container ls` before displaying ON. An unloaded model still means ON; an
unreadable Docker state is UNKNOWN. The Plasma user needs access to the same Docker
daemon used by the start wrapper.

The wrapper removes a leftover container before every start and fails fast when the
container exits during startup. `ExecStopPost=docker rm -f qwen4-strata` also cleans
up a failed or forcibly interrupted `ExecStart`, for which systemd skips `ExecStop`.
The start script resets an active unit whose container is not reported running
before retrying; the status helper treats an unreadable Docker state as UNKNOWN
instead of absent.

### Whole-start rollback and controller timeouts

`qwen4-start` has no rollback of its own. When `systemctl --user start` fails it
prints the unit status and returns `1`. A failed `ExecStart` makes systemd run the
unit's `ExecStopPost` (`docker rm -f qwen4-strata`) and leaves the unit `failed`,
which the button reports as a failed start (measured on this host's systemd 257
with a throwaway oneshot unit). The next start removes a leftover container first
(wrapper) and resets an active unit whose container is gone (`qwen4-start`). If
only the readiness wait of `qwen4-start` runs out while the unit is active, the
button still reads ON only with a confirmed running container, and Stop stays
available. There is no local Hindsight backend to restore. Exit 75 is reserved for
`qwen4-stop`'s unresolved cleanup; the start script itself does not use it.

The controller owns an isolated process group for each action. On timeout it
terminates the group, runs the existing stop handoff under the same user lock,
and verifies unit/job/container state before permitting another action. A
durable recovery marker prevents a later helper instance from bypassing
unfinished cleanup; status polling only reads that marker. A retry first
reconciles the previous action before dispatching the requested operation.
Recovery always runs plain `qwen4-stop`; a `restore_hindsight` field left in a
marker by an older version is ignored, and `qwen4-stop` rejects arguments
(exit 64). `qwen4-stop` prints the resulting unit state and depends on no gateway,
so recovery also works after a start that failed early.
`qwen4-stop` reserves exit 75 for an unresolved cleanup; the controller retains
its barrier for that result even when the script returned before the timeout.

If a controller itself is forcibly terminated before it can prove that its
process group ended, the marker deliberately refuses automatic recovery. In
that case the tooltip requests manual recovery: verify the old control
processes are gone, settle `qwen4-strata.service` and its pending jobs, confirm
container absence, then remove
`$XDG_RUNTIME_DIR/skybox-qwen-control.recovery.json` (fallback:
`~/.cache/skybox-live-monitor/skybox-qwen-control.recovery.json`). Never remove
that marker merely to bypass an unresolved operation.

The button consumes the installed `~/.local/bin/qwen4-start` / `qwen4-stop`
scripts and the installed `qwen4-strata.service`; this repository does not
version a Qwen 4 copy under `runtime/`. Back up the installed scripts before
replacing them. Changing or re-installing them does not start a model or change
boot settings.

## Qwen 3.8 (legacy)

Qwen 3.8 remains installed but dormant; the button no longer reads, starts or stops
it. The former manual path drove `qwen38-ninfer.service` (`Type=oneshot` +
`RemainAfterExit=yes`, disabled at boot), which ran the NInfer Docker server
`qwen38-ninfer` on `http://127.0.0.1:11437`. Its `/props.is_sleeping == true` meant
ON because the reserved session still existed, and a suspended engine had released
about 23 GiB. Control went through `~/.local/bin/qwen38-start` / `qwen38-stop`; the
changed scripts are versioned at `runtime/qwen38-start` and `runtime/qwen38-stop`.
The wrapper `~/.local/bin/qwen38-ninfer` (`MODEL=`) and the unit's
`ConditionPathExists=` pinned the single artifact
`Qwen3.8-27B-Uncensored-HauhauCS-Aggressive-DFlash2-ninfer-v3.ninfer`
(model ID `qwen3.8-27b`, label `HauhauCS Aggressive · NInfer v3`), and the helper
compared `/props.model_path` with that pin.

The failure-recovery rules of that engine still hold for its scripts: the wrapper
removes its container when startup fails or receives a termination signal,
`ExecStopPost=docker rm -f qwen38-ninfer` cleans up a failed `ExecStart`, and the
start script resets a confirmed stale active unit before retrying. `qwen38-stop`
prints the gateway state, warns when it is not active, and reserves exit 75 for an
unresolved cleanup. The versioned Qwen 3.8 runtime scripts are still covered by the
repo tests, but no widget path invokes them any more.

## Verified delivery (button, 2026-10-10, historical)

- 205 pytest cases passed without skips on the deployment host; the suite includes a no-Nimble start/check/probe regression.
- A real updated-button cycle verified that Nimble stayed inactive and its `ActiveEnterTimestamp` did not change.
- Node syntax, shell syntax and git whitespace checks passed.
- Installed runtime contents match source; Plasma is active.
- Real Qt Quick Test clicks on the installed component completed both start and stop successfully; actual units, Qwen listener, model API and Hindsight's Ollama API were read back.
- Live screenshots verified both labels without clipping or overlap.
- The initial ON/OFF state of the final continuous test was restored. Other pre-existing local source changes were preserved.

## Durable rollback snapshots

Engine switch (2026-10-12): `~/.hermes/backups/ninfer-switch-<TS>/` — latest
timestamp pointer in `~/.hermes/backups/ninfer-switch-LATEST.path`. Contains
the pre-switch unit files, drop-ins, wrappers, `qwen_control.py` (repo +
installed) and source/installed tarballs, hash-verified via its `SHA256SUMS`.

Button delivery (2026-10-10): `~/.hermes/backups/skybox-qwen-button-20261010-083244-verified/`

- `source-before.tar.gz`: source working-tree snapshot, including first-version feature tests.
- `installed-before.tar.gz`: installed widget before deployment.
- `qwen38-stop.before`: exact stop script before the readiness change.
- `qwen38-stop.before-no-nimble`: stop script with readiness retries, before removing the obsolete Nimble path.

Archive entries and stop-script backup were hash-verified. Prefer a targeted runtime rollback from the installed-widget snapshot; do not overwrite the entire dirty source tree blindly.
