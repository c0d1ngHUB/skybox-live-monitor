// Pure monitor helpers shared by QML and the Node-based regression tests.

function localFilePath(url) {
    return decodeURIComponent(String(url).replace(/^file:\/\//, ""))
}

function shellQuote(value) {
    return "'" + String(value).replace(/'/g, "'\\''") + "'"
}

function historyX(index, length, width, maxSamples) {
    if (maxSamples <= 1 || width <= 0) return 0
    var visibleLength = Math.max(1, Math.min(length, maxSamples))
    var start = maxSamples - visibleLength
    return (start + index) * width / (maxSamples - 1)
}

// Null represents an actual telemetry gap, never zero load.
function telemetrySample(value, available, stampMs, nowMs, maxAgeMs) {
    if (!available || stampMs <= 0 || stampMs > nowMs || nowMs - stampMs > maxAgeMs || typeof value !== "number" || !isFinite(value)) return null
    return value
}

// One slot is one wall-clock second. Missed slots remain unknown rather than
// backfilling the latest measurement. Bound work even after days of suspension.
function appendHistory(history, value, previousMs, nowMs, maxSamples) {
    if (!isFinite(previousMs) || previousMs <= 0 || nowMs < previousMs) return [value]
    var slots = Math.floor(nowMs / 1000) - Math.floor(previousMs / 1000)
    var kept = history.slice(Math.max(0, history.length - maxSamples))
    if (slots === 0) {
        if (kept.length) kept[kept.length - 1] = value
        else kept.push(value)
        return kept
    }
    if (slots >= maxSamples) kept = []
    for (var i = 1; i < Math.min(slots, maxSamples); i++) kept.push(null)
    kept.push(value)
    return kept.slice(-maxSamples)
}

// Reject absent/partial numeric strings explicitly: Number(null) is zero and
// parseFloat("42oops") would otherwise accept a failed sensor read as 42.
function sensorNumber(value) {
    if ((typeof value !== "number" && typeof value !== "string") || String(value).trim() === "") return NaN
    var number = Number(value)
    return isFinite(number) && number >= 0 ? number : NaN
}

// Preserve original positions so separated runs are never joined across gaps.
function historySegments(data) {
    var segments = []
    var start = -1
    for (var i = 0; i <= data.length; i++) {
        var valid = i < data.length && data[i] !== null && data[i] !== undefined && isFinite(data[i])
        if (valid && start < 0) start = i
        if (!valid && start >= 0) {
            segments.push({start: start, end: i - 1})
            start = -1
        }
    }
    return segments
}

// Age of the oldest fast telemetry source. Missing readings never count as fresh.
// Disk and service health have separate, slower polling cadences.
function telemetryAgeSeconds(nowMs, cpuMs, gpuMs, networkMs) {
    var oldest = Math.min(cpuMs, gpuMs, networkMs)
    if (!isFinite(oldest) || oldest <= 0) return null
    return Math.max(0, Math.floor((nowMs - oldest) / 1000))
}

// Domains that refresh on a slow cadence carry their own staleness budget.
// The disk footer is polled every 30 s (space barely moves), so the generic
// 15 s window would flag DISK as stale between two perfectly healthy reads.
function staleAfterMsFor(metric, defaultMs) {
    if (metric === "diskPercent" || metric === "diskUsed" || metric === "diskTotal") return 90000
    return defaultMs
}

function staleDomains(nowMs, updates, staleAfterMs) {
    var domains = [
        ["cpu", "CPU", ["cpuUsage", "cpuTemperature"]],
        ["gpu0", "GPU 0", ["gpu0Telemetry"]],
        ["gpu1", "GPU 1", ["gpu1Telemetry"]],
        ["memory", "MEMORY", ["memoryPercent", "memoryUsed", "memoryTotal"]],
        ["network", "NETWORK", ["network"]],
        ["disk", "DISK", ["diskPercent", "diskUsed", "diskTotal"]],
        ["system", "SYSTEM", ["uptime", "loadAverage"]]
    ]
    var stale = []
    for (var i = 0; i < domains.length; i++) {
        var metrics = domains[i][2]
        var domainStale = false
        for (var j = 0; j < metrics.length; j++) {
            var metric = metrics[j]
            var stamp = Number(updates[metric] || 0)
            var budget = staleAfterMsFor(metric, staleAfterMs)
            if (stamp <= 0 || nowMs - stamp > budget) {
                domainStale = true
                break
            }
        }
        if (domainStale) stale.push(domains[i][1])
    }
    return stale
}

function normalizeServiceState(raw) {
    var value = String(raw || "UNKNOWN").trim().toUpperCase()
    if (value === "OPERATIONAL" || value === "RUNNING" || value === "HEALTHY" || value === "OK" || value === "IDLE") return "OPERATIONAL"
    if (value === "DEGRADED" || value === "WARN" || value === "WARNING") return "DEGRADED"
    if (value === "DOWN" || value === "ERROR" || value === "OFFLINE" || value === "DISCONNECTED") return "OFFLINE"
    // "Nothing set up yet" is not a fault: an empty credential store must not
    // raise the same alarm as a store that exists but cannot authenticate.
    if (value === "NOT_CONFIGURED") return "NOT_CONFIGURED"
    return "UNKNOWN"
}

function serviceSymbol(state) {
    if (state === "OPERATIONAL") return "●"
    if (state === "DEGRADED") return "▲"
    if (state === "OFFLINE") return "✕"
    if (state === "NOT_CONFIGURED") return "○"
    return "?"
}

function serviceTone(state) {
    if (state === "OPERATIONAL") return "cyan"
    if (state === "DEGRADED") return "warning"
    if (state === "OFFLINE") return "critical"
    return "muted"
}

function cpuProcessRates(previousByPid, samples, elapsedMs, limit) {
    if (elapsedMs <= 0) return []
    var rates = []
    for (var i = 0; i < samples.length; i++) {
        var sample = samples[i]
        var previous = previousByPid[String(sample.pid)]
        if (!previous) continue
        var deltaSeconds = Number(sample.cpuSeconds) - Number(previous.cpuSeconds)
        if (!isFinite(deltaSeconds) || deltaSeconds < 0) continue
        // percent = delta CPU-seconds / elapsed seconds * 100
        // (elapsedMs in ms → *1000 for seconds, *100 for percent → 100000)
        rates.push({
            pid: sample.pid,
            name: sample.name,
            cpu: (deltaSeconds * 100000 / elapsedMs).toFixed(1)
        })
    }
    rates.sort(function(a, b) { return parseFloat(b.cpu) - parseFloat(a.cpu) })
    return rates.slice(0, Math.max(0, limit || 0))
}

function parseNvidiaMemory(output, gpuIndex) {
    var lines = String(output || "").trim().split("\n")
    for (var i = 0; i < lines.length; i++) {
        var values = lines[i].split(",")
        if (values.length !== 3 || parseInt(values[0].trim(), 10) !== gpuIndex) continue
        var used = parseFloat(values[1])
        var total = parseFloat(values[2])
        if (!isNaN(used) && !isNaN(total)) return {usedMiB: used, totalMiB: total}
    }
    return null
}

// Network axis: pick the smallest scale ceiling (in bytes/s) so that the
// history peak fits with ~15% headroom. Ceilings grow in fixed Mbit/s steps
// (download: 50-step grid, upload: 5-step grid) and never exceed capMbit.
function networkScaleMbit(samples, stepMbit, capMbit) {
    var peakBytes = 0
    for (var i = 0; i < samples.length; i++) {
        var v = Number(samples[i]) || 0
        if (v > peakBytes) peakBytes = v
    }
    var needed = peakBytes * 8 * 1.15 // 15% headroom above peak
    var neededMbit = needed / 1000000
    var steps = Math.max(1, Math.ceil(neededMbit / stepMbit))
    return Math.min(steps * stepMbit, capMbit)
}

// One threshold decides the unit for everything the network panel prints.
// The axis label used to be derived from the chart ceiling (~15% above the
// peak) while the live value was scaled by the raw rate, so a transfer just
// above 1 Mbit printed "MBIT/S" over a rate line reading "2000 KBIT/S".
//
// The panel chooses its unit from the data in the window (peak) plus the current
// rate, never from the retained chart ceiling: the ceiling keeps its hysteresis
// for the plot height, but a ceiling that outlives a burst must not leave the
// axis in MBIT/S while the live value reads KBIT/S.
var NETWORK_MBIT_THRESHOLD = 1

function networkUsesMbit(valueMbit) {
    return Number(valueMbit) >= NETWORK_MBIT_THRESHOLD
}

function networkPanelUsesMbit(peakBytesPerSecond, liveBytesPerSecond) {
    var peak = Number(peakBytesPerSecond) || 0
    var live = Number(liveBytesPerSecond) || 0
    return networkUsesMbit(Math.max(peak, live) * 8 / 1000000)
}

// Axis label for the unit the whole panel prints.
function networkAxisUnit(peakBytesPerSecond, liveBytesPerSecond) {
    return networkPanelUsesMbit(peakBytesPerSecond, liveBytesPerSecond) ? "MBIT/S" : "KBIT/S"
}

function trimNetworkNumber(value) {
    if (value >= 100) return String(Math.round(value))
    if (value >= 10) return value.toFixed(1).replace(".0", "")
    return value.toFixed(2).replace(/0+$/, "").replace(/\.$/, "")
}

function formatNetworkRate(valueMbit) {
    var mbit = Number(valueMbit)
    if (!isFinite(mbit) || mbit <= 0) return "0 KBIT/S"
    if (!networkUsesMbit(mbit)) return trimNetworkNumber(mbit * 1000) + " KBIT/S"
    return trimNetworkNumber(mbit) + " MBIT/S"
}

// Bytes/s -> rate label in the unit the panel decided on, so the summary block
// and the axis never disagree about the magnitude of one transfer.
function networkRateLabel(bytesPerSecond, useMbit) {
    var bps = Number(bytesPerSecond) || 0
    if (bps <= 0) return useMbit ? "0 MBIT/S" : "0 KBIT/S"
    var mbit = bps * 8 / 1000000
    if (useMbit === undefined) return formatNetworkRate(mbit)
    return trimNetworkNumber(useMbit ? mbit : mbit * 1000) + (useMbit ? " MBIT/S" : " KBIT/S")
}

// Adaptive network axis profile. Very low traffic uses Kbit-scale ceilings so
// idle/background transfers remain visible; larger peaks progressively switch
// to wider Mbit steps without producing an unreadable number of grid lines.
function adaptiveNetworkScale(samples, direction) {
    var peakBytes = 0
    for (var i = 0; i < samples.length; i++) {
        var value = Number(samples[i]) || 0
        if (value > peakBytes) peakBytes = value
    }
    var neededMbit = peakBytes * 8 * 1.15 / 1000000
    var upload = direction === "upload"
    var tiers = upload
        ? [[0.01, 0.0025], [0.1, 0.025], [0.5, 0.1], [5, 1], [50, 5]]
        : [[0.01, 0.0025], [0.1, 0.025], [1, 0.25], [10, 2.5], [600, 50]]
    var capMbit = upload ? 50 : 600
    var stepMbit = tiers[tiers.length - 1][1]
    for (var j = 0; j < tiers.length; j++) {
        if (neededMbit <= tiers[j][0]) {
            stepMbit = tiers[j][1]
            break
        }
    }
    var ceilingMbit = Math.max(stepMbit, Math.ceil(neededMbit / stepMbit) * stepMbit)
    return {
        ceilingMbit: Math.min(ceilingMbit, capMbit),
        stepMbit: stepMbit
    }
}

// Fast polling reads utilization only; process/VRAM polling stays independent.
function parseGpuLoads(output) {
    var byIndex = ({})
    var lines = String(output || "").trim().split("\n")
    for (var i = 0; i < lines.length; i++) {
        var fields = lines[i].split(",")
        if (fields.length !== 3) continue
        var index = fields[0].trim()
        var uuid = fields[1].trim()
        var raw = fields[2].trim()
        if (!/^\d+$/.test(index) || !uuid || !/^\d+(\.\d+)?$/.test(raw)) continue
        var usage = Number(raw)
        if (!isFinite(usage) || usage < 0 || usage > 100) continue
        byIndex[index] = {uuid: uuid, usage: usage}
    }
    return byIndex
}

// Card slot for each visible GPU, keyed by slot ("0", "1", ...).
// nvidia-smi numbers only the GPUs it can see, so its index shifts when a card
// disappears (e.g. the Blackwell bound to vfio-pci for a VM): the remaining
// card would become index 0 and land in the other card's slot. A slot whose
// UUID is configured therefore belongs to that GPU and stays empty while it is
// absent. GPUs without a configured slot fill the remaining slots in index
// order, unconfigured slots first; only then may they take the slot of a
// configured GPU that is absent (a replaced card stays visible).
function assignGpuSlots(entries, slotUuids, slotCount) {
    var configured = []
    for (var s = 0; s < slotCount; s++) {
        var wanted = slotUuids && typeof slotUuids[s] === "string" ? slotUuids[s].trim() : ""
        configured.push(wanted)
    }
    var list = []
    for (var key in entries || {}) {
        var entry = entries[key]
        if (!entry || typeof entry.uuid !== "string" || !entry.uuid) continue
        var index = Number(entry.index !== undefined ? entry.index : key)
        if (!isFinite(index)) continue
        list.push({index: index, entry: entry})
    }
    list.sort(function(a, b) { return a.index - b.index })
    var slots = ({})
    var unplaced = []
    for (var i = 0; i < list.length; i++) {
        var owned = configured.indexOf(list[i].entry.uuid)
        if (owned >= 0 && slots[String(owned)] === undefined) slots[String(owned)] = list[i].entry
        else unplaced.push(list[i].entry)
    }
    var order = []
    for (var free = 0; free < slotCount; free++) if (!configured[free]) order.push(free)
    for (var taken = 0; taken < slotCount; taken++) if (configured[taken]) order.push(taken)
    for (var u = 0; u < unplaced.length; u++) {
        for (var o = 0; o < order.length; o++) {
            var slotKey = String(order[o])
            if (slots[slotKey] === undefined) { slots[slotKey] = unplaced[u]; break }
        }
    }
    return slots
}

function gpuProcessRole(name) {
    return name === "hindsight-api" ? "EMBED / RERANK" : ""
}

// Keep timestamped observations, not a sticky maximum or fabricated load.
function nextGpuLoadState(previous, entry, nowMs) {
    var samples = previous ? previous.samples || [] : []
    samples = samples.filter(function(sample) { return nowMs - sample.stampMs <= 30000 && sample.stampMs <= nowMs })
    if (!entry || typeof entry.usage !== "number" || !isFinite(entry.usage) || entry.usage < 0 || entry.usage > 100 || !entry.uuid) {
        // A failed poll cannot invalidate a previously measured burst. Keep
        // device identity and recent history, but hide the unavailable reading.
        return {available: false, uuid: previous ? previous.uuid : "", usage: 0, stampMs: 0, samples: samples}
    }
    if (!previous || previous.uuid !== entry.uuid) samples = []
    samples.push({stampMs: nowMs, usage: entry.usage})
    return {available: true, uuid: entry.uuid, usage: entry.usage, stampMs: nowMs, samples: samples}
}

// History follows the fast utilization poll, never the slow VRAM/process poll.
// Plasma can dispatch the 1-s history tick before a delayed process completion.
// Allow 5 s for the 2-s command timeout, 500-ms poll and desktop scheduling;
// an explicit failed poll still creates a gap immediately. Live/peak cards
// retain their stricter freshness check in gpuLoadPeak.
function gpuLoadSample(state, nowMs) {
    if (!state) return null
    return telemetrySample(state.usage, state.available, state.stampMs, nowMs, 5000)
}

function gpuLoadPeak(state, nowMs) {
    if (!state || !state.available || state.stampMs <= 0 || nowMs - state.stampMs > 1500) return null
    var peak = null
    var samples = state.samples || []
    for (var i = 0; i < samples.length; i++) {
        if (nowMs - samples[i].stampMs > 30000 || samples[i].stampMs > nowMs) continue
        peak = peak === null ? samples[i].usage : Math.max(peak, samples[i].usage)
    }
    return peak
}

// HINDSIGHT QUALITÄT: answer-quality summary written by the external benchmark.
var HINDSIGHT_QUALITY_METRICS = [
    { key: "correct", label: "RICHTIG", higherIsBetter: true,
      meaning: "vollständig richtige Antworten" },
    { key: "evidence", label: "BELEGE", higherIsBetter: true,
      meaning: "alle nötigen Belege im Hermes-Kontext" },
    { key: "stale_as_current", label: "VERALTET", higherIsBetter: false,
      meaning: "veralteter Stand als aktuell genannt, weniger ist besser" },
    { key: "abstain_ok", label: "ENTHALTUNG", higherIsBetter: true,
      meaning: "bei Unbekanntem korrekt „nicht gespeichert“" }
]

function hindsightQualityStamp(iso) {
    var moment = new Date(iso)
    if (typeof iso !== "string" || iso === "" || isNaN(moment.getTime())) return ""
    function pad(value) { return (value < 10 ? "0" : "") + value }
    return pad(moment.getDate()) + "." + pad(moment.getMonth() + 1) + "." + moment.getFullYear()
        + " " + pad(moment.getHours()) + ":" + pad(moment.getMinutes())
}

function hindsightQualityOk(payload) {
    return !!(payload && payload.status === "ok" && payload.metrics && payload.run && payload.suite)
}

// Deltas only against an EARLIER, different run of the same suite version and denominator.
function hindsightQualityBaselineEarlier(payload) {
    return new Date(payload.baseline.finished_at).getTime() < new Date(payload.run.finished_at).getTime()
}

function hindsightQualityComparable(payload) {
    return hindsightQualityOk(payload) && !!payload.baseline && !!payload.baseline.metrics
        && payload.baseline.suite_version === payload.suite.version
        && payload.baseline.run_id !== payload.run.id
        && hindsightQualityBaselineEarlier(payload)
}

function hindsightQualityMetrics(payload) {
    var views = []
    if (!hindsightQualityOk(payload)) return views
    var comparable = hindsightQualityComparable(payload)
    for (var i = 0; i < HINDSIGHT_QUALITY_METRICS.length; i++) {
        var spec = HINDSIGHT_QUALITY_METRICS[i]
        var current = payload.metrics[spec.key]
        var view = { label: spec.label, meaning: spec.meaning, value: current.num + "/" + current.den,
                     base: "", delta: "", trend: "none" }
        var base = comparable ? payload.baseline.metrics[spec.key] : null
        if (base && base.den === current.den) {
            var diff = current.num - base.num
            view.base = base.num + "/" + base.den
            view.trend = diff === 0 ? "same" : (diff > 0) === spec.higherIsBetter ? "better" : "worse"
            view.delta = diff === 0 ? "" : (diff > 0 ? "▲" : "▼") + Math.abs(diff)
        }
        views.push(view)
    }
    return views
}

function hindsightQualityText(payload) {
    var views = hindsightQualityMetrics(payload)
    var parts = []
    for (var i = 0; i < views.length; i++)
        parts.push(views[i].label + " " + views[i].value + (views[i].delta ? " " + views[i].delta : ""))
    return parts.join(" · ")
}

// Styled variant for the row: better = accent, worse = warning, otherwise ink.
function hindsightQualityStyledText(payload, colors) {
    var views = hindsightQualityMetrics(payload)
    var parts = []
    for (var i = 0; i < views.length; i++) {
        var view = views[i]
        var color = view.trend === "better" ? colors.better : view.trend === "worse" ? colors.worse : colors.normal
        parts.push("<font color=\"" + color + "\">" + view.label + " " + view.value
            + (view.delta ? " " + view.delta : "") + "</font>")
    }
    return parts.join("<font color=\"" + colors.separator + "\"> · </font>")
}

// A later failed run keeps the last good values but must not hide the failure.
function hindsightQualityFailedLater(payload) {
    if (!hindsightQualityOk(payload) || !payload.last_attempt || payload.last_attempt.status !== "failed") return false
    return new Date(payload.last_attempt.at).getTime() > new Date(payload.run.finished_at).getTime()
}

function hindsightQualityStampText(payload) {
    if (!hindsightQualityOk(payload)) return ""
    // Short label: with deltas on all four values the row has no room for a longer word.
    if (hindsightQualityFailedLater(payload))
        return "FEHLER " + hindsightQualityStamp(payload.last_attempt.at)
    return hindsightQualityStamp(payload.run.finished_at)
}

function hindsightQualityState(payload) {
    if (payload === null || payload === undefined) return ""
    if (payload.status === "missing") return "NOCH NICHT GEMESSEN"
    if (!hindsightQualityOk(payload)) return "KEINE DATEN"
    return ""
}

function hindsightQualityDetail(payload) {
    var lines = []
    if (payload === null || payload === undefined) {
        lines.push("Ergebnisdatei wird gelesen …")
    } else if (payload.status === "missing") {
        lines.push("Noch keine Antwortqualitäts-Messung vorhanden.")
    } else if (!hindsightQualityOk(payload)) {
        lines.push("Ergebnisdatei fehlt oder ist ungültig" + (payload.reason ? " (" + payload.reason + ")" : "") + ".")
    } else {
        lines.push("Antwortqualität der Hindsight-Bank: Fragensatz " + payload.suite.name + " " + payload.suite.version
            + " (" + payload.suite.cases + " Fälle, Sollantworten Stand " + payload.suite.as_of + ").")
        lines.push("Letzte erfolgreiche Prüfung: " + hindsightQualityStamp(payload.run.finished_at)
            + " · Antwortmodell " + payload.run.answer_model + " · Recall " + payload.run.recall + ".")
        if (hindsightQualityFailedLater(payload))
            lines.push("Spätere Prüfung am " + hindsightQualityStamp(payload.last_attempt.at)
                + " fehlgeschlagen; angezeigt werden die Werte der letzten erfolgreichen Prüfung.")
        var views = hindsightQualityMetrics(payload)
        for (var i = 0; i < views.length; i++)
            lines.push(views[i].label + " " + views[i].value + ": " + views[i].meaning
                + (views[i].base ? " · Basis " + views[i].base : ""))
        if (payload.baseline && payload.baseline.run_id === payload.run.id) {
            lines.push("Dieser Lauf ist die Ausgangsmessung (Basis); Pfeile erscheinen ab der nächsten Prüfung.")
        } else if (hindsightQualityComparable(payload)) {
            lines.push("Basis: Messung vom " + hindsightQualityStamp(payload.baseline.finished_at) + ".")
            if (payload.paired)
                lines.push("Je Fall gegenüber Basis: " + payload.paired.better + " besser · " + payload.paired.worse
                    + " schlechter · Verbesserung belegt: " + (payload.paired.improvement_proven ? "ja" : "nein")
                    + " (p = " + String(payload.paired.p_value).replace(".", ",") + ").")
        } else if (payload.baseline) {
            lines.push(payload.baseline.suite_version !== payload.suite.version
                ? "Basis gehört zu einem anderen Fragensatz; kein Vergleich."
                : "Basis ist nicht älter als dieser Lauf; kein Vergleich.")
        }
        if (payload.noise)
            lines.push("Rauschen der Antwortgenerierung: " + payload.noise.flips + " von " + payload.noise.of
                + " Fällen kippen bei identischem Kontext.")
    }
    lines.push("Die Prüfung läuft außerhalb des Widgets; hier werden nur ihre Ergebnisse gelesen.")
    return lines.join("\n")
}

if (typeof module !== "undefined") {
    module.exports = {
        hindsightQualityStamp: hindsightQualityStamp,
        hindsightQualityMetrics: hindsightQualityMetrics,
        hindsightQualityText: hindsightQualityText,
        hindsightQualityStyledText: hindsightQualityStyledText,
        hindsightQualityStampText: hindsightQualityStampText,
        hindsightQualityState: hindsightQualityState,
        hindsightQualityDetail: hindsightQualityDetail,
        localFilePath: localFilePath,
        shellQuote: shellQuote,
        parseGpuLoads: parseGpuLoads,
        assignGpuSlots: assignGpuSlots,
        gpuProcessRole: gpuProcessRole,
        nextGpuLoadState: nextGpuLoadState,
        gpuLoadSample: gpuLoadSample,
        gpuLoadPeak: gpuLoadPeak,
        historyX: historyX,
        appendHistory: appendHistory,
        sensorNumber: sensorNumber,
        historySegments: historySegments,
        telemetrySample: telemetrySample,
        staleDomains: staleDomains,
        staleAfterMsFor: staleAfterMsFor,
        parseNvidiaMemory: parseNvidiaMemory,
        normalizeServiceState: normalizeServiceState,
        serviceSymbol: serviceSymbol,
        serviceTone: serviceTone,
        cpuProcessRates: cpuProcessRates,
        networkScaleMbit: networkScaleMbit,
        adaptiveNetworkScale: adaptiveNetworkScale,
        networkUsesMbit: networkUsesMbit,
        networkPanelUsesMbit: networkPanelUsesMbit,
        formatNetworkRate: formatNetworkRate,
        networkRateLabel: networkRateLabel,
        networkAxisUnit: networkAxisUnit
    }
}
