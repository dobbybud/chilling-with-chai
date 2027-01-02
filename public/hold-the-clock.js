// Hold the Clock: blind time-bank bidding. Remaining clocks stay secret until finished.

let htcMountKey = "";
let htcRoundKey = "";
let htcRoundStartedAt = null;
let htcTapMode = false;
let htcSitOutRound = "";
let htcLocalHolding = false;
let htcLocalStartClientMs = 0;
let htcLocalStartBankMs = 0;
let htcHoldInterval = null;
let htcActivePointerId = null;
let htcHeldKey = "";
let htcHoldSeq = 0;
let htcStartInFlight = false;
let htcPendingRelease = false;

function formatClockMs(ms) {
  const safe = Math.max(0, Math.ceil((Number(ms) || 0) / 1000));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

function formatBidTenths(ms) {
  const safe = Math.max(0, Number(ms) || 0);
  return `${(safe / 1000).toFixed(1)}s`;
}

function stopHoldTheClockLoop() {
  if (htcHoldInterval) {
    clearInterval(htcHoldInterval);
    htcHoldInterval = null;
  }
}

function resetHoldTheClockLocalState() {
  htcHoldSeq += 1;
  htcLocalHolding = false;
  htcActivePointerId = null;
  htcHeldKey = "";
  htcRoundStartedAt = null;
  htcMountKey = "";
  if (htcStartInFlight) {
    htcPendingRelease = true;
  } else {
    htcPendingRelease = false;
  }
  stopHoldTheClockLoop();
}

function htcOnWindowKeyUp(e) {
  if (!htcHeldKey || e.key !== htcHeldKey) return;
  htcHeldKey = "";
  if (!htcTapMode && (htcLocalHolding || htcStartInFlight)) {
    e.preventDefault();
    htcReleaseHold();
  }
}

if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
  window.addEventListener("keyup", htcOnWindowKeyUp);
}

function renderHoldTheClockSettings(room) {
  const s = room.settings || {};
  const roundCount = Number(s.roundCount || 7);
  const bankSec = Number(s.timeBankSeconds || 120);
  return `
    <div class="seg-group">
      <span class="field-label">Rounds</span>
      <div class="seg-buttons">
        ${[5, 7, 9]
          .map((val) => `<button class="seg-btn ${roundCount === val ? "active" : ""}" data-round-count="${val}">${val}</button>`)
          .join("")}
      </div>
    </div>
    <div class="seg-group">
      <span class="field-label">Time Bank</span>
      <div class="seg-buttons seg-buttons-wrap">
        ${[
          { v: 60, label: "1:00" },
          { v: 90, label: "1:30" },
          { v: 120, label: "2:00" },
          { v: 180, label: "3:00" },
        ]
          .map((opt) => `<button class="seg-btn ${bankSec === opt.v ? "active" : ""}" data-htc-bank="${opt.v}">${opt.label}</button>`)
          .join("")}
      </div>
    </div>`;
}

function holdTheClockSettingsLabel(room) {
  const s = room.settings || {};
  const rounds = Number(s.roundCount || 7);
  const bank = formatClockMs(Number(s.timeBankSeconds || 120) * 1000);
  const timerSec = Number(s.timerSeconds || 45);
  return `${rounds} rounds · ${bank} bank · ${timerSec}s window`;
}

function htcSyncLocalReadout() {
  const bankEl = document.getElementById("htc-bank-readout");
  const liveEl = document.getElementById("htc-bid-live");
  if (!bankEl || !htcLocalHolding) return;
  const elapsed = Math.max(0, Date.now() - htcLocalStartClientMs);
  const capped = Math.min(htcLocalStartBankMs, elapsed);
  const remain = Math.max(0, htcLocalStartBankMs - capped);
  bankEl.textContent = remain <= 0 ? "0:00 left" : `${formatClockMs(remain)} left`;
  bankEl.classList.toggle("is-empty", remain <= 0);
  if (liveEl) {
    liveEl.textContent = remain <= 0 ? "Time bank empty" : `Holding: ${formatBidTenths(capped)}`;
  }
  if (remain <= 0) {
    htcReleaseHold();
  }
}

function startHoldTheClockLoop() {
  stopHoldTheClockLoop();
  htcHoldInterval = setInterval(htcSyncLocalReadout, 100);
}

