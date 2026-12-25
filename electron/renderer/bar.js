const appEl = document.getElementById("app");
const promptInput = document.getElementById("promptInput");
const sendBtn = document.getElementById("sendBtn");
const micBtn = document.getElementById("micBtn");
const micOnIcon = document.getElementById("micOnIcon");
const micOffIcon = document.getElementById("micOffIcon");
const startStopBtn = document.getElementById("startStopBtn");
const playIcon = document.getElementById("playIcon");
const stopIcon = document.getElementById("stopIcon");
const clearBtn = document.getElementById("clearBtn");
const settingsBtn = document.getElementById("settingsBtn");
const minBtn = document.getElementById("minBtn");
const resumeBtn = document.getElementById("resumeBtn");
const demoBtn = document.getElementById("demoBtn");

const statusText = document.getElementById("statusText");
const speedBadge = document.getElementById("speedBadge");
const usageBadge = document.getElementById("usageBadge");
const waveBars = Array.from(document.querySelectorAll("#waveform span"));

const transcriptCard = document.getElementById("transcriptCard");
const transcriptRole = document.getElementById("transcriptRole");
const transcriptText = document.getElementById("transcriptText");

const confirmCard = document.getElementById("confirmCard");
const confirmTitle = document.getElementById("confirmTitle");
const confirmTimer = document.getElementById("confirmTimer");
const confirmReason = document.getElementById("confirmReason");
const confirmProgress = document.getElementById("confirmProgress");
const approveBtn = document.getElementById("approveBtn");
const cancelActionBtn = document.getElementById("cancelActionBtn");

const usageCard = document.getElementById("usageCard");
const usageNoticeText = document.getElementById("usageNoticeText");
const usageContinueBtn = document.getElementById("usageContinueBtn");
const usageDismissBtn = document.getElementById("usageDismissBtn");

let ws = null;
let sessionState = "idle";
let muted = false;
let settings = { language: "ar", mode: "auto", model_speed: "default", action_speed: "balanced" };
let activeConfirmId = null;
let confirmInterval = null;
let transcriptHideTimer = null;
let usageHideTimer = null;
let reconnectTimer = null;
let autoStartDone = false;

const I18N = {
  ar: {
    placeholder: "قل «يا روزي» أو اكتب طلبك هنا... (Ctrl+D للتبديل)",
    idle: "روزي جاهزة — قل «يا روزي» أو Ctrl+Space",
    connecting: "جارٍ إيقاظ روزي...",
    live: "روزي تسمع وتشوف شاشتك مباشرةً",
    paused: "متوقفة مؤقتاً — تحكمك أولاً",
    error: "خطأ في الاتصال",
    auto: "تلقائي",
    guide: "إرشاد فقط",
    act: "تحكم كامل",
    resume: "استئناف",
    demo: "تجربة",
    confirmTitle: "تأكيد إجراء حساس",
    approve: "موافق",
    cancel: "إلغاء",
    continue: "متابعة",
    dismiss: "إغلاق",
  },
  en: {
    placeholder: "Say 'Hey Rosy' or type... (Ctrl+D toggle)",
    idle: "Rosy ready — say 'Hey Rosy' or Ctrl+Space",
    connecting: "Waking Rosy...",
    live: "Rosy is live — watching & listening",
    paused: "Paused — you have control",
    error: "Connection error",
    auto: "Auto",
    guide: "Guide only",
    act: "Act",
    resume: "Resume",
    demo: "Demo",
    confirmTitle: "Review sensitive action",
    approve: "Approve",
    cancel: "Cancel",
    continue: "Continue",
    dismiss: "Dismiss",
  },
};

function t(key) {
  const lang = settings.language === "en" ? "en" : "ar";
  return (I18N[lang] && I18N[lang][key]) || I18N.ar[key] || key;
}

function applyLanguage() {
  const isAr = settings.language !== "en";
  document.documentElement.lang = isAr ? "ar" : "en";
  document.documentElement.dir = isAr ? "rtl" : "ltr";
  promptInput.placeholder = t("placeholder");
  document.getElementById("modeAuto").textContent = t("auto");
  document.getElementById("modeGuide").textContent = t("guide");
  document.getElementById("modeAct").textContent = t("act");
  resumeBtn.textContent = t("resume");
  demoBtn.textContent = t("demo");
  confirmTitle.textContent = t("confirmTitle");
  approveBtn.textContent = t("approve");
  cancelActionBtn.textContent = t("cancel");
  usageContinueBtn.textContent = t("continue");
  usageDismissBtn.textContent = t("dismiss");
  updateStateUI(sessionState);
}

function syncHeight() {
  requestAnimationFrame(() => {
    const h = Math.ceil(appEl.getBoundingClientRect().height) + 8;
    window.opendive.resizeBar(h);
  });
}

