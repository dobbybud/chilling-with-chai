// Two Thirds: pick a number from 0 to 100, closest to two thirds of the room average wins.

let twoThirdsDraft = 50;
let twoThirdsDraftKey = "";
let twoThirdsChanging = false;

function renderTwoThirdsRounds(room) {
  return `
    <div class="seg-group">
      <span class="field-label">Rounds</span>
      <div class="seg-buttons">
        ${[4, 6, 8, 10]
          .map(
            (val) => `<button class="seg-btn ${(room.settings.roundCount || 6) === val ? "active" : ""}" data-round-count="${val}">${val}</button>`
          )
          .join("")}
      </div>
    </div>`;
}

function twoThirdsRoundCard(room) {
  const info = room.twoThirds || {};
  return `
    <div class="cue-card tt-card">
      <div class="cue-card-eyebrow">Round ${room.round} of ${Math.max(room.round, info.totalRounds || 0)}${info.duplicatesCancel ? " · Duplicates cancel!" : ""}</div>
      <h2>Pick Your Number</h2>
      <p class="tt-note">Pick 0–100 · Closest to ⅔ of the room average wins</p>
      ${info.duplicatesCancel ? `<p class="tt-note">Rule twist active: duplicate picks cancel out!</p>` : ""}
    </div>`;
}

function twoThirdsStatus(room) {
  const locked = room.players.filter((p) => p.locked).length;
  return `
    <div class="status-header"><span>LOCKED IN</span><span>${locked} of ${room.players.length}</span></div>
    <div class="player-grid">
      ${room.players
        .map(
          (p) => `
        <div class="player-chip ${p.locked ? "locked" : ""} ${p.connected ? "" : "disconnected"}">
          <div class="avatar-dot" style="background:${esc(p.color)}">${esc(initials(p.name))}</div>
          <div class="player-meta">
            <div class="player-name">${esc(p.name)}</div>
            <div class="player-sub">${p.locked ? "Locked in ✓" : "Thinking..."}</div>
          </div>
        </div>`
        )
        .join("")}
    </div>`;
}

function twoThirdsPicker(me) {
  if (me.locked && !twoThirdsChanging) {
    return `
      <div class="locked-card">
        <div class="pill pill-round" role="status">Locked in: ${esc(me.answer)} — waiting for others…</div>
        <button id="btn-tt-change" class="btn btn-ghost">Change my number</button>
      </div>`;
  }
  return `
    <div class="tt-picker">
      <output class="tt-readout" id="tt-readout" for="tt-slider">${twoThirdsDraft}</output>
      <input id="tt-slider" class="tt-slider" type="range" min="0" max="100" step="1" value="${twoThirdsDraft}" aria-label="Your number, 0 to 100" />
      <div class="tt-steps">
        ${[-5, -1, 1, 5].map((step) => `<button class="btn btn-ghost" data-tt-step="${step}">${step > 0 ? "+" : "−"}${Math.abs(step)}</button>`).join("")}
      </div>
      <button id="btn-tt-lock" class="btn btn-gold btn-lg">Lock In Guess</button>
    </div>`;
}

function renderTwoThirdsWriting(room, key) {
  const me = getMe();
  return `
    <section class="stage-stack" data-tt-key="${esc(key)}">
      ${renderTimerMarkup(room)}
      ${twoThirdsRoundCard(room)}
      ${me ? twoThirdsPicker(me) : ""}
      <div class="status-strip" id="tt-status">${twoThirdsStatus(room)}</div>
      ${
        room.isHost
          ? `<div class="host-controls${room.players.length > 12 ? " host-controls-sticky" : ""}">
              <button id="btn-tt-reveal" class="btn btn-gold">Reveal Now</button>
            </div>`
          : ""
      }
    </section>`;
}

// Picks that sit close together share one pin with a count, so that 40 players stay readable.
function twoThirdsPins(guesses) {
  const pins = [];
  [...guesses]
    .sort((a, b) => a.guess - b.guess)
    .forEach((entry) => {
      const last = pins[pins.length - 1];
      if (last && entry.guess - last.from < 4) last.entries.push(entry);
      else pins.push({ from: entry.guess, entries: [entry] });
    });
  return pins.map((pin) => ({
    at: pin.entries.reduce((sum, e) => sum + e.guess, 0) / pin.entries.length,
    entries: pin.entries,
  }));
}