function htcApplyPrivateState(myState) {
  if (!state.room || state.room.template !== "hold-the-clock" || !myState) return;
  if (!state.room.holdTheClock) return;
  state.room.holdTheClock.myState = myState;
  const bankEl = document.getElementById("htc-bank-readout");
  const liveEl = document.getElementById("htc-bid-live");
  if (myState.isHolding) {
    htcLocalHolding = true;
    htcLocalStartClientMs = Date.now() - (Number(myState.currentBidMs) || 0);
    htcLocalStartBankMs = (Number(myState.remainingMs) || 0) + (Number(myState.currentBidMs) || 0);
    startHoldTheClockLoop();
  } else {
    htcLocalHolding = false;
    htcActivePointerId = null;
    htcHeldKey = "";
    stopHoldTheClockLoop();
    if (bankEl && myState.remainingMs !== null && myState.remainingMs !== undefined) {
      bankEl.textContent = myState.remainingMs <= 0 ? "0:00 left" : `${formatClockMs(myState.remainingMs)} left`;
      bankEl.classList.toggle("is-empty", myState.remainingMs <= 0);
    }
    if (liveEl) {
      liveEl.textContent = myState.hasBid ? `Bid saved: ${formatBidTenths(myState.currentBidMs)}` : "";
    }
  }
}

async function htcStartHold() {
  const room = state.room;
  if (!room || room.template !== "hold-the-clock" || room.phase !== "writing") return;
  const mine = room.holdTheClock?.myState || {};
  if (htcStartInFlight || htcLocalHolding || mine.isHolding || mine.hasBid || mine.outOfTime || (mine.remainingMs ?? 0) <= 0) return;
  const seq = ++htcHoldSeq;
  htcStartInFlight = true;
  htcPendingRelease = false;
  htcSitOutRound = "";
  htcLocalHolding = true;
  htcLocalStartBankMs = Number(mine.remainingMs) || 0;
  htcLocalStartClientMs = Date.now();
  startHoldTheClockLoop();
  const btn = document.getElementById("btn-htc-hold");
  if (btn) {
    btn.classList.remove("btn-gold");
    btn.classList.add("btn-teal", "is-holding");
    btn.setAttribute("aria-pressed", "true");
    btn.textContent = "Release to Stop";
  }
  const hint = document.getElementById("htc-hold-hint");
  if (hint) hint.textContent = htcTapMode ? "Tap again to release your bid." : "Keep holding, then release to stop your bid.";
  const sitOutBtn = document.getElementById("btn-htc-sitout");
  if (sitOutBtn) sitOutBtn.textContent = "Save my clock";
  const res = await sendAction({ type: "htc_hold_start" });
  htcStartInFlight = false;
  const shouldReleaseNow = htcPendingRelease || seq !== htcHoldSeq || !htcLocalHolding;
  htcPendingRelease = false;
  if (!res || !res.ok) {
    htcLocalHolding = false;
    htcActivePointerId = null;
    htcHeldKey = "";
    stopHoldTheClockLoop();
    const curMine = state.room?.holdTheClock?.myState || {};
    if (btn && !curMine.hasBid && !curMine.outOfTime) btn.disabled = false;
    render();
    return;
  }
  if (shouldReleaseNow) {
    // Player released (or round changed/paused) while htc_hold_start was in flight.
    htcLocalHolding = false;
    htcActivePointerId = null;
    htcHeldKey = "";
    stopHoldTheClockLoop();
    const endRes = await sendAction({ type: "htc_hold_end" });
    if (endRes && !endRes.resolved && endRes.myState) {
      htcApplyPrivateState(endRes.myState);
      render();
    } else if (res.myState && (!endRes || !endRes.resolved)) {
      render();
    }
    return;
  }
  if (res.myState) {
    htcApplyPrivateState(res.myState);
    if (!htcLocalHolding) render();
  }
}

async function htcReleaseHold() {
  if (!htcLocalHolding && !htcStartInFlight && !state.room?.holdTheClock?.myState?.isHolding) return;
  htcLocalHolding = false;
  htcActivePointerId = null;
  htcHeldKey = "";
  stopHoldTheClockLoop();
  if (htcStartInFlight) {
    // Defer htc_hold_end until htc_hold_start settles so end never races ahead of start.
    htcPendingRelease = true;
    const btn = document.getElementById("btn-htc-hold");
    if (btn) {
      btn.setAttribute("aria-pressed", "false");
      btn.textContent = "Stopping bid…";
      btn.disabled = true;
    }
    return;
  }
  const res = await sendAction({ type: "htc_hold_end" });
  if (res && !res.resolved && res.myState) {
    htcApplyPrivateState(res.myState);
    render();
  }
}

