/* Entry scanner: camera -> /api/scan -> GRANTED / ALREADY_SCANNED / INVALID */

(() => {
  "use strict";

  const urlEvent = new URLSearchParams(location.search).get("event");
  const EVENT = (urlEvent || document.body.dataset.event || "default").trim() || "default";
  const PIN_REQUIRED = document.body.dataset.pinRequired === "1";
  const PIN_KEY = "qrEntryStaffPin";

  const $ = (id) => document.getElementById(id);
  const stage = document.querySelector(".stage");
  const camPlaceholder = $("camPlaceholder");
  const camDot = $("camdot");
  const counter = $("counter");
  const overlay = $("overlay");
  const resultIcon = $("resultIcon");
  const resultTitle = $("resultTitle");
  const resultSub = $("resultSub");
  const toastEl = $("toast");

  let scanner = null;
  let busy = false;
  let scanning = false;
  let attemptSeq = 0;
  let pin = localStorage.getItem(PIN_KEY) || "";
  let lastToken = "";
  let lastTokenAt = 0;
  let audioCtx = null;
  let toastTimer = null;
  let overlayTimer = null;

  /* ---------------- API ---------------- */

  async function api(path, options = {}) {
    const headers = Object.assign(
      { "Content-Type": "application/json" },
      options.headers || {}
    );
    if (pin) headers["X-Staff-Pin"] = pin;

    let res;
    try {
      res = await fetch(path, { ...options, headers });
    } catch (err) {
      throw new Error("offline");
    }
    if (res.status === 401) {
      showPin("Staff access required.");
      throw new Error("unauthorized");
    }
    return res.json();
  }

  async function submitToken(token) {
    return api("/api/scan", {
      method: "POST",
      body: JSON.stringify({ token, event: EVENT }),
    });
  }

  /* ---------------- Feedback ---------------- */

  function beep(ok) {
    try {
      audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      const now = audioCtx.currentTime;
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(ok ? 880 : 220, now);
      if (!ok) osc.frequency.setValueAtTime(160, now + 0.14);
      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.exponentialRampToValueAtTime(0.22, now + 0.015);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + (ok ? 0.2 : 0.38));
      osc.connect(gain).connect(audioCtx.destination);
      osc.start(now);
      osc.stop(now + (ok ? 0.22 : 0.4));
    } catch (err) {
      /* audio is a nicety, never fatal */
    }
  }

  function vibrate(pattern) {
    if (navigator.vibrate) {
      try { navigator.vibrate(pattern); } catch (err) {}
    }
  }

  function toast(message, ms = 2400) {
    toastEl.textContent = message;
    toastEl.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toastEl.hidden = true; }, ms);
  }

  function setCounter(stats) {
    if (!stats) return;
    counter.textContent = `${stats.used} / ${stats.total}`;
  }

  function overlayClass(kind) {
    return kind === "ok" ? "ok" : kind === "warn" ? "warn" : "bad";
  }

  function showResult(kind, icon, title, sub, holdMs) {
    resultIcon.textContent = icon;
    resultTitle.textContent = title;
    resultSub.textContent = sub || "";
    overlay.className = "overlay " + overlayClass(kind);
    overlay.hidden = false;
    beep(kind === "ok");
    vibrate(kind === "ok" ? 60 : [40, 70, 40]);
    return new Promise((resolve) => {
      clearTimeout(overlayTimer);
      overlayTimer = setTimeout(() => {
        overlay.hidden = true;
        resolve();
      }, holdMs);
    });
  }

  /* ---------------- Scanner control ---------------- */

  function qrbox(viewfinderWidth, viewfinderHeight) {
    const edge = Math.floor(Math.min(viewfinderWidth, viewfinderHeight) * 0.72);
    return { width: edge, height: edge };
  }

  async function pause() {
    if (!scanner || !scanning) return;
    try {
      await scanner.pause(true);
      stage.classList.add("paused");
    } catch (err) {}
  }

  async function resume() {
    if (!scanner || !scanning) return;
    try {
      await scanner.resume();
      stage.classList.remove("paused");
    } catch (err) {}
  }

  async function handleDecoded(text) {
    if (busy) return;
    const token = String(text || "").trim();
    if (!token) return;

    // Ignore the same code re-read from the same held-up phone for a moment.
    const now = Date.now();
    if (token === lastToken && now - lastTokenAt < 4000) return;
    lastToken = token;
    lastTokenAt = now;

    busy = true;
    await pause();
    try {
      const res = await submitToken(token);
      setCounter(res.stats);
      if (res.result === "GRANTED") {
        await showResult("ok", "✓", "Access granted", "Checked in just now", 1500);
      } else if (res.result === "ALREADY_SCANNED") {
        const when = res.used_at ? new Date(res.used_at).toLocaleString() : "earlier";
        await showResult("bad", "✕", "Already scanned", `First used ${when}`, 2600);
      } else {
        await showResult("bad", "✕", "Invalid code", "Not issued for this event", 2600);
      }
    } catch (err) {
      if (err.message === "unauthorized") {
        toast("Enter the staff PIN to continue.");
      } else if (err.message === "offline") {
        await showResult("warn", "!", "No connection", "Check the network and scan again", 2400);
      } else {
        await showResult("warn", "!", "Server error", "Scan again or check the server", 2200);
      }
    } finally {
      busy = false;
      await resume();
    }
  }

  async function startScanner() {
    const myAttempt = ++attemptSeq;

    if (!window.Html5Qrcode) {
      showCamProblem("Scanner library did not load. Check the internet connection and retry.", true);
      return;
    }

    if (scanner) {
      try { await scanner.clear(); } catch (err) {}
    }

    scanner = new Html5Qrcode("reader", { verbose: false });
    const config = { fps: 12, qrbox, aspectRatio: 1.0 };

    const attempt = (async () => {
      // Let the library pick first; it handles phones well.
      for (const camera of [{ facingMode: "environment" }, { facingMode: "user" }]) {
        try {
          await scanner.start(camera, config, handleDecoded, () => {});
          return true;
        } catch (err) {}
      }
      // Desktop webcams often reject facingMode; probe for a real device ID.
      const deviceId = await pickCameraId();
      if (deviceId) {
        try {
          await scanner.start(deviceId, config, handleDecoded, () => {});
          return true;
        } catch (err) {}
      }
      return false;
    })();

    const outcome = await Promise.race([attempt, sleep(12000).then(() => "timeout")]);
    if (myAttempt !== attemptSeq) return;

    if (outcome === true) {
      goLive();
      return;
    }

    scanning = false;
    camDot.className = "dot dead";
    showCamProblem(
      outcome === "timeout"
        ? "The camera is taking a while. Allow camera access in the browser, then retry. " +
            "A code can still be typed in with “Enter code”."
        : "Camera unavailable. Allow camera access (HTTPS is required on phones), then retry. " +
            "You can still use “Enter code”.",
      true
    );

    // If the camera wakes up late, flip to live instead of leaving a stale error.
    attempt.then((ok) => {
      if (ok && myAttempt === attemptSeq) goLive();
    });
  }

  function goLive() {
    scanning = true;
    camDot.className = "dot live";
    camPlaceholder.hidden = true;
    $("camRetry").hidden = true;
    stage.classList.remove("paused");
  }

  async function pickCameraId() {
    // Prefer the rear camera on phones, any camera on desktop.
    const choices = [
      { video: { facingMode: { ideal: "environment" } } },
      { video: true },
    ];
    for (const constraints of choices) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia(constraints);
        const track = stream.getVideoTracks()[0];
        const settings = track ? track.getSettings() : {};
        stream.getTracks().forEach((t) => t.stop());
        await sleep(250); // let the device be released before the library opens it
        if (settings.deviceId) return settings.deviceId;
      } catch (err) {
        /* try the next constraint */
      }
    }
    return null;
  }

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function showCamProblem(message, retry) {
    camPlaceholder.hidden = false;
    $("camMessage").textContent = message;
    $("camRetry").hidden = !retry;
  }

  $("camRetry").addEventListener("click", async () => {
    $("camMessage").textContent = "Starting camera…";
    $("camRetry").hidden = true;
    camDot.className = "dot";
    await startScanner();
  });

  /* ---------------- Staff PIN ---------------- */

  const pinModal = $("pinModal");
  const pinInput = $("pinInput");
  const pinError = $("pinError");

  function showPin(message) {
    pinError.textContent = message || "Wrong PIN.";
    pinError.hidden = !message;
    pinModal.hidden = false;
    pinInput.value = "";
    setTimeout(() => pinInput.focus(), 60);
  }

  $("pinForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    pin = pinInput.value.trim();
    if (!pin) return;
    try {
      const stats = await fetch("/api/stats?event=" + encodeURIComponent(EVENT), {
        headers: { "X-Staff-Pin": pin },
      });
      if (stats.status === 401) {
        pin = "";
        pinError.hidden = false;
        return;
      }
      const data = await stats.json();
      localStorage.setItem(PIN_KEY, pin);
      pinModal.hidden = true;
      setCounter(data);
      refreshRecent();
      toast("Scanner unlocked");
    } catch (err) {
      pinError.hidden = false;
    }
  });

  /* ---------------- Modals ---------------- */

  function openModal(el) { el.hidden = false; }
  function closeModal(el) { el.hidden = true; }

  document.querySelectorAll("[data-close]").forEach((btn) => {
    btn.addEventListener("click", () => closeModal(btn.closest(".modal")));
  });

  $("manualBtn").addEventListener("click", () => {
    const modal = $("manualModal");
    openModal(modal);
    setTimeout(() => $("manualInput").focus(), 60);
  });

  $("manualForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const input = $("manualInput");
    const token = input.value.trim();
    if (!token) return;
    closeModal($("manualModal"));
    input.value = "";
    lastToken = token;
    lastTokenAt = Date.now();
    busy = true;
    try {
      const res = await submitToken(token);
      setCounter(res.stats);
      if (res.result === "GRANTED") {
        await showResult("ok", "✓", "Access granted", "Checked in just now", 1500);
      } else if (res.result === "ALREADY_SCANNED") {
        const when = res.used_at ? new Date(res.used_at).toLocaleString() : "earlier";
        await showResult("bad", "✕", "Already scanned", `First used ${when}`, 2400);
      } else {
        await showResult("bad", "✕", "Invalid code", "Not issued for this event", 2400);
      }
    } catch (err) {
      toast("Could not check that code.");
    } finally {
      busy = false;
    }
  });

  async function refreshRecent() {
    try {
      const data = await api("/api/recent?event=" + encodeURIComponent(EVENT));
      const list = $("historyList");
      list.innerHTML = "";
      if (!data.items || !data.items.length) {
        const li = document.createElement("li");
        li.className = "empty";
        li.textContent = "No check-ins yet.";
        list.appendChild(li);
        return;
      }
      data.items.forEach((item) => {
        const li = document.createElement("li");
        const code = document.createElement("span");
        code.className = "code";
        code.textContent = item.code;
        const when = document.createElement("span");
        when.textContent = new Date(item.used_at).toLocaleTimeString();
        li.append(code, when);
        list.appendChild(li);
      });
    } catch (err) {
      toast("Could not load recent check-ins.");
    }
  }

  $("historyBtn").addEventListener("click", () => {
    openModal($("historyModal"));
    refreshRecent();
  });

  $("adminBtn").addEventListener("click", () => {
    $("adminEvent").textContent = EVENT;
    openModal($("adminModal"));
  });

  $("genBtn").addEventListener("click", async () => {
    const input = $("genCount");
    const count = Math.max(1, Math.min(500, parseInt(input.value, 10) || 200));
    const button = $("genBtn");
    button.disabled = true;
    button.textContent = "Generating…";
    try {
      const res = await fetch("/api/admin/generate", {
        method: "POST",
        headers: Object.assign(
          { "Content-Type": "application/json" },
          pin ? { "X-Staff-Pin": pin } : {}
        ),
        body: JSON.stringify({ event: EVENT, count }),
      });
      if (res.status === 401) {
        showPin("Staff access required.");
        throw new Error("unauthorized");
      }
      if (!res.ok) throw new Error("failed");

      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `qr-${EVENT}-${count}.zip`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 4000);

      await refreshStats();
      toast(`${count} codes created — keep the zip private`);
    } catch (err) {
      if (err.message !== "unauthorized") toast("Could not create codes.");
    } finally {
      button.disabled = false;
      button.textContent = "Generate & download";
    }
  });

  $("resetBtn").addEventListener("click", async () => {
    const ok = window.confirm(
      "Reset every ticket for “" + EVENT + "” back to unused?\n\n" +
        "Only do this before the event. Codes scanned today will be able to enter again."
    );
    if (!ok) return;
    try {
      const res = await api("/api/reset", {
        method: "POST",
        body: JSON.stringify({ event: EVENT, confirm: "RESET" }),
      });
      setCounter(res.stats);
      toast(`Reset ${res.reset} ticket(s)`);
      if (!$("historyModal").hidden) refreshRecent();
    } catch (err) {
      toast("Reset failed.");
    }
  });

  /* ---------------- Boot ---------------- */

  // Release the camera when the page goes away so a reload can re-open it.
  window.addEventListener("pagehide", () => {
    if (scanner && scanning) {
      try { scanner.stop(); } catch (err) {}
    }
  });

  async function refreshStats() {
    try {
      setCounter(await api("/api/stats?event=" + encodeURIComponent(EVENT)));
    } catch (err) {}
  }

  async function boot() {
    document.getElementById("eventLabel").textContent = EVENT;

    if (PIN_REQUIRED && !pin) {
      showPin(null);
    }

    await refreshStats();
    await startScanner();

    // Keep the counter honest when several phones scan at the same time.
    setInterval(() => {
      if (!document.hidden) refreshStats();
    }, 15000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
