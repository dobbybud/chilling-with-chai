// Tipping Point: secretly drop weights onto three shared platforms without tipping them.

const TP_PLATFORMS = [
  { id: "A", label: "Platform A", icon: "▲", cls: "tp-plat-a" },
  { id: "B", label: "Platform B", icon: "●", cls: "tp-plat-b" },
  { id: "C", label: "Platform C", icon: "■", cls: "tp-plat-c" },
];
const TP_WEIGHTS = [1, 2, 3, 4, 5];
const TP_VISIBLE_CONTRIBUTORS = 6;
const TP_EXPAND_THRESHOLD = 8;

let tpRenderKey = "";
let tpRoundKey = "";
let tpDraftPlatform = "";
let tpDraftWeight = 0;
let tpChanging = false;
const tpExpandedPlatforms = new Set();

function tpPlatformMeta(id) {
  return TP_PLATFORMS.find((p) => p.id === id) || TP_PLATFORMS[0];
}

function tpLimitForRoom(room) {
  if (room.tippingPoint?.limit) return Number(room.tippingPoint.limit);
  const count = (room.players || []).length;
  return count <= 7 ? 13 : Math.ceil(count * 1.9);
}

function renderTippingPointSettings(room) {
  const s = room.settings || {};
  const limit = tpLimitForRoom(room);
  return `
    <div class="seg-group">
      <span class="field-label">Rounds</span>
      <div class="seg-buttons">
        ${[4, 6, 8, 10]
          .map(
            (val) => `<button class="seg-btn ${(s.roundCount || 6) === val ? "active" : ""}" data-round-count="${val}">${val}</button>`
          )
          .join("")}
      </div>
    </div>
    <p class="tp-settings-note">Weight limit auto-scales for your room size (currently <strong>${limit}</strong> per platform).</p>`;
}

function renderTippingPointWeightSummary(contributors) {
  const counts = {};
  contributors.forEach((c) => {
    counts[c.weight] = (counts[c.weight] || 0) + 1;
  });
  return TP_WEIGHTS.slice()
    .reverse()
    .filter((w) => counts[w])
    .map((w) => `${counts[w]}×${w}`)
    .join(" · ");
}

function renderTippingPointPicker(room, me) {
  const tp = room.tippingPoint || {};
  const totalRounds = Math.max(room.round || 1, tp.totalRounds || room.settings?.roundCount || 6);
  const limit = tpLimitForRoom(room);
  const myLoad = tp.myLoad;
  const isLocked = Boolean(me.locked && myLoad);

  if (isLocked && !tpChanging) {
    const meta = tpPlatformMeta(myLoad.platform);
    return `
      <div class="tp-picker-card">
        <div class="tp-heading-row">
          <h2 class="tp-heading">Load a Platform</h2>
          <span class="pill pill-round">Round ${room.round} of ${totalRounds} · Limit: ${limit}</span>
        </div>
        <div class="locked-card tp-locked-card" role="status">
          <div class="tp-locked-badge ${meta.cls}">${meta.icon} Locked in: ${esc(meta.label)} with weight ${myLoad.weight}</div>
          <p class="tp-note">Waiting for others…</p>
          <button id="btn-tp-change" class="btn btn-ghost btn-sm" type="button">Change pick</button>
        </div>
      </div>`;
  }

  return `
    <div class="tp-picker-card">
      <div class="tp-heading-row">
        <h2 class="tp-heading">Load a Platform</h2>
        <span class="pill pill-round">Round ${room.round} of ${totalRounds} · Limit: ${limit}</span>
      </div>
      <div class="tp-step">
        <span class="field-label">1. Pick a platform (kept secret)</span>
        <div class="tp-platform-grid" role="group" aria-label="Choose a platform">
          ${TP_PLATFORMS.map((p) => {
            const selected = tpDraftPlatform === p.id;
            return `
              <button
                type="button"
                class="tp-plat-btn ${p.cls}${selected ? " active" : ""}"
                data-tp-platform="${p.id}"
                aria-pressed="${selected ? "true" : "false"}"
                aria-label="${esc(p.label)} (${p.icon})"
              >
                <span class="tp-plat-icon" aria-hidden="true">${p.icon}</span>
                <span class="tp-plat-code">${p.id}</span>
              </button>`;
          }).join("")}
        </div>
      </div>
      <div class="tp-step">
        <span class="field-label">2. Pick a weight card</span>
        <div class="tp-weight-grid" role="group" aria-label="Choose a weight">
          ${TP_WEIGHTS.map((w) => {
            const selected = tpDraftWeight === w;
            return `
              <button
                type="button"
                class="tp-weight-btn${selected ? " active" : ""}"
                data-tp-weight="${w}"
                aria-pressed="${selected ? "true" : "false"}"
                aria-label="Weight ${w}"
              >
                <span class="tp-weight-num">${w}</span>
                <span class="tp-weight-sub">±${w}</span>
              </button>`;
          }).join("")}
        </div>
      </div>
      <button id="btn-tp-drop" class="btn btn-gold btn-lg tp-drop-btn" type="button">Drop Weight</button>
    </div>`;
}