function renderHoldTheClockTvHolding(room) {
  const htc = room.holdTheClock || {};
  const total = Math.max(room.round || 1, Number(htc.totalRounds || room.settings?.roundCount || 7));
  return `
    <section class="htc-stage">
      <div class="panel-card htc-card">
        <div class="htc-tv-code" aria-label="Room code ${esc(room.code)}">ROOM ${esc(room.code)}</div>
        <h1 class="htc-title">Round ${room.round} of ${total} · Bidding Live</h1>
        <div class="htc-tv-timer">${renderTimerMarkup(room)}</div>
        <p class="htc-hold-hint">Bids and remaining clocks stay secret until the final screen.</p>
        ${
          room.isHost
            ? `<button id="btn-htc-end-round" class="btn btn-gold btn-lg">End Round</button>`
            : `<span class="pill pill-round" role="status">Waiting for host…</span>`
        }
      </div>
    </section>`;
}

function renderHoldTheClockPlayerHolding(room) {
  const htc = room.holdTheClock || {};
  const total = Math.max(room.round || 1, Number(htc.totalRounds || room.settings?.roundCount || 7));
  const mine = htc.myState || {};
  const remMs = mine.remainingMs ?? Number(htc.timeBankSeconds || 120) * 1000;
  const isHolding = Boolean(htcLocalHolding || mine.isHolding);
  const outOfTime = Boolean(mine.outOfTime || (remMs <= 0 && !isHolding));
  const hasBid = Boolean(mine.hasBid && !isHolding);
  const roundKey = `${room.code}:${room.round}`;
  const sittingOut = htcSitOutRound === roundKey && !hasBid && !isHolding && !outOfTime;

  let buttonLabel = "Hold to Bid";
  let buttonClass = "btn btn-gold htc-hold-btn";
  let disabled = false;
  let statusLine = htcTapMode
    ? "Tap once to start holding, tap again to release — or wait to save time"
    : "Tap and hold to bid, or wait to save time";
  let liveLine = "";

  if (isHolding) {
    buttonLabel = "Release to Stop";
    buttonClass = "btn btn-teal htc-hold-btn is-holding";
    statusLine = htcTapMode ? "Tap again to release your bid." : "Keep holding, then release to stop your bid.";
    liveLine = `Holding: ${formatBidTenths(mine.currentBidMs || 0)}`;
  } else if (outOfTime) {
    buttonLabel = "Time bank empty";
    buttonClass = "btn btn-ghost htc-hold-btn";
    disabled = true;
    statusLine = "Time bank empty — cheering from the sidelines";
  } else if (hasBid) {
    buttonLabel = "Bid locked in";
    buttonClass = "btn btn-ghost htc-hold-btn";
    disabled = true;
    statusLine = "Waiting for host…";
    liveLine = `Bid saved: ${formatBidTenths(mine.currentBidMs || 0)}`;
  } else if (sittingOut) {
    statusLine = "Saving your clock this round";
  }

  return `
    <section class="htc-stage">
      <div class="panel-card htc-card">
        <span class="pill pill-round">Round ${room.round} of ${total}</span>
        <div class="htc-bank-wrap">
          <span class="htc-bank-label">Your secret clock</span>
          <div id="htc-bank-readout" class="htc-bank-readout ${outOfTime ? "is-empty" : ""}">${remMs <= 0 ? "0:00 left" : `${formatClockMs(remMs)} left`}</div>
          <div id="htc-bid-live" class="htc-bid-live" aria-live="off">${esc(liveLine)}</div>
        </div>
        <div class="htc-tv-timer">${renderTimerMarkup(room)}</div>
        <div class="htc-hold-zone">
          <button
            id="btn-htc-hold"
            type="button"
            class="${buttonClass}"
            aria-pressed="${isHolding ? "true" : "false"}"
            ${disabled ? "disabled" : ""}
          >${esc(buttonLabel)}</button>
          <p id="htc-hold-hint" class="htc-hold-hint" role="status">${esc(statusLine)}</p>
          ${
            !disabled
              ? `<div class="htc-secondary-actions">
                  <button id="btn-htc-mode" type="button" class="btn btn-ghost btn-sm" aria-pressed="${htcTapMode ? "true" : "false"}">${htcTapMode ? "Switch to hold mode" : "Use tap-to-hold"}</button>
                  <button id="btn-htc-sitout" type="button" class="btn btn-ghost btn-sm">${sittingOut ? "I might bid" : "Save my clock"}</button>
                </div>`
              : ""
          }
        </div>
      </div>
      ${
        room.isHost
          ? `<div class="htc-host-host-player">
              <button id="btn-htc-end-round" type="button" class="btn btn-ghost btn-sm">End Round</button>
            </div>`
          : ""
      }
    </section>`;
}

