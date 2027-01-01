// The server sends only projected faces until the round is revealed.
let cubeCountViewKey = "";

function renderCubeStack(faces) {
  const points = faces.flatMap(([, corners]) => corners);
  const xs = points.map(([x]) => x);
  const ys = points.map(([, y]) => y);
  const left = Math.min(...xs) - 3;
  const top = Math.min(...ys) - 3;
  const width = Math.max(...xs) - left + 3;
  const height = Math.max(...ys) - top + 3;
  const polygons = faces.map(([side, corners]) =>
    `<polygon class="cube-face-${side}" points="${corners.map((point) => point.join(",")).join(" ")}" />`
  ).join("");
  return `<svg class="cube-stack" viewBox="${left} ${top} ${width} ${height}" role="img"
    aria-label="Isometric cube stack">${polygons}</svg>`;
}

function renderCubePad() {
  return `<form id="cube-guess-form">
    <label class="sr-only" for="cube-guess">Your count</label>
    <input id="cube-guess" class="cube-guess" autocomplete="off" inputmode="none" maxlength="3" placeholder="Your count" />
    <div class="cube-pad" role="group" aria-label="Number pad">
      ${"123456789".split("").map((digit) => `<button type="button" class="btn btn-ghost" data-cube-digit="${digit}">${digit}</button>`).join("")}
      <button type="button" class="btn btn-ghost" data-cube-digit="0">0</button>
      <button type="button" class="btn btn-ghost cube-delete" data-cube-digit="delete" aria-label="Delete digit">⌫</button>
    </div>
    <button class="btn btn-gold btn-lg" type="submit">Lock In Count</button>
  </form>`;
}

function bindCubePad(round) {
  const form = document.getElementById("cube-guess-form");
  if (!form) return;
  const input = document.getElementById("cube-guess");
  input.addEventListener("input", () => { input.value = input.value.replace(/[^0-9]/g, "").slice(0, 3); });
  form.querySelectorAll("[data-cube-digit]").forEach((button) => {
    button.addEventListener("click", () => {
      const digit = button.dataset.cubeDigit;
      input.value = digit === "delete" ? input.value.slice(0, -1) : (input.value + digit).slice(0, 3);
    });
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const guess = Number(input.value);
    if (guess < 1 || guess > 125) {
      showToast("Enter a count from 1 to 125.", true);
      return;
    }
    const submit = form.querySelector('[type="submit"]');
    submit.disabled = true;
    await sendAction({ type: "submit_answer", answer: input.value, round });
    submit.disabled = false;
  });
}

function renderCubeReveal(room, puzzle, stack, me) {
  const grid = puzzle.columnHeights;
  const last = room.phase === "reveal";
  return `
    <h2>Exact Count: ${puzzle.exactTotal} cubes</h2>
    ${room.isHost
      ? `<button id="cube-next" class="btn btn-gold btn-lg">${last ? "Show Final Scores" : "Next Round"}</button>`
      : "<p>Waiting for the host…</p>"}
    ${me ? `<p>${me.locked ? `Your count: ${esc(me.answer)} · +${me.lastDelta} points` : "You didn’t lock in a count."}</p>` : ""}
    <div class="cube-breakdown">
      ${stack}
      <table class="cube-heights" aria-label="Top-down column heights">
        <caption>Column heights</caption>
        <tbody>${grid.map((row) => `<tr>${row.map((height) => `<td>${height}</td>`).join("")}</tr>`).join("")}</tbody>
      </table>
    </div>
    <ul class="cube-results">${room.players.map((player) => `<li><strong>${esc(player.name)}</strong>
      <span>${player.locked ? `${esc(player.answer)} cubes · +${player.lastDelta}` : "No count"}${player.lastSpeedBonus ? " · Fastest exact (+1 bonus)" : ""} · ${player.score} total</span>
    </li>`).join("")}</ul>`;
}

function mountCubeCount(root, room) {
  const me = getMe();
  const writing = room.phase === "writing";
  const puzzle = room.currentPrompt;
  const key = JSON.stringify([
    room.code, room.round, room.phase, Boolean(me), Boolean(me?.locked), room.isHost, puzzle.faces,
  ]);
  if (!writing || cubeCountViewKey !== key || !document.getElementById("cube-stage")) {
    const stack = renderCubeStack(puzzle.faces);
    cubeCountViewKey = key;
    root.innerHTML = `<section id="cube-stage" class="panel-card cube-stage ${me && writing ? "cube-player" : "cube-display"}">
      <div class="cube-round"><span class="pill pill-round">Round ${room.round} of ${room.settings.roundCount} · ${puzzle.difficulty}</span>
        ${writing ? renderTimerMarkup(room) : ""}</div>
      ${writing ? `<h2>Count Every Cube</h2>
        <p>Include hidden cubes holding up the stack.</p>
        ${stack}
        ${me && !me.locked ? renderCubePad() : ""}
        ${me?.locked ? `<p role="status">Locked in: ${esc(me.answer)} · Waiting for others…</p>` : ""}
        <p id="cube-progress" aria-live="polite"></p>
        ${room.isHost ? `<button id="cube-reveal" class="btn ${me && !me.locked ? "btn-ghost" : "btn-gold"} btn-lg">Reveal Answer</button>` : ""}`
        : renderCubeReveal(room, puzzle, stack, me)}
    </section>`;
    bindCubePad(room.round);
    document.getElementById("cube-reveal")?.addEventListener("click", () => sendAction({ type: "reveal_now" }));
    document.getElementById("cube-next")?.addEventListener("click", () =>
      sendAction({ type: room.phase === "reveal" ? "lock_scores" : "next_round" })
    );
  }
  const progress = document.getElementById("cube-progress");
  if (progress) {
    const locked = room.players.filter((player) => player.locked).length;
    const message = `${locked} of ${room.players.length} locked in`;
    if (progress.textContent !== message) progress.textContent = message;
  }
}