function updateSpeedBadge() {
  const ms = settings.model_speed || "default";
  const as = settings.action_speed || "balanced";
  speedBadge.textContent = `${ms[0].toUpperCase()}${ms.slice(1)} · ${as[0].toUpperCase()}${as.slice(1)}`;
}

function updateModePills() {
  const current = settings.mode || "auto";
  document.querySelectorAll(".mode-pill").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.mode === current);
  });
}

function updateMuteUI() {
  micBtn.classList.toggle("muted", muted);
  micOnIcon.classList.toggle("hidden", muted);
  micOffIcon.classList.toggle("hidden", !muted);
}

function updateStateUI(state, detail = "") {
  sessionState = state;
  appEl.dataset.state = state;
  const active = state === "live" || state === "connecting" || state === "paused";
  playIcon.classList.toggle("hidden", active);
  stopIcon.classList.toggle("hidden", !active);
  startStopBtn.classList.toggle("stop-mode", active);
  resumeBtn.style.display = state === "paused" ? "inline-block" : "none";

  if (detail && state === "error") {
    statusText.textContent = detail;
  } else {
    statusText.textContent = t(state) || state;
  }
  syncHeight();
}

function showTranscript(role, text) {
  transcriptRole.textContent = role === "user" ? (settings.language === "en" ? "You" : "أنت") : (settings.language === "en" ? "Rosy" : "روزي");
  transcriptRole.classList.toggle("user", role === "user");
  transcriptText.textContent = text;
  transcriptCard.classList.remove("hidden");
  clearTimeout(transcriptHideTimer);
  transcriptHideTimer = setTimeout(() => {
    transcriptCard.classList.add("hidden");
    syncHeight();
  }, 11000);
  syncHeight();
}

function showConfirm(msg) {
  activeConfirmId = msg.id;
  confirmReason.textContent = msg.reason || msg.tool;
  const total = Math.max(1, Number(msg.countdown || 6));
  let left = total;
  confirmTimer.textContent = `${left}s`;
  confirmProgress.style.width = "100%";
  confirmCard.classList.remove("hidden");
  clearInterval(confirmInterval);
  const started = Date.now();
  confirmInterval = setInterval(() => {
    const elapsed = (Date.now() - started) / 1000;
    const rem = Math.max(0, total - elapsed);
    confirmTimer.textContent = `${Math.ceil(rem)}s`;
    confirmProgress.style.width = `${Math.max(0, (rem / total) * 100)}%`;
    if (rem <= 0) {
      clearInterval(confirmInterval);
    }
  }, 100);
  syncHeight();
}

function hideConfirm() {
  activeConfirmId = null;
  clearInterval(confirmInterval);
  confirmCard.classList.add("hidden");
  syncHeight();
}

function showUsageNotice(msg) {
  const isAr = settings.language !== "en";
  if (msg.pause) {
    usageNoticeText.textContent = isAr
      ? `وصلت إلى ${msg.percent}% من الحد الأسبوعي (${msg.used_minutes}/${msg.limit_minutes} د). هل تريد المتابعة؟`
      : `Reached ${msg.percent}% of weekly allowance (${msg.used_minutes}/${msg.limit_minutes}m). Continue?`;
    usageContinueBtn.classList.remove("hidden");
    clearTimeout(usageHideTimer);
  } else {
    usageNoticeText.textContent = isAr
      ? `استهلاكك الأسبوعي: ${msg.percent}% (${msg.used_minutes}/${msg.limit_minutes} د)`
      : `Weekly usage: ${msg.percent}% (${msg.used_minutes}/${msg.limit_minutes}m)`;
    usageContinueBtn.classList.add("hidden");
    clearTimeout(usageHideTimer);
    usageHideTimer = setTimeout(() => {
      usageCard.classList.add("hidden");
      syncHeight();
    }, 20000);
  }
  usageCard.classList.remove("hidden");
  syncHeight();
}

function updateWaveform(micLvl, spkLvl) {
  const level = Math.max(micLvl || 0, spkLvl || 0);
  waveBars.forEach((bar, idx) => {
    const factor = [0.65, 1.0, 0.9, 0.55][idx] || 0.7;
    const h = Math.max(4, Math.min(18, Math.round(4 + level * 15 * factor)));
    bar.style.height = `${h}px`;
  });
}

function send(obj) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(obj));
  }
}