function htcWinnerSentence(room, result) {
  if (!result || result.noBids || !result.winners?.length) {
    return "No bids this round.";
  }
  const names = result.winners.map((w) => w.name);
  if (names.length === 1) return `${names[0]} won Round ${result.round || room.round}!`;
  if (names.length === 2) return `${names[0]} & ${names[1]} tied Round ${result.round || room.round}!`;
  if (names.length <= 4) {
    return `${names.slice(0, -1).join(", ")} & ${names[names.length - 1]} tied Round ${result.round || room.round}!`;
  }
  return `${names.length} players tied Round ${result.round || room.round}!`;
}

function renderHoldTheClockReveal(room) {
  const htc = room.holdTheClock || {};
  const total = Math.max(room.round || 1, Number(htc.totalRounds || room.settings?.roundCount || 7));
  const result = htc.result || { round: room.round, winners: [], noBids: true };
  const me = getMe();
  const mine = htc.myState || {};
  const isLast = room.phase === "reveal" || Boolean(htc.isLastRound);
  const headline = htcWinnerSentence(room, result);
  let myNote = "";
  if (me && mine.remainingMs !== null && mine.remainingMs !== undefined) {
    const bankText = mine.remainingMs <= 0 ? "0:00 left" : `${formatClockMs(mine.remainingMs)} left`;
    const bidPart = mine.hasBid ? `You bid ${formatBidTenths(mine.currentBidMs)}` : "You saved your clock";
    myNote = `<div class="htc-private-note ${mine.wonLastRound ? "is-win" : ""}" role="status">${mine.wonLastRound ? "★ +1 point · " : ""}${esc(bidPart)} · ${esc(bankText)}</div>`;
  }
  return `
    <section class="htc-stage">
      <div class="panel-card htc-card">
        <span class="pill pill-round">Round ${room.round} of ${total}</span>
        <div class="cue-card-eyebrow">Round Winner</div>
        <h1 class="htc-reveal-winner">${esc(headline)}</h1>
        ${myNote}
      </div>
      <div class="htc-standings-wrap">${renderLeaderboard(room)}</div>
      <div class="host-controls${room.isHost ? " host-next" : ""}">
        ${
          room.isHost
            ? `<button id="btn-htc-next" type="button" class="btn btn-gold btn-lg">${isLast ? "Show Final Time Breakdown" : "Next Round"}</button>`
            : `<span class="pill pill-round" role="status">Waiting for host…</span>`
        }
      </div>
    </section>`;
}

function renderHoldTheClockBreakdown(room) {
  const rows = room.holdTheClock?.finalBreakdown || [];
  if (!rows.length) return "";
  return `
    <div class="panel-card htc-breakdown-card">
      <h2 class="htc-breakdown-title">Final Time Breakdown</h2>
      <div class="htc-breakdown-scroll">
        ${rows
          .map(
            (row) => `
          <div class="htc-breakdown-row">
            <div class="htc-breakdown-head">
              <div class="htc-breakdown-player">
                <span class="avatar-dot" style="background:${esc(row.color)}" aria-hidden="true">${esc(initials(row.name))}</span>
                <span class="htc-breakdown-name">${esc(row.name)}</span>
              </div>
              <div class="htc-breakdown-stats">
                <span><strong>${esc(String(row.score))}</strong> pts</span>
                <span><strong>${esc(formatClockMs(row.remainingMs))}</strong> left</span>
                <span>${esc(formatClockMs(row.usedMs))} used</span>
              </div>
            </div>
            <div class="htc-round-chips">
              ${(row.rounds || [])
                .map(
                  (r) => `<span class="htc-round-chip${r.won ? " is-win" : ""}">R${r.round}: ${esc(formatBidTenths(r.bidMs))}${r.won ? " ★" : ""}</span>`
                )
                .join("")}
            </div>
          </div>`
          )
          .join("")}
      </div>
    </div>`;
}