function renderTippingPointWritingMeters(room) {
  const tp = room.tippingPoint || {};
  const totalRounds = Math.max(room.round || 1, tp.totalRounds || room.settings?.roundCount || 6);
  const limit = tpLimitForRoom(room);
  return `
    <div class="tp-tv-header">
      <div class="cue-card-eyebrow">Tipping Point · Round ${room.round} of ${totalRounds}</div>
      <h2 class="tp-limit-callout">Keep each platform at ${limit} or under!</h2>
    </div>
    <div class="tp-board tp-board-waiting">
      ${TP_PLATFORMS.map(
        (p) => `
        <div class="tp-platform-card ${p.cls}">
          <div class="tp-platform-head">
            <span class="tp-platform-name"><span class="tp-plat-icon" aria-hidden="true">${p.icon}</span> ${esc(p.label)}</span>
            <span class="tp-status-badge tp-status-waiting">Hidden</span>
          </div>
          <div class="tp-meter" role="progressbar" aria-label="${esc(p.label)} load hidden" aria-valuemin="0" aria-valuemax="${limit}" aria-valuenow="0">
            <div class="tp-meter-fill" style="width:0%"></div>
          </div>
          <div class="tp-meter-readout">0 / ${limit}</div>
        </div>`
      ).join("")}
    </div>`;
}

function renderTippingPointWritingSide(room) {
  const me = getMe();
  const lockedCount = (room.players || []).filter((p) => p.locked).length;
  const totalPlayers = (room.players || []).length;
  const needsOwnDrop = Boolean(me && (!(me.locked && room.tippingPoint?.myLoad) || tpChanging));
  const revealBtnClass = needsOwnDrop ? "btn btn-ghost" : "btn btn-gold btn-lg";
  return `
    <div class="status-strip">
      <div class="status-header">
        <span>LOADED</span>
        <span>${lockedCount} of ${totalPlayers} loaded</span>
      </div>
      <div class="player-grid">
        ${(room.players || [])
          .map(
            (p) => `
          <div class="player-chip ${p.locked ? "locked" : ""} ${p.connected ? "" : "disconnected"}">
            <div class="avatar-dot" style="background:${esc(p.color)}" aria-hidden="true">${esc(initials(p.name))}</div>
            <div class="player-meta">
              <div class="player-name">${esc(p.name)}</div>
              <div class="player-sub">${p.locked ? "Loaded ✓" : "Picking…"}</div>
            </div>
          </div>`
          )
          .join("")}
      </div>
    </div>
    ${
      room.isHost
        ? `<div class="host-controls${totalPlayers > 12 ? " host-controls-sticky" : ""}">
            <button id="btn-tp-reveal" class="${revealBtnClass}" type="button">Reveal Platforms</button>
          </div>`
        : `<p class="tp-note">Waiting for others…</p>`
    }`;
}

function renderTippingPointContributorChip(c, tipped) {
  const sign = tipped ? `−${c.weight}` : `+${c.weight}`;
  return `
    <span class="tp-contrib-chip ${tipped ? "tp-contrib-tipped" : "tp-contrib-safe"}">
      <span class="tp-contrib-dot" style="background:${esc(c.color)}" aria-hidden="true">${esc(initials(c.name))}</span>
      <span class="tp-contrib-name">${esc(c.name)}</span>
      <strong class="tp-contrib-weight">${sign}</strong>
    </span>`;
}