async function connectWS() {
  clearTimeout(reconnectTimer);
  const url = await window.opendive.getBackendUrl();
  ws = new WebSocket(url);

  ws.onopen = () => {
    send({ cmd: "get_state" });
  };

  ws.onmessage = (evt) => {
    let msg;
    try {
      msg = JSON.parse(evt.data);
    } catch {
      return;
    }

    switch (msg.type) {
      case "init":
        settings = msg.settings || settings;
        muted = Boolean(msg.muted);
        applyLanguage();
        updateModePills();
        updateSpeedBadge();
        updateMuteUI();
        updateStateUI(msg.session_state || "idle");
        if (msg.usage) usageBadge.textContent = `${msg.usage.used_minutes}m`;
        if (
          !autoStartDone &&
          settings.auto_start_session &&
          settings.has_api_key &&
          (msg.session_state === "idle" || !msg.session_state)
        ) {
          autoStartDone = true;
          setTimeout(() => send({ cmd: "start" }), 350);
        }
        break;
      case "settings_updated":
        settings = msg.settings || settings;
        applyLanguage();
        updateModePills();
        updateSpeedBadge();
        break;
      case "session_state":
        updateStateUI(msg.state, msg.detail || "");
        break;
      case "mute_state":
        muted = Boolean(msg.muted);
        updateMuteUI();
        break;
      case "audio_level":
        updateWaveform(msg.mic, msg.speaker);
        break;
      case "transcript":
        showTranscript(msg.role, msg.text);
        break;
      case "status_note":
        statusText.textContent = msg.text;
        break;
      case "confirm_request":
        showConfirm(msg);
        break;
      case "confirm_resolved":
        hideConfirm();
        break;
      case "usage_status":
        usageBadge.textContent = `${msg.used_minutes}m`;
        break;
      case "usage_notice":
        showUsageNotice(msg);
        break;
      case "wake_triggered":
        window.opendive.showBar();
        if (msg.command) {
          showTranscript("user", msg.command);
        }
        statusText.textContent = settings.language === "en" ? "Rosy heard you!" : "هلا! روزي معك...";
        break;
    }
  };

  ws.onclose = () => {
    statusText.textContent = settings.language === "en" ? "Reconnecting..." : "جارٍ إعادة الاتصال...";
    reconnectTimer = setTimeout(connectWS, 1500);
  };
}

// Event listeners
function submitText() {
  const txt = promptInput.value.trim();
  if (!txt) return;
  send({ cmd: "send_text", text: txt });
  promptInput.value = "";
}

promptInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    submitText();
  }
});
sendBtn.addEventListener("click", submitText);

micBtn.addEventListener("click", () => {
  muted = !muted;
  updateMuteUI();
  send({ cmd: "set_muted", muted });
});

startStopBtn.addEventListener("click", () => {
  if (sessionState === "idle" || sessionState === "error") {
    send({ cmd: "start" });
  } else {
    send({ cmd: "stop" });
  }
});

resumeBtn.addEventListener("click", () => send({ cmd: "resume" }));
clearBtn.addEventListener("click", () => send({ cmd: "clear_overlay" }));
settingsBtn.addEventListener("click", () => window.opendive.openSettings());
minBtn.addEventListener("click", () => window.opendive.minimizeBar());
demoBtn.addEventListener("click", () => send({ cmd: "demo_overlay" }));

approveBtn.addEventListener("click", () => {
  if (activeConfirmId) {
    send({ cmd: "confirm_response", id: activeConfirmId, approved: true });
    hideConfirm();
  }
});

cancelActionBtn.addEventListener("click", () => {
  if (activeConfirmId) {
    send({ cmd: "confirm_response", id: activeConfirmId, approved: false });
    hideConfirm();
  }
});

usageContinueBtn.addEventListener("click", () => {
  usageCard.classList.add("hidden");
  send({ cmd: "resume" });
  syncHeight();
});
usageDismissBtn.addEventListener("click", () => {
  usageCard.classList.add("hidden");
  syncHeight();
});

document.querySelectorAll(".mode-pill").forEach((btn) => {
  btn.addEventListener("click", () => {
    const mode = btn.dataset.mode;
    send({ cmd: "set_mode", mode });
  });
});

document.querySelectorAll(".snap-dot").forEach((btn) => {
  btn.addEventListener("click", () => {
    window.opendive.snapBar(btn.dataset.snap);
  });
});

// IPC events from Electron main process
window.opendive.onFocusInput(() => promptInput.focus());
window.opendive.onToggleVoiceTyping(() => {
  if (document.activeElement === promptInput) {
    promptInput.blur();
    muted = false;
    updateMuteUI();
    send({ cmd: "set_muted", muted: false });
  } else {
    muted = true;
    updateMuteUI();
    send({ cmd: "set_muted", muted: true });
    promptInput.focus();
  }
});

window.opendive.onAutoStart(() => {
  if (ws && ws.readyState === WebSocket.OPEN) {
    autoStartDone = true;
    send({ cmd: "start" });
  } else {
    autoStartDone = false;
  }
});

connectWS();
syncHeight();