function mountHoldTheClock(root, room) {
  const me = getMe();
  const htc = room.holdTheClock || {};
  const mine = htc.myState || {};
  const writing = room.phase === "writing";
  const roundKey = `${room.code}:${room.round}`;
  const roundStartedAt = writing ? (htc.roundStartedAt ?? null) : null;
  if (htcRoundKey !== roundKey) {
    htcRoundKey = roundKey;
    htcRoundStartedAt = roundStartedAt;
    htcLocalHolding = Boolean(writing && mine.isHolding);
    htcActivePointerId = null;
    htcHeldKey = "";
    if (!htcLocalHolding) stopHoldTheClockLoop();
  } else if (writing && htcRoundStartedAt !== null && roundStartedAt !== htcRoundStartedAt) {
    // Same round number was dealt again after waiting for players.
    htcRoundStartedAt = roundStartedAt;
    htcSitOutRound = "";
    htcLocalHolding = Boolean(mine.isHolding);
    htcActivePointerId = null;
    htcHeldKey = "";
    if (!htcLocalHolding) stopHoldTheClockLoop();
  } else {
    htcRoundStartedAt = roundStartedAt;
  }

  if (writing && mine.isHolding && !htcLocalHolding) {
    htcLocalHolding = true;
    htcLocalStartClientMs = Date.now() - (Number(mine.currentBidMs) || 0);
    htcLocalStartBankMs = (Number(mine.remainingMs) || 0) + (Number(mine.currentBidMs) || 0);
    startHoldTheClockLoop();
  } else if (
    htcLocalHolding &&
    (!writing || (!htcStartInFlight && !mine.isHolding && (mine.hasBid || mine.outOfTime)))
  ) {
    htcLocalHolding = false;
    htcActivePointerId = null;
    htcHeldKey = "";
    stopHoldTheClockLoop();
  }

  const holdingKey = writing
    ? [
        roundKey,
        "writing",
        Boolean(me),
        Boolean(room.isHost),
        Boolean(mine.hasBid && !mine.isHolding && !htcLocalHolding),
        Boolean(mine.outOfTime),
      ].join(":")
    : [
        roundKey,
        room.phase,
        Boolean(me),
        Boolean(room.isHost),
        room.players.length,
        htcWinnerSentence(room, htc.result),
        room.players.map((p) => `${p.id}:${p.score}:${p.name}`).join(","),
      ].join(":");

  if (htcMountKey === holdingKey && root.querySelector(".htc-stage")) {
    // Keep active hold and button DOM node intact across SSE updates, sit-out, and tap-mode toggles.
    if (writing && me) {
      const btn = document.getElementById("btn-htc-hold");
      const hint = document.getElementById("htc-hold-hint");
      const modeBtn = document.getElementById("btn-htc-mode");
      const sitOutBtn = document.getElementById("btn-htc-sitout");
      const isHolding = Boolean(htcLocalHolding || mine.isHolding);
      const sittingOut = htcSitOutRound === roundKey && !mine.hasBid && !isHolding && !mine.outOfTime;
      if (btn && !btn.disabled) {
        btn.classList.toggle("btn-teal", isHolding);
        btn.classList.toggle("is-holding", isHolding);
        btn.classList.toggle("btn-gold", !isHolding);
        btn.setAttribute("aria-pressed", isHolding ? "true" : "false");
        btn.textContent = isHolding ? "Release to Stop" : "Hold to Bid";
      }
      if (hint) {
        hint.textContent = isHolding
          ? htcTapMode
            ? "Tap again to release your bid."
            : "Keep holding, then release to stop your bid."
          : sittingOut
          ? "Saving your clock this round"
          : htcTapMode
          ? "Tap once to start holding, tap again to release — or wait to save time"
          : "Tap and hold to bid, or wait to save time";
      }
      if (modeBtn) {
        modeBtn.setAttribute("aria-pressed", htcTapMode ? "true" : "false");
        modeBtn.textContent = htcTapMode ? "Switch to hold mode" : "Use tap-to-hold";
      }
      if (sitOutBtn) {
        sitOutBtn.textContent = sittingOut ? "I might bid" : "Save my clock";
      }
      if (!isHolding) {
        const bankEl = document.getElementById("htc-bank-readout");
        if (bankEl && mine.remainingMs !== null && mine.remainingMs !== undefined) {
          bankEl.textContent = mine.remainingMs <= 0 ? "0:00 left" : `${formatClockMs(mine.remainingMs)} left`;
          bankEl.classList.toggle("is-empty", mine.remainingMs <= 0);
        }
        const liveEl = document.getElementById("htc-bid-live");
        if (liveEl) {
          liveEl.textContent = mine.hasBid ? `Bid saved: ${formatBidTenths(mine.currentBidMs || 0)}` : "";
        }
      }
    }
    return;
  }

  htcMountKey = holdingKey;
  if (writing) {
    root.innerHTML = me ? renderHoldTheClockPlayerHolding(room) : renderHoldTheClockTvHolding(room);
  } else {
    root.innerHTML = renderHoldTheClockReveal(room);
  }
  bindHoldTheClockEvents(room);
}

