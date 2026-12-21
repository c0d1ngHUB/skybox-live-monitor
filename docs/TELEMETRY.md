# Hardware telemetry

- CPU temperature is a direct reading. The CPU and RAM cards each show
  up to four top processes. The CPU card also shows the thread count: a
  process can use multiple threads and exceed 100% while the aggregate
  reports a fraction of total capacity.
- Each GPU card shows its live model name, utilization, temperature, power,
  VRAM used and total in GiB, and up to four top compute processes. The VRAM
  bar shows percent filled. Memory uses MiB and GiB throughout. Hover over
  process rows for the full name and source reading (RAM RSS in KiB or
  GPU VRAM in MiB).
- GPU utilization is sampled every 500 ms. VRAM, temperature, power and process
  lists update every two seconds. **SPITZE 30 s** shows the highest whole-GPU
  utilization observed in the last 30 seconds. The current percentage can
  return to idle immediately. Missing or stale samples show `--` and a UUID
  change resets the peak. The **EMBED / RERANK** tag describes the role of
  `hindsight-api` without measuring its activity.
- GPU and network histories cover two minutes and show gaps for failed or
  expired readings. Network panels auto-scale independently, using the same
  unit for the live reading and axis within each panel. Interface detection
  supports default gateway, VPN and PPP routes and checks the interface in
  local sysfs.
- The header age refers to the oldest successful CPU-process, GPU or network
  poll. Services, disk and the other system sensors have their own readings.
  Root disk capacity, used and free space come from one `statvfs` sample,
  with the filesystem reserve accounted for as in `df`.

## GPU slot assignment

The two side-by-side GPU cards use `gpuSlotUuids` in
[`main.qml`](../contents/ui/main.qml). The shipped mapping is RTX PRO 4000
Blackwell in GPU 0 and RTX 3060 Ti in GPU 1. `nvidia-smi` can renumber the GPUs
it sees when one is passed through to a VM, so matching by UUID keeps a known
GPU in its own slot. A replacement GPU can occupy a free slot, and a change
of GPU in a slot clears its graph. To adapt the mapping to another host,
use the desired GPU UUIDs from `nvidia-smi --query-gpu=uuid,name --format=csv`.

Polling and panel integration live in [`main.qml`](../contents/ui/main.qml).
Chart calculations live in [`monitor_logic.js`](../contents/code/monitor_logic.js).
