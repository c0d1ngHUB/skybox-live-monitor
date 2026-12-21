# Skybox Live Monitor

**A real-time dashboard for a portrait display on KDE Plasma 6.**

See which process is using GPU memory, catch short load spikes and check AI
usage limits without switching away from your work. Skybox combines Linux
system monitoring and optional AI service panels in one German-language widget.

<p align="center">
  <a href="screenshots/dashboard-preview.png"><img src="screenshots/dashboard-preview.png" width="500" alt="Portrait Skybox dashboard in German with AI service and quota rows, two NVIDIA GPU cards, and system and network charts"></a>
  <br>
  <em>QML preview with simulated data. Select the image for full resolution.</em>
</p>

- **Two independently tracked NVIDIA GPUs.** UUID-based slots keep a card in
  place when another GPU is passed through to a VM. Each card shows VRAM,
  temperature, power and its top compute processes.
- **See short bursts and missing data.** Half-second GPU utilization samples
  feed a rolling 30-second peak. Two-minute GPU and network charts show gaps
  when readings are unavailable.
- **Hardware and AI status at a glance.** CPU, RAM, network and disk share the
  display with optional Claude, Codex and Ollama Cloud limits, Hermes and
  Hindsight status, and a manual Qwen 4 control.

[Telemetry and GPU slots](docs/TELEMETRY.md) ·
[Optional AI integrations and data sources](docs/AI_INTEGRATIONS.md) ·
[Qwen control and recovery](docs/QWEN_CONTROL.md)

## Requirements

- KDE Plasma 6 on Linux (Wayland or X11), with the Plasma executable data
  engine (Plasma5Support) and KSysGuard QML sensors
- Python 3, Linux `/proc` and `/sys`, `ip` (iproute2), and standard shell utilities
- `nvidia-smi` and an NVIDIA GPU for GPU metrics. The other hardware panels work independently.

## Install or upgrade

Run from the repository root. For a first install:

```bash
kpackagetool6 --type Plasma/Applet --install .
```

Add **Skybox Vertical System Dashboard** from Plasma’s *Add Widgets* dialog.
For an existing installation:

```bash
kpackagetool6 --type Plasma/Applet --upgrade .
```

If Plasma still shows the old version, remove and re-add the widget. If needed,
save your desktop work and run `systemctl --user restart plasma-plasmashell.service`.
A widget upgrade leaves the optional Qwen scripts in `~/.local/bin` in place.
See the [Qwen setup guide](docs/QWEN_CONTROL.md) for runtime prerequisites.

## Privacy and optional integrations

Hardware telemetry uses local probes. Skybox sends no analytics. If local
credentials are available, the Claude and Codex rows automatically send
authenticated requests to their providers’ usage endpoints. They never refresh or write those
tokens. The other widget integrations use local files, loopback services or
user systemd units. Missing sources show an unavailable or error state.
The [AI integration guide](docs/AI_INTEGRATIONS.md) lists the sources,
credential paths and network behavior.

## Tests

Run from the repository root with pytest installed, for example in a local
virtual environment. Pytest is the main regression suite. The additional
checks use Node.js and Qt 6’s QML linter.

```bash
python3 -m pytest -q
node --check contents/code/monitor_logic.js
qmllint contents/ui/main.qml contents/ui/QwenControl.qml
```

Tests use fixtures and mocks for external data. QML integration tests need
the Plasma 6 QML modules, which CI installs. Outside Plasma’s import
environment, `qmllint` may report unresolved types. Check the installed
widget in Plasma for desktop rendering and layout.

## License

[MIT](LICENSE)