function twoThirdsNumberLine(result) {
  const label = (kind, value, text) =>
    `<div class="tt-label tt-label-${kind}" style="left:${value}%;transform:translateX(-${value}%)">${text}</div>`;
  return `
    <div class="tt-line" role="img" aria-label="Number line from 0 to 100. Average ${result.average}. Target ${result.target}.">
      <div class="tt-line-row">${label("average", result.average, `▼ Average ${result.average}`)}</div>
      <div class="tt-track">
        <div class="tt-mark tt-mark-average" style="left:${result.average}%"></div>
        <div class="tt-mark tt-mark-target" style="left:${result.target}%"></div>
        ${twoThirdsPins(result.guesses)
          .map((pin) => {
            const won = pin.entries.some((e) => e.points);
            const one = pin.entries.length === 1;
            return `<div class="tt-pin ${won ? "tt-pin-win" : ""}" style="left:${pin.at}%;${one ? `background:${esc(pin.entries[0].color)}` : ""}" title="${esc(
              pin.entries.map((e) => `${e.name}: ${e.guess}`).join(", ")
            )}">${one ? esc(initials(pin.entries[0].name)) : `×${pin.entries.length}`}</div>`;
          })
          .join("")}
      </div>
      <div class="tt-line-row">${label("target", result.target, `▲ ⅔ Target ${result.target}`)}</div>
      <div class="tt-scale"><span>0</span><span>50</span><span>100</span></div>
    </div>`;
}

function twoThirdsHeadline(result) {
  if (!result.guesses.length) return "No numbers this round";
  const winners = result.guesses.filter((e) => e.points);
  if (!winners.length) return "Everyone tied on duplicates — no points this round";
  const who =
    winners.length > 3
      ? `${winners.length} players win`
      : `${winners.map((e) => esc(e.name)).join(" & ")} ${winners.length > 1 ? "win" : "wins"}`;
  return `Target: ${result.target} · ${who} (+${winners[0].points})`;
}

function renderTwoThirdsResult(room) {
  const result = room.twoThirds?.result || { guesses: [], average: null, target: null };
  const last = room.phase === "reveal";
  return `
    <section class="stage-stack">
      <div class="reveal-banner" role="status">
        <div class="cue-card-eyebrow">Round Reveal · ${room.round} of ${Math.max(room.round, room.twoThirds?.totalRounds || 0)}${result.duplicatesCancel ? " · Duplicates cancel!" : ""}</div>
        <h2>${twoThirdsHeadline(result)}</h2>
      </div>
      ${result.guesses.length ? twoThirdsNumberLine(result) : ""}
      <div class="tt-guesses">
        ${result.guesses
          .map(
            (e) => `
          <div class="tt-guess ${e.points ? "tt-guess-win" : ""}">
            <div class="avatar-dot" style="background:${esc(e.color)}" aria-hidden="true">${esc(initials(e.name))}</div>
            <span class="tt-guess-name">${esc(e.name)}</span>
            <strong>${e.guess}</strong>
            ${e.points ? `<span class="tt-tag">+${e.points}</span>` : e.canceled ? `<span class="tt-tag">✕ Duplicate</span>` : ""}
          </div>`
          )
          .join("")}
      </div>
      ${renderLeaderboard(room)}
      <div class="host-controls${room.isHost ? " host-next" : ""}">
        ${
          room.isHost
            ? `<button id="btn-tt-next" class="btn btn-gold btn-lg">${last ? "Show Final Scores 🏆" : "Next Round →"}</button>`
            : `<span class="pill pill-round">Waiting for host...</span>`
        }
      </div>
    </section>`;
}

function renderTwoThirdsAwards(room) {
  const awards = room.twoThirds?.awards || [];
  if (!awards.length) return "";
  return `
    <div class="tt-guesses tt-awards">
      ${awards
        .map(
          (a) => `
        <div class="tt-guess">
          <div class="avatar-dot" style="background:${esc(a.color)}" aria-hidden="true">${esc(initials(a.name))}</div>
          <span class="tt-guess-name"><strong>🏅 ${esc(a.title)}: ${esc(a.name)}</strong><br />${esc(a.detail)}</span>
        </div>`
        )
        .join("")}
    </div>`;
}

function mountTwoThirds(root, room) {
  if (room.phase !== "writing") {
    twoThirdsChanging = false;
    root.innerHTML = renderTwoThirdsResult(room);
    document.getElementById("btn-tt-next")?.addEventListener("click", () =>
      sendAction({ type: room.phase === "reveal" ? "lock_scores" : "next_round" })
    );
    return;
  }
  const me = getMe();
  const draftKey = `${room.code}:${room.round}:${me?.id}`;
  if (draftKey !== twoThirdsDraftKey) {
    twoThirdsDraftKey = draftKey;
    twoThirdsDraft = me?.locked ? Number(me.answer) : 50;
    twoThirdsChanging = false;
  }
  const view = !me ? "watch" : me.locked && !twoThirdsChanging ? `locked${me.answer}` : "pick";
  const key = `${draftKey}:${view}:${room.isHost}:${room.players.length > 12}`;
  // While someone is picking, other players' lock-ins must not rebuild the slider under their finger.
  if (root.querySelector("[data-tt-key]")?.dataset.ttKey === key) {
    document.getElementById("tt-status").innerHTML = twoThirdsStatus(room);
    return;
  }
  root.innerHTML = renderTwoThirdsWriting(room, key);
  const slider = document.getElementById("tt-slider");
  const setDraft = (value) => {
    twoThirdsDraft = Math.max(0, Math.min(100, Math.round(Number(value))));
    slider.value = twoThirdsDraft;
    document.getElementById("tt-readout").textContent = twoThirdsDraft;
  };
  slider?.addEventListener("input", () => setDraft(slider.value));
  root.querySelectorAll("[data-tt-step]").forEach((btn) =>
    btn.addEventListener("click", () => setDraft(twoThirdsDraft + Number(btn.dataset.ttStep)))
  );
  document.getElementById("btn-tt-lock")?.addEventListener("click", () => {
    twoThirdsChanging = false;
    sendAction({ type: "submit_answer", answer: String(twoThirdsDraft) });
  });
  document.getElementById("btn-tt-change")?.addEventListener("click", () => {
    twoThirdsChanging = true;
    render();
  });
  document.getElementById("btn-tt-reveal")?.addEventListener("click", () => sendAction({ type: "reveal_now" }));
}
