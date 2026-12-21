# Manual Qwen 4 control

The **KI-DIENSTE** header can start or stop a local Qwen 4 Basalt service.
Stopping it interrupts active Qwen requests and releases its GPU allocation.
The shipped scripts act on the Qwen 4 unit only. They leave the gateway,
other GPU workloads and boot settings alone.

## Setup and upgrades

The button requires an existing `qwen4-basalt.service` in the same systemd
user session as Plasma. The applet ships the
[start script](../runtime/qwen4-start) and [stop script](../runtime/qwen4-stop).
Provision the unit and model separately. GPU selection, available VRAM and
model storage depend on that service setup.

Back up any existing scripts before replacing them. Once the service is
configured, install the executable scripts from the repository root:

```bash
install -d "$HOME/.local/bin"
install -m 0755 runtime/qwen4-start runtime/qwen4-stop "$HOME/.local/bin/"
```

A widget upgrade alone leaves the installed scripts in place. Script
installation does not start or enable the service. When rolling back,
restore compatible copies of the widget, scripts and unit as needed.
Settle any running action and pending unit job before replacing runtime files.
Do not use the legacy Qwen 3.8 scripts as replacements for the Basalt scripts.

## Status and readiness

[QwenControl.qml](../contents/ui/QwenControl.qml) polls independently every
three seconds when idle. [qwen_control.py](../contents/code/qwen_control.py)
reads the user unit and polls `http://127.0.0.1:11444/health` for an active
unit. The loopback health request bypasses proxies, uses no credentials and
leaves the model’s load state alone. The button discards results from
disconnected requests.

| Observation | Button state |
| --- | --- |
| Active unit, `loading: true` | Loading. Stop is available once the current action ends. |
| Active unit, `loaded: false`, with no active loading flag | Sleeping. The server is on and the next inference request loads the model. |
| Other active unit | Running. If the health endpoint is unreachable, the tooltip reports that the model API is not yet reachable. |
| Inactive or failed unit | Stopped or failed, respectively. A failed unit can be retried. |
| Activating or deactivating unit | Switching, with the button disabled. |
| Unit unavailable or state unreadable | Missing or unknown, with the button disabled. |

The expected model is **Qwen 4 35B A3B · Abliterated SC117 · Basalt NVFP4**
(`qwen4-sc117-basalt`). The tooltip confirms a matching `/health.model` or
warns about a different nonempty ID. A mismatch leaves Stop available for
an active unit. If the API or model ID is absent, the tooltip lists the
expected model without confirmation.

- `qwen4-start` starts the unit, then waits up to 600 seconds while it is
  active for HTTP 200 with `service: "basalt"`, `model: "qwen4-sc117-basalt"`,
  `status: "ok"` and `loading: false`. Readiness timeout returns exit 1.
  A failed start command propagates its exit status. If the readiness check
  fails with the unit still active, the script leaves it active so the
  button can still stop it.
- `qwen4-stop` stops the unit and verifies `ActiveState=inactive` and
  `MainPID=0`. It returns exit 75 if the stop fails or the resulting state
  cannot be verified. Both scripts reject arguments with exit 64.

## Failure recovery

The controller serializes actions with a per-user lock and starts each
script in its own process group. If an action exceeds 900 seconds, it
terminates the group and runs the stop script under the same lock.
Recovery checks the unit is inactive or failed, with no pending job or
main process. A recovery stop has a 180-second timeout.

A recovery marker blocks further actions until cleanup can be verified.
Polling only reads the marker. Retrying first reconciles the previous
action, including when a stop returned exit 75. Recovery invokes plain
`qwen4-stop` and ignores the legacy `restore_hindsight` marker field.

If the controller was killed before it could verify process-group exit,
automatic recovery is blocked. Verify the old control processes have
exited, settle the Basalt unit and its pending jobs, and confirm its main
process is gone before removing
`$XDG_RUNTIME_DIR/skybox-qwen-control.recovery.json` (fallback
`~/.cache/skybox-live-monitor/skybox-qwen-control.recovery.json`).
Keep the marker in place while the previous action is unresolved.

## Qwen 3.8 (historical)

Before Qwen 4, the manual button drove `qwen38-ninfer.service` (`Type=oneshot` +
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

The wrapper removed its container on startup failure or termination.
`ExecStopPost=docker rm -f qwen38-ninfer` cleaned up a failed `ExecStart`,
and the start script reset a confirmed stale active unit before retrying.
`qwen38-stop` reported the gateway state, warned if it was inactive and
reserved exit 75 for unresolved cleanup. The legacy scripts remain covered
by repository tests.