function renderTippingPointReveal(room) {
  const me = getMe();
  const tp = room.tippingPoint || {};
  const result = tp.result || { limit: tpLimitForRoom(room), platforms: [], submittedCount: 0, totalPlayers: (room.players || []).length };
  const totalRounds = Math.max(room.round || 1, tp.totalRounds || room.settings?.roundCount || 6);
  const limit = Number(result.limit || tpLimitForRoom(room));

  let personalBanner = "";
  if (me) {
    let myPlat = null;
    let myEntry = null;
    (result.platforms || []).forEach((pl) => {
      const found = (pl.contributors || []).find((c) => c.playerId === me.id);
      if (found) {
        myPlat = pl;
        myEntry = found;
      }
    });
    if (myEntry && myPlat) {
      const meta = tpPlatformMeta(myPlat.id);
      if (myPlat.tipped) {
        const floorText = myEntry.floored ? " · Score stays at 0" : "";
        personalBanner = `
          <div class="tp-mine tp-mine-tipped" role="status">
            <strong>✕ Tipped! (${myEntry.delta})${floorText}</strong>
            <span>${meta.icon} ${esc(myPlat.label)} hit ${myPlat.total} / ${limit}</span>
          </div>`;
      } else {
        personalBanner = `
          <div class="tp-mine tp-mine-safe" role="status">
            <strong>✓ Safe (+${myEntry.delta})</strong>
            <span>${meta.icon} ${esc(myPlat.label)} held at ${myPlat.total} / ${limit}</span>
          </div>`;
      }
    } else {
      personalBanner = `
        <div class="tp-mine" role="status">
          <strong>Sat out this round (0)</strong>
          <span>No weight dropped before the reveal.</span>
        </div>`;
    }
  }

  return `
    <div class="tp-heading-row tp-reveal-head">
      <h2 class="tp-heading">Platform Reveal</h2>
      <span class="pill pill-round">Round ${room.round} of ${totalRounds} · Limit: ${limit}</span>
    </div>
    ${personalBanner}
    <div class="tp-board tp-board-reveal">
      ${(result.platforms || [])
        .map((pl) => {
          const meta = tpPlatformMeta(pl.id);
          const tipped = Boolean(pl.tipped);
          const maxScale = Math.max(limit, pl.total, 1);
          const fillPct = pl.total <= 0 ? 0 : Math.min(100, Math.round((pl.total / limit) * 100));
          const limitLinePct = tipped ? Math.max(20, Math.min(92, Math.round((limit / maxScale) * 100))) : 100;
          const barWidth = tipped ? 100 : fillPct;
          const statusBadge = tipped
            ? `<span class="tp-status-badge tp-status-tipped">✕ TIPPED</span>`
            : `<span class="tp-status-badge tp-status-safe">✓ SAFE</span>`;
          const readout = tipped ? `${pl.total} / ${limit} · TIPPED ✕` : `${pl.total} / ${limit} · SAFE ✓`;
          const contribs = pl.contributors || [];
          let chipsHtml = "";
          if (!contribs.length) {
            chipsHtml = `<span class="tp-empty-note">No weights loaded</span>`;
          } else if (contribs.length > TP_EXPAND_THRESHOLD) {
            const visible = contribs.slice(0, TP_VISIBLE_CONTRIBUTORS);
            const rest = contribs.slice(TP_VISIBLE_CONTRIBUTORS);
            const isOpen = tpExpandedPlatforms.has(pl.id);
            const summary = renderTippingPointWeightSummary(contribs);
            chipsHtml = `
              <div class="tp-summary-line">${contribs.length} players · ${esc(summary)}</div>
              <div class="tp-contrib-list">${visible.map((c) => renderTippingPointContributorChip(c, tipped)).join("")}</div>
              <details class="tp-more-contributors" data-tp-more="${pl.id}"${isOpen ? " open" : ""}>
                <summary>+${rest.length} more ${rest.length === 1 ? "player" : "players"}</summary>
                <div class="tp-contrib-list">${rest.map((c) => renderTippingPointContributorChip(c, tipped)).join("")}</div>
              </details>`;
          } else {
            chipsHtml = `<div class="tp-contrib-list">${contribs.map((c) => renderTippingPointContributorChip(c, tipped)).join("")}</div>`;
          }
          return `
            <div class="tp-platform-card ${meta.cls} ${tipped ? "tp-is-tipped" : "tp-is-safe"}">
              <div class="tp-platform-head">
                <span class="tp-platform-name"><span class="tp-plat-icon" aria-hidden="true">${meta.icon}</span> ${esc(meta.label)}</span>
                ${statusBadge}
              </div>
              <div class="tp-meter ${tipped ? "tp-meter-tipped" : "tp-meter-safe"}" role="meter" aria-label="${esc(meta.label)} load ${pl.total} of ${limit}" aria-valuemin="0" aria-valuemax="${maxScale}" aria-valuenow="${pl.total}">
                <div class="tp-meter-fill" style="width:${barWidth}%"></div>
                ${tipped ? `<div class="tp-limit-marker" style="left:${limitLinePct}%" title="Limit ${limit}"></div>` : ""}
              </div>
              <div class="tp-meter-readout ${tipped ? "tp-readout-tipped" : "tp-readout-safe"}">${readout}</div>
              <div class="tp-contrib-wrap">${chipsHtml}</div>
            </div>`;
        })
        .join("")}
    </div>`;
}

function renderTippingPointRevealSide(room) {
  const last = room.phase === "reveal";
  return `
    ${renderLeaderboard(room)}
    <div class="host-controls${room.isHost ? " host-next" : ""}">
      ${
        room.isHost
          ? `<button id="btn-tp-next" class="btn btn-gold btn-lg" type="button">${last ? "Final Scores" : "Next Round"}</button>`
          : `<span class="pill pill-round">Waiting for others…</span>`
      }
    </div>`;
}

