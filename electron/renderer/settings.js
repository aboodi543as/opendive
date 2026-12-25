const el = (id) => document.getElementById(id);

let ws = null;

function fillSelect(selectEl, items, selectedValue, defaultLabel = null) {
  selectEl.innerHTML = "";
  if (defaultLabel !== null) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = defaultLabel;
    selectEl.appendChild(opt);
  }
  items.forEach((item) => {
    const opt = document.createElement("option");
    opt.value = String(item.value);
    opt.textContent = item.label;
    if (String(selectedValue) === String(item.value)) {
      opt.selected = true;
    }
    selectEl.appendChild(opt);
  });
}

function applyDirection(lang) {
  const isAr = lang !== "en";
  document.documentElement.lang = isAr ? "ar" : "en";
  document.documentElement.dir = isAr ? "rtl" : "ltr";
}

function populateSettings(s, usage, monitors, audioDevices) {
  el("languageSelect").value = s.language || "ar";
  applyDirection(s.language || "ar");
  el("modelSelect").value = s.model || "gemini-live-1";
  el("voiceSelect").value = s.voice_name || "Aoede";
  el("modelSpeedSelect").value = s.model_speed || "default";
  el("actionSpeedSelect").value = s.action_speed || "balanced";
  el("customInstructions").value = s.custom_instructions || "";
  el("hotkeyInput").value = s.hotkey || "Control+Space";
  el("voiceHotkeyInput").value = s.voice_toggle_hotkey || "Control+D";
  el("fpsSelect").value = String(s.capture_fps || 1);
  el("echoGuardCheck").checked = Boolean(s.echo_guard);
  el("wakeWordCheck").checked = s.wake_word_enabled !== false;
  el("wakeSensitivityInput").value = String(s.wake_sensitivity ?? 0.06);
  el("autoStartSessionCheck").checked = Boolean(s.auto_start_session);
  el("launchOnBootCheck").checked = Boolean(s.launch_on_boot);
  el("pauseOnUserCheck").checked = Boolean(s.pause_on_user_input);
  el("confirmRiskyCheck").checked = Boolean(s.confirm_risky_actions);
  el("countdownInput").value = String(s.risky_countdown_seconds || 6);
  el("weeklyLimitInput").value = String(s.weekly_limit_minutes || 300);
  el("usageNoticesCheck").checked = Boolean(s.enable_usage_notices);
  el("pauseHalfCheck").checked = Boolean(s.pause_at_half_limit);

  el("keyStatus").textContent = s.has_api_key
    ? `✓ مفتاح محفوظ: ${s.gemini_api_key_masked}`
    : "لا يوجد مفتاح API محفوظ بعد";

  if (usage) {
    el("usageReadout").textContent = `${usage.used_minutes} / ${usage.limit_minutes} د (${usage.percent}%)`;
  }

  if (Array.isArray(monitors)) {
    fillSelect(
      el("monitorSelect"),
      monitors.map((m) => ({
        value: m.index,
        label: `شاشة ${m.index} (${m.width}×${m.height})`,
      })),
      s.selected_monitor || 1
    );
  }

  if (audioDevices) {
    fillSelect(
      el("micSelect"),
      (audioDevices.inputs || []).map((d) => ({ value: d.index, label: d.name })),
      s.mic_device ?? "",
      "الميكروفون الافتراضي للنظام"
    );
    fillSelect(
      el("speakerSelect"),
      (audioDevices.outputs || []).map((d) => ({ value: d.index, label: d.name })),
      s.speaker_device ?? "",
      "السماعة الافتراضية للنظام"
    );
  }
}

function send(obj) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(obj));
  }
}

