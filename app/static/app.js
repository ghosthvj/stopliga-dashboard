const $ = (id) => document.getElementById(id);

function valueOrDash(value) {
  if (value === null || value === undefined || value === "") return "--";
  if (typeof value === "boolean") return value ? "YES" : "NO";
  return String(value);
}

function formatDate(value) {
  if (!value) return "--";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat("es-ES", {
    dateStyle: "short",
    timeStyle: "medium",
  }).format(date);
}

function formatAge(seconds) {
  if (seconds === null || seconds === undefined || seconds < 0) return "--";
  if (seconds < 60) return `hace ${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `hace ${minutes}min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `hace ${hours}h`;
  return `hace ${Math.floor(hours / 24)}d`;
}

function setChip(element, label, mode) {
  element.textContent = label;
  element.classList.remove("bad", "warn");
  if (mode) element.classList.add(mode);
}

function setText(id, value) {
  $(id).textContent = valueOrDash(value);
}

function shortHash(value) {
  if (!value) return "--";
  const text = String(value);
  return text.length > 24 ? `${text.slice(0, 16)}...${text.slice(-8)}` : text;
}

function routerLabelFromBackend(value) {
  if (!value) return "UNKNOWN";
  const backend = String(value).toLowerCase();
  if (backend.includes("opnsense")) return "OPNsense";
  if (backend.includes("omada")) return "Omada";
  if (
    backend.includes("unifi") ||
    backend.includes("trafficroutes") ||
    backend.includes("traffic-routes") ||
    backend.includes("traffic_matching") ||
    backend.includes("traffic-matching")
  ) {
    return "UniFi";
  }
  return String(value);
}

function render(payload) {
  const d = payload.derived || {};
  const generatedAt = formatDate(payload.generated_at);
  $("updatedAt").textContent = generatedAt;

  const waitingForFeed = d.sync_reason === "feed_stale";
  const errors = [...(payload.errors || [])];
  const systemLabel = payload.healthy ? "STABLE" : payload.state_present ? "ATTENTION" : "NO STATE";
  $("systemState").textContent = systemLabel;
  setChip($("healthPill"), systemLabel, payload.healthy ? "" : waitingForFeed && !errors.length ? "warn" : "bad");

  const blocked = d.last_is_blocked;
  const blockStatus = blocked === true ? "ACTIVE" : blocked === false ? "INACTIVE" : "UNKNOWN";
  $("blockStatus").textContent = blockStatus;
  $("blockPulse").classList.toggle("inactive", blocked !== true);
  $("blockCopy").textContent =
    blocked === true
      ? "StopLiga reports blocking active in the latest state snapshot."
      : blocked === false
        ? "StopLiga reports blocking inactive in the latest state snapshot."
        : "Block status is not available in the current state snapshot.";

  if (d.destination_count_available) {
    $("destinationCount").textContent = String(d.destination_count);
    if (d.destination_count_source === "state") {
      $("destinationCopy").textContent = "Destination count read directly from the StopLiga state payload.";
    } else {
      const scope = d.destination_count_isp
        ? `Hayahora feed, ISP ${d.destination_count_isp}, last ${d.destination_count_lookback_hours}h.`
        : `Hayahora feed, all ISPs, last ${d.destination_count_lookback_hours}h.`;
      const cacheLabel = d.destination_count_stale ? " Cached value shown." : "";
      $("destinationCopy").textContent = `Destination count calculated from ${scope}${cacheLabel}`;
    }
  } else {
    $("destinationCount").textContent = "N/D";
    $("destinationCopy").textContent = "No destination counter in state file and live feed count is unavailable.";
  }

  setText("backendName", routerLabelFromBackend(d.backend));
  setText("backendStatus", d.backend || "UNKNOWN");
  setText("routeName", d.route_name);
  setText("siteName", d.site);

  $("syncId").textContent = `SYNC_ID: ${d.last_sync_id || "--"}`;
  $("lastAttempt").textContent = formatDate(d.last_attempt_at);
  $("lastSuccess").textContent = formatDate(d.last_success_at);
  $("lastAttemptAge").textContent = formatAge(d.last_attempt_age_seconds);
  $("lastSuccessAge").textContent = formatAge(d.last_success_age_seconds);

  const statusMode = d.status === "success" || d.status === "dry_run" ? "" : d.status === "unknown" ? "warn" : "bad";
  setChip($("syncStatus"), waitingForFeed ? "WAITING FOR FEED" : d.status || "UNKNOWN", waitingForFeed ? "warn" : statusMode);
  setText("changed", d.changed);
  setText("failures", d.consecutive_failures);
  setText("dryRun", d.dry_run);

  $("failuresHeading").classList.toggle("hidden", waitingForFeed);
  $("failures").classList.toggle("hidden", waitingForFeed);
  $("feedNotice").classList.toggle("hidden", !waitingForFeed);
  if (waitingForFeed) {
    setText("feedAttempts", d.consecutive_failures);
    setText("feedErrorDetail", d.last_error);
  } else if (d.last_error) {
    errors.push(String(d.last_error));
  }
  const errorPanel = $("errorPanel");
  if (errors.length) {
    errorPanel.classList.remove("hidden");
    errorPanel.textContent = errors.join(" | ");
  } else {
    errorPanel.classList.add("hidden");
    errorPanel.textContent = "";
  }
}

async function loadStatus() {
  const button = $("refreshButton");
  button.disabled = true;
  try {
    const response = await fetch("/api/status", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    render(await response.json());
  } catch (error) {
    setChip($("healthPill"), "API ERROR", "bad");
    $("systemState").textContent = "API ERROR";
    const panel = $("errorPanel");
    panel.classList.remove("hidden");
    panel.textContent = `Unable to read status API: ${error}`;
  } finally {
    button.disabled = false;
  }
}

$("refreshButton").addEventListener("click", loadStatus);
loadStatus();
setInterval(loadStatus, 30000);