function bindHoldTheClockEvents(room) {
  document.getElementById("btn-htc-end-round")?.addEventListener("click", () => sendAction({ type: "reveal_now" }));
  document.getElementById("btn-htc-next")?.addEventListener("click", () => {
    sendAction({ type: room.phase === "reveal" ? "lock_scores" : "next_round" });
  });
  document.getElementById("btn-htc-mode")?.addEventListener("click", () => {
    htcTapMode = !htcTapMode;
    render();
  });
  document.getElementById("btn-htc-sitout")?.addEventListener("click", () => {
    if (htcLocalHolding || state.room?.holdTheClock?.myState?.isHolding) return;
    const key = `${room.code}:${room.round}`;
    htcSitOutRound = htcSitOutRound === key ? "" : key;
    render();
  });

  const holdBtn = document.getElementById("btn-htc-hold");
  if (!holdBtn || holdBtn.disabled) return;

  holdBtn.addEventListener("contextmenu", (e) => e.preventDefault());

  holdBtn.addEventListener("pointerdown", (e) => {
    if (e.button !== undefined && e.button !== 0 && e.pointerType === "mouse") return;
    if (htcTapMode) return;
    e.preventDefault();
    htcActivePointerId = e.pointerId;
    if (holdBtn.setPointerCapture) {
      try {
        holdBtn.setPointerCapture(e.pointerId);
      } catch {
        // Ignore if capture is unsupported by browser/synthetic events.
      }
    }
    htcStartHold();
  });

  const finishPointer = (e) => {
    if (htcTapMode) return;
    if (htcActivePointerId !== null && e.pointerId !== undefined && e.pointerId !== htcActivePointerId) return;
    htcReleaseHold();
  };
  holdBtn.addEventListener("pointerup", finishPointer);
  holdBtn.addEventListener("pointercancel", finishPointer);

  holdBtn.addEventListener("click", (e) => {
    if (htcTapMode) {
      e.preventDefault();
      if (htcLocalHolding || state.room?.holdTheClock?.myState?.isHolding) htcReleaseHold();
      else htcStartHold();
    } else if (e.detail === 0 && e.isTrusted) {
      // Allow assistive-tech click activation when keydown did not already handle Space/Enter.
      e.preventDefault();
      if (htcLocalHolding || state.room?.holdTheClock?.myState?.isHolding) htcReleaseHold();
      else htcStartHold();
    }
  });

  holdBtn.addEventListener("keydown", (e) => {
    if (e.key !== " " && e.key !== "Enter") return;
    if (e.repeat) {
      e.preventDefault();
      return;
    }
    if (htcTapMode) return;
    e.preventDefault();
    htcHeldKey = e.key;
    htcStartHold();
  });

  holdBtn.addEventListener("keyup", (e) => {
    if (e.key !== " " && e.key !== "Enter") return;
    if (htcTapMode) return;
    e.preventDefault();
    htcHeldKey = "";
    htcReleaseHold();
  });

  holdBtn.addEventListener("blur", () => {
    htcHeldKey = "";
    if (!htcTapMode && htcLocalHolding) htcReleaseHold();
  });
}