function saveSettings() {
  const apiKey = el("apiKeyInput").value.trim();
  const patch = {
    language: el("languageSelect").value,
    model: el("modelSelect").value,
    voice_name: el("voiceSelect").value,
    model_speed: el("modelSpeedSelect").value,
    action_speed: el("actionSpeedSelect").value,
    custom_instructions: el("customInstructions").value,
    hotkey: el("hotkeyInput").value.trim() || "Control+Space",
    voice_toggle_hotkey: el("voiceHotkeyInput").value.trim() || "Control+D",
    selected_monitor: Number(el("monitorSelect").value || 1),
    capture_fps: Number(el("fpsSelect").value || 1),
    mic_device: el("micSelect").value === "" ? null : Number(el("micSelect").value),
    speaker_device: el("speakerSelect").value === "" ? null : Number(el("speakerSelect").value),
    echo_guard: el("echoGuardCheck").checked,
    wake_word_enabled: el("wakeWordCheck").checked,
    wake_sensitivity: Number(el("wakeSensitivityInput").value || 0.06),
    auto_start_session: el("autoStartSessionCheck").checked,
    launch_on_boot: el("launchOnBootCheck").checked,
    pause_on_user_input: el("pauseOnUserCheck").checked,
    confirm_risky_actions: el("confirmRiskyCheck").checked,
    risky_countdown_seconds: Number(el("countdownInput").value || 6),
    weekly_limit_minutes: Number(el("weeklyLimitInput").value || 300),
    enable_usage_notices: el("usageNoticesCheck").checked,
    pause_at_half_limit: el("pauseHalfCheck").checked,
  };
  if (apiKey) patch.gemini_api_key = apiKey;

  send({ cmd: "update_settings", patch });
  window.opendive.setLaunchOnBoot(patch.launch_on_boot);
  window.opendive.updateHotkeys({
    hotkey: patch.hotkey,
    voiceHotkey: patch.voice_toggle_hotkey,
  });

  el("apiKeyInput").value = "";
  el("saveToast").textContent = "تم الحفظ ✓";
  setTimeout(() => {
    el("saveToast").textContent = "";
  }, 2200);
}

async function connectWS() {
  const url = await window.opendive.getBackendUrl();
  ws = new WebSocket(url);

  ws.onopen = () => send({ cmd: "get_state" });
  ws.onmessage = (evt) => {
    let msg;
    try {
      msg = JSON.parse(evt.data);
    } catch {
      return;
    }
    if (msg.type === "init") {
      populateSettings(msg.settings, msg.usage, msg.monitors, msg.audio_devices);
    } else if (msg.type === "settings_updated") {
      populateSettings(msg.settings, null, null, null);
    } else if (msg.type === "usage_status") {
      el("usageReadout").textContent = `${msg.used_minutes} / ${msg.limit_minutes} د (${msg.percent}%)`;
    } else if (msg.type === "api_key_test") {
      el("keyStatus").textContent = msg.ok
        ? "✓ المفتاح يعمل بنجاح!"
        : `✗ فشل الاختبار: ${msg.error}`;
      el("keyStatus").style.color = msg.ok ? "#22c55e" : "#f87171";
    }
  };
  ws.onclose = () => setTimeout(connectWS, 1500);
}

el("saveBtn").addEventListener("click", saveSettings);
el("testKeyBtn").addEventListener("click", () => {
  el("keyStatus").textContent = "جارٍ الاختبار...";
  el("keyStatus").style.color = "#94a3b8";
  send({ cmd: "test_api_key", api_key: el("apiKeyInput").value.trim() });
});
el("clearKeyBtn").addEventListener("click", () => {
  send({ cmd: "clear_api_key" });
  el("apiKeyInput").value = "";
});
el("resetUsageBtn").addEventListener("click", () => send({ cmd: "reset_usage" }));
el("demoOverlayBtn").addEventListener("click", () => send({ cmd: "demo_overlay" }));
el("quitAppBtn").addEventListener("click", () => window.opendive.quitApp());
el("languageSelect").addEventListener("change", (e) => applyDirection(e.target.value));
el("getApiKeyLink").addEventListener("click", (e) => {
  e.preventDefault();
  window.opendive.openExternal("https://aistudio.google.com/apikey");
});

connectWS();
