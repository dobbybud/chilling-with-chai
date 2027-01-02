// Today's Shooting Stars, on its own page (/daily). The browser keeps only the stars and points of the day.
(() => {
  const STORAGE_KEY = "chai_daily_v1";
  const MAX_STARS = 6;
  const root = document.getElementById("daily-game");
  const after = document.getElementById("daily-after");
  const pad = (n) => String(n).padStart(2, "0");
  const now = new Date();
  const today = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  const dayName = now.toLocaleDateString("en-US", { month: "short", day: "numeric" });

  const TIER_ICONS = {
    supernova: "🌟",
    interplanetary: "🪐",
    lunar: "🌙",
    low_orbit: "🛰️",
    stratosphere: "✈️",
    liftoff: "☁️",
    scrubbed: "💨",
  };
  const TIER_CHIPS = [
    ["liftoff", "Liftoff", "+10"],
    ["stratosphere", "Stratosphere", "+15"],
    ["low_orbit", "Low Orbit", "+30"],
    ["lunar", "Lunar", "+60"],
    ["interplanetary", "Interplanetary", "+85"],
    ["supernova", "Supernova!", "+100"],
  ];

  let prompts = [];
  let results = loadResults();
  let activeLaunch = null;

  function stopLaunch() {
    if (activeLaunch) {
      activeLaunch.destroy();
      activeLaunch = null;
    }
  }

  function reducedMotion() {
    return Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }

  function loadResults() {
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
      return saved.date === today && Array.isArray(saved.results) ? saved.results : [];
    } catch {
      return [];
    }
  }

  function saveResults() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify({ date: today, results }));
    } catch {}
  }

  function el(tag, attributes = {}, ...children) {
    const node = document.createElement(tag);
    Object.entries(attributes).forEach(([name, value]) => node.setAttribute(name, value));
    node.append(...children);
    return node;
  }

  const starRow = (stars) => "⭐".repeat(stars) + "☆".repeat(MAX_STARS - stars);
  const total = () => results.reduce((sum, r) => sum + r.points, 0);

  function starsOf(stars) {
    return el("span", { class: "daily-stars", role: "img", "aria-label": `${stars} of ${MAX_STARS} stars` }, starRow(stars));
  }

  function shareText() {
    return [
      `🚀 Today's Shooting Stars, ${dayName}`,
      ...results.map((r, i) => `${i + 1}. ${starRow(r.stars)}`),
      `${total()} of ${prompts.length * 100} points`,
      `Try today's three. Free, no app: ${root.dataset.shareUrl}`,
    ].join("\n");
  }

  function showPrompt() {
    stopLaunch();
    const index = results.length;
    const prompt = prompts[index];
    const tierStrip = el(
      "div",
      { class: "ss-tier-strip", "aria-label": "Space launch altitude tiers" },
      ...TIER_CHIPS.map(([tid, label, pts]) =>
        el("span", { class: `ss-tier-chip tier-${tid}` }, `${label} `, el("strong", {}, pts))
      )
    );
    const promptCard = el(
      "div",
      { class: "ss-prompt-card daily-prompt-card" },
      el(
        "div",
        { class: "ss-prompt-meta" },
        el("span", { class: "ss-cat-pill" }, `🌠 ${prompt.category || "Shooting Stars"}`),
        el("span", { class: "ss-spell-note" }, "✨ Auto Spell-Check On")
      ),
      el("h2", { class: "ss-prompt-title" }, prompt.text),
      ...(prompt.hint ? [el("p", { class: "ss-prompt-hint" }, prompt.hint)] : []),
      tierStrip
    );
    const input = el("input", {
      id: "daily-answer", class: "daily-input", type: "text", maxlength: "48", autocomplete: "off",
      placeholder: "Type your most obscure valid answer...", "aria-label": "Your answer",
    });
    const button = el("button", { type: "submit", class: "seo-btn-primary" }, "🚀 Lock In Launch");
    const status = el("p", { class: "seo-status", role: "status" });
    const form = el("form", { class: "daily-form" }, input, button);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const answer = input.value.trim();
      if (!answer) return;
      button.disabled = true;
      status.textContent = "Checking your answer…";
      const result = await sendAnswer(index, answer);
      if (result.checked) {
        const wasStart = results.length === 0;
        results.push({ stars: result.stars, points: result.points });
        saveResults();
        if (wasStart) {
          try {
            sessionStorage.setItem("chai_from_daily_v1", "1");
          } catch {}
          window.ChaiTrackEvent?.("daily_start", { gameId: "starshot" });
        }
        if (results.length === prompts.length) {
          window.ChaiTrackEvent?.("daily_complete", { gameId: "starshot" });
        }
        showResult(result, prompt);
        return;
      }
      button.disabled = false;
      status.textContent = result.error || "We could not check that answer just now. Try again, or give another one.";
    });
    root.replaceChildren(
      el("p", { class: "daily-step" }, `Prompt ${index + 1} of ${prompts.length}`),
      promptCard,
      form,
      status
    );
    if (index) input.focus();
  }

  async function sendAnswer(index, answer) {
    try {
      const res = await fetch("/api/daily/answer", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ date: today, index, answer }),
      });
      return await res.json();
    } catch {
      return { error: "No connection. Please try again." };
    }
  }

  function showResult(result, prompt) {
    stopLaunch();
    const last = results.length === prompts.length;
    const tier = result.tier || (result.stars ? "liftoff" : "scrubbed");
    const matched = Boolean(result.matched ?? result.stars > 0);
    const altitude = Number(result.altitude ?? 0);
    const zone = result.zone || "Launchpad";
    const icon = TIER_ICONS[tier] || TIER_ICONS.scrubbed;
    const tierLabel = result.tierLabel || (matched ? "Liftoff" : "Launch Scrubbed");
    const displayAns = result.answer || result.rawAnswer || "";
    const noMotion = reducedMotion();

    const replayBtn = noMotion
      ? null
      : el("button", { id: "btn-daily-replay", type: "button", class: "daily-replay-btn" }, "↻ Replay Launch");
    if (replayBtn) {
      replayBtn.addEventListener("click", () => {
        if (activeLaunch) activeLaunch.replay();
      });
    }

    const header = el(
      "div",
      { class: "ss-reveal-header daily-reveal-header" },
      el(
        "div",
        { class: "daily-reveal-heading" },
        el(
          "div",
          { class: "ss-prompt-meta daily-reveal-meta" },
          el("span", { class: "ss-cat-pill" }, `🌠 ${(prompt && prompt.category) || "Shooting Stars"}`),
          el("span", { class: "daily-step-pill" }, `Launch ${results.length} of ${prompts.length}`)
        ),
        el("h2", { class: "ss-reveal-question" }, (prompt && prompt.text) || "")
      ),
      ...(replayBtn ? [el("div", { class: "ss-reveal-actions" }, replayBtn)] : [])
    );

    const canvas = el("canvas", {
      id: "starshot-canvas",
      class: "ss-launch-canvas",
      role: "img",
      "aria-label": `Rocket launch reached ${zone}, ${altitude} kilometers, ${tierLabel}, ${result.points} points`,
    });
    const stage = el("div", { class: "ss-launch-stage daily-launch-stage" }, canvas);

    const answerRow = el(
      "div",
      { class: "ss-res-answer" },
      el("span", { class: "ss-ans-main" }, matched ? displayAns : `“${displayAns}” does not fit this prompt.`),
      ...(result.liveVerified ? [el("span", { class: "ss-live-verified-pill" }, "🛰️ Live Verified")] : [])
    );
    const spellNote =
      result.spellCorrected && result.rawAnswer
        ? el("div", { class: "ss-spell-pill" }, `✨ Spell-corrected from “${result.rawAnswer}”`)
        : null;

    const card = el(
      "div",
      {
        class: `ss-result-card daily-result-card tier-${tier}${tier === "supernova" ? " is-farthest" : ""}`,
        role: "status",
      },
      el(
        "div",
        { class: "ss-res-head daily-res-head" },
        el(
          "div",
          { class: "daily-res-left" },
          starsOf(result.stars),
          el("div", { class: "ss-res-zone" }, `${zone} · ${altitude.toLocaleString()} km`)
        ),
        el(
          "div",
          { class: "ss-res-score" },
          el("span", { class: `ss-tier-pill tier-${tier}` }, `${icon} ${tierLabel}`),
          el("strong", {}, `+${result.points} pts`)
        )
      ),
      answerRow,
      ...(spellNote ? [spellNote] : [])
    );

    const next = el("button", { type: "button", class: "seo-btn-primary daily-next-btn" }, last ? "See my result" : "Next prompt →");
    next.addEventListener("click", last ? showSummary : showPrompt);
    root.replaceChildren(
      header,
      stage,
      card,
      ...(result.rarer ? [el("p", { class: "daily-hint" }, `A rare one: ${result.rarer}`)] : []),
      next
    );

    if (window.StarshotLaunch) {
      activeLaunch = new window.StarshotLaunch(
        canvas,
        [
          {
            playerId: "daily",
            playerName: "You",
            playerColor: "#4f46e5",
            rawAnswer: result.rawAnswer || displayAns,
            canonical: displayAns,
            matched,
            spellCorrected: Boolean(result.spellCorrected),
            tier,
            tierLabel,
            points: Number(result.points || 0),
            altitude,
            zone,
            sharedCount: 1,
            overridden: false,
            validating: false,
          },
        ],
        { minHeight: 320, showCrown: tier === "supernova", reducedMotion: noMotion }
      );
    }
    next.focus();
  }

  function showSummary() {
    stopLaunch();
    const status = el("p", { class: "seo-status", role: "status" });
    const track = (channel) => window.ChaiTrackEvent?.("share_click", { gameId: "starshot", channel, context: "daily" });
    const whatsapp = el(
      "a",
      { class: "seo-btn-primary daily-whatsapp", href: `https://wa.me/?text=${encodeURIComponent(shareText())}`, target: "_blank", rel: "noopener noreferrer" },
      "Share on WhatsApp"
    );
    whatsapp.addEventListener("click", () => track("whatsapp"));
    const copy = el("button", { type: "button", class: "seo-btn-secondary" }, "📋 Copy result");
    copy.addEventListener("click", async () => {
      track("copy");
      try {
        await navigator.clipboard.writeText(shareText());
        status.textContent = "Copied!";
      } catch {
        status.textContent = "Could not copy. Select the text above instead.";
      }
    });
    root.replaceChildren(
      el("p", { class: "daily-step" }, "Your result"),
      el("p", { class: "daily-total" }, el("strong", {}, String(total())), ` of ${prompts.length * 100} points`),
      el("pre", { class: "daily-share", id: "daily-share" }, shareText()),
      el("div", { class: "seo-cta-row" }, whatsapp, copy),
      status,
      el("p", { class: "daily-hint" }, "New prompts tomorrow.")
    );
    after.hidden = false;
  }

  async function start() {
    document.getElementById("daily-date").textContent = `Daily challenge · ${dayName}`;
    try {
      const res = await fetch(`/api/daily?date=${today}`);
      const data = await res.json();
      if (!res.ok) throw new Error(data.error);
      prompts = data.prompts;
    } catch (error) {
      root.replaceChildren(el("p", { role: "alert" }, error.message || "Could not load today's prompts. Please reload the page."));
      return;
    }
    if (results.length >= prompts.length) showSummary();
    else showPrompt();
  }

  // A page left open overnight gets the new prompts.
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && new Date().getDate() !== now.getDate()) window.location.reload();
  });

  start();
})();