function resetTippingPointState() {
  tpRenderKey = "";
  tpRoundKey = "";
  tpDraftPlatform = "";
  tpDraftWeight = 0;
  tpChanging = false;
  tpExpandedPlatforms.clear();
}

function mountTippingPoint(root, room) {
  if (!room || room.phase === "lobby" || !room.round) {
    resetTippingPointState();
    return;
  }
  const me = getMe();
  const tp = room.tippingPoint || {};
  const writing = room.phase === "writing";
  const roundKey = `${room.code}:${room.round}`;
  if (roundKey !== tpRoundKey) {
    tpRoundKey = roundKey;
    tpDraftPlatform = tp.myLoad?.platform || "";
    tpDraftWeight = Number(tp.myLoad?.weight || 0);
    tpChanging = false;
    tpExpandedPlatforms.clear();
  } else if (writing && tp.myLoad && !tpDraftPlatform && !tpDraftWeight && !tpChanging) {
    tpDraftPlatform = tp.myLoad.platform;
    tpDraftWeight = Number(tp.myLoad.weight);
  }

  const key = [
    roundKey,
    room.phase,
    Boolean(me),
    Boolean(me?.locked),
    tp.myLoad?.platform || "",
    tp.myLoad?.weight || "",
    tpDraftPlatform,
    tpDraftWeight,
    tpChanging,
    room.isHost,
    room.roundEndsAt || "",
    writing ? "" : (tp.result?.submittedCount ?? ""),
    writing ? "" : (room.players || []).map((p) => `${p.id}=${p.name}`).join(","),
  ].join(":");

  if (tpRenderKey !== key || !document.getElementById("tp-main")) {
    tpRenderKey = key;
    const mainHtml = writing
      ? `${renderTimerMarkup(room)}${me ? renderTippingPointPicker(room, me) : ""}${renderTippingPointWritingMeters(room)}`
      : renderTippingPointReveal(room);
    root.innerHTML = `
      <section class="stage-stack tp-stage">
        <div id="tp-main" class="stage-stack">${mainHtml}</div>
        <div id="tp-side" class="stage-stack"></div>
      </section>`;
    bindTippingPointMain(room);
  }

  const sideEl = document.getElementById("tp-side");
  if (sideEl) {
    sideEl.innerHTML = writing ? renderTippingPointWritingSide(room) : renderTippingPointRevealSide(room);
    bindTippingPointSide(room);
  }
  syncTimerDisplay();
}

function bindTippingPointMain(room) {
  document.querySelectorAll("[data-tp-platform]").forEach((btn) => {
    btn.addEventListener("click", () => {
      tpDraftPlatform = btn.dataset.tpPlatform || "";
      document.querySelectorAll("[data-tp-platform]").forEach((el) => {
        const active = el.dataset.tpPlatform === tpDraftPlatform;
        el.classList.toggle("active", active);
        el.setAttribute("aria-pressed", active ? "true" : "false");
      });
    });
  });

  document.querySelectorAll("[data-tp-weight]").forEach((btn) => {
    btn.addEventListener("click", () => {
      tpDraftWeight = Number(btn.dataset.tpWeight || 0);
      document.querySelectorAll("[data-tp-weight]").forEach((el) => {
        const active = Number(el.dataset.tpWeight) === tpDraftWeight;
        el.classList.toggle("active", active);
        el.setAttribute("aria-pressed", active ? "true" : "false");
      });
    });
  });

  document.getElementById("btn-tp-drop")?.addEventListener("click", () => {
    if (!tpDraftPlatform) return showToast("Pick a platform first.", true);
    if (!TP_WEIGHTS.includes(tpDraftWeight)) return showToast("Pick a weight card (1–5).", true);
    tpChanging = false;
    sendAction({ type: "submit_answer", answer: { platform: tpDraftPlatform, weight: tpDraftWeight } });
  });

  document.getElementById("btn-tp-change")?.addEventListener("click", () => {
    const saved = room.tippingPoint?.myLoad;
    if (saved) {
      tpDraftPlatform = saved.platform || tpDraftPlatform;
      tpDraftWeight = Number(saved.weight || tpDraftWeight);
    }
    tpChanging = true;
    render();
  });

  document.querySelectorAll("[data-tp-more]").forEach((details) => {
    details.addEventListener("toggle", () => {
      const id = details.dataset.tpMore;
      if (!id) return;
      if (details.open) tpExpandedPlatforms.add(id);
      else tpExpandedPlatforms.delete(id);
    });
  });
}

function bindTippingPointSide(room) {
  document.getElementById("btn-tp-reveal")?.addEventListener("click", () => {
    sendAction({ type: "reveal_now" });
  });
  document.getElementById("btn-tp-next")?.addEventListener("click", () => {
    sendAction({ type: room.phase === "reveal" ? "lock_scores" : "next_round" });
  });
}
