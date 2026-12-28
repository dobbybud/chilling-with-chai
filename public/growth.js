// First-touch attribution and visit tracking.

const ATTRIBUTION_STORAGE_KEY = "chai_attribution_v1";
const VISIT_TRACKED_KEY = "chai_visit_tracked_v1";
const SESSION_STORAGE_KEY = "great_minds_session_v1"; // the same entry as in core.js

// The random id of this browser, so that somebody who comes back is counted once.
function getVisitorId() {
  try {
    const saved = JSON.parse(localStorage.getItem(SESSION_STORAGE_KEY) || "{}") || {};
    if (!saved.clientId) {
      saved.clientId = crypto.randomUUID ? crypto.randomUUID() : `id-${Math.random().toString(36).slice(2)}-${Date.now().toString(36)}`;
      localStorage.setItem(SESSION_STORAGE_KEY, JSON.stringify(saved));
    }
    return saved.clientId;
  } catch {
    return "";
  }
}

function captureFirstTouchAttribution() {
  try {
    const existing = sessionStorage.getItem(ATTRIBUTION_STORAGE_KEY);
    if (existing) {
      const parsed = JSON.parse(existing);
      if (parsed && typeof parsed === "object") return parsed;
    }
  } catch {}
  const params = new URLSearchParams(window.location.search || "");
  const cleanParam = (k) => String(params.get(k) || "").trim().toLowerCase().slice(0, 64);
  let referrerHost = "";
  try {
    if (document.referrer) {
      const refHost = new URL(document.referrer).hostname.toLowerCase().replace(/^www\./, "");
      const selfHost = String(window.location.hostname || "").toLowerCase().replace(/^www\./, "");
      if (refHost && refHost !== selfHost) {
        referrerHost = refHost.slice(0, 80);
      }
    }
  } catch {}
  const attr = {
    utmSource: cleanParam("utm_source"),
    utmMedium: cleanParam("utm_medium"),
    utmCampaign: cleanParam("utm_campaign"),
    referrerHost,
  };
  try {
    sessionStorage.setItem(ATTRIBUTION_STORAGE_KEY, JSON.stringify(attr));
  } catch {}
  return attr;
}

function getAttribution() {
  return captureFirstTouchAttribution();
}

// WebDriver also covers headed browser tests with an ordinary User-Agent.
function analyticsRequestHeaders() {
  return window.navigator?.webdriver === true ? { "X-Chai-Automation": "1" } : {};
}

function trackGrowthEvent(event, extra = {}) {
  if (!event) return;
  try {
    fetch("/api/track", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...analyticsRequestHeaders() },
      body: JSON.stringify({
        event,
        attribution: getAttribution(),
        ...extra,
      }),
      keepalive: true,
    }).catch(() => {});
  } catch {}
}

const DAILY_ORIGIN_KEY = "chai_from_daily_v1";
const COARSE_OCCASION_PATHS = new Set([
  "/holiday-party-games",
  "/family-game-night",
  "/indian-family-party-games",
  "/sankranti-games",
]);
const COARSE_SITE_PATHS = {
  "/feedback": "/feedback",
  "/report": "/feedback",
  "/bugs": "/feedback",
  "/ideas": "/feedback",
  "/privacy": "/privacy",
  "/about": "/about",
  "/how-to-play": "/how-to-play",
};

function getClientContext(viewModeOverride = "") {
  let landingPath = "/";
  let language = "";
  let timeZone = "";
  let viewMode = String(viewModeOverride || "").trim().toLowerCase();
  try {
    const rawPath = String(window.location?.pathname || "/").split("?")[0].split("#")[0] || "/";
    const cleanPath = rawPath.replace(/\/+/g, "/").replace(/\/+$/, "").toLowerCase() || "/";
    if (cleanPath === "/") {
      landingPath = "/";
    } else if (cleanPath === "/daily" || cleanPath.startsWith("/daily/")) {
      landingPath = "/daily";
    } else if (
      cleanPath === "/play" ||
      cleanPath.startsWith("/play/") ||
      cleanPath === "/room" ||
      cleanPath.startsWith("/room/") ||
      cleanPath === "/join" ||
      cleanPath.startsWith("/join/") ||
      cleanPath === "/tv" ||
      cleanPath === "/host"
    ) {
      landingPath = "/play";
    } else if (cleanPath.startsWith("/game/") || cleanPath.startsWith("/games/")) {
      const slug = cleanPath.split("/")[2] || "";
      landingPath = slug ? `/game/${slug}` : "/";
    } else if (COARSE_OCCASION_PATHS.has(cleanPath)) {
      landingPath = cleanPath;
    } else if (COARSE_SITE_PATHS[cleanPath]) {
      landingPath = COARSE_SITE_PATHS[cleanPath];
    } else {
      landingPath = "Other";
    }
    if (!viewMode && (cleanPath === "/tv" || cleanPath === "/host")) {
      viewMode = "tv";
    }
  } catch {}
  try {
    language = String(window.navigator?.language || "").trim().slice(0, 32);
  } catch {}
  try {
    timeZone = String(Intl?.DateTimeFormat?.().resolvedOptions?.().timeZone || "").trim().slice(0, 64);
  } catch {}
  return { landingPath, language, timeZone, viewMode };
}

function consumeDailyOrigin() {
  try {
    if (sessionStorage.getItem(DAILY_ORIGIN_KEY) === "1") {
      sessionStorage.removeItem(DAILY_ORIGIN_KEY);
      return true;
    }
  } catch {}
  return false;
}

function trackSessionVisit(gameId = "") {
  captureFirstTouchAttribution();
  try {
    if (sessionStorage.getItem(VISIT_TRACKED_KEY)) return;
    sessionStorage.setItem(VISIT_TRACKED_KEY, "1");
    trackGrowthEvent("visit", { gameId, visitorId: getVisitorId(), ...getClientContext() });
  } catch {}
}

window.ChaiTrackEvent = trackGrowthEvent;
window.ChaiClientContext = getClientContext;
window.ChaiConsumeDailyOrigin = consumeDailyOrigin;
