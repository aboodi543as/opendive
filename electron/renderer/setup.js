const el = (id) => document.getElementById(id);

let ws = null;
let waitingForTest = false;
let pendingKey = "";

const I18N = {
  ar: {
    title: "أهلاً بك في aboodi",
    subtitle: "أضف مفتاح Gemini API مرة واحدة، وبعدها نادِ «يا روزي» أو اضغط Ctrl+Space وتشتغل فوراً مثل Skydive!",
    keyLabel: "مفتاح Gemini API",
    getKey: "احصل على مفتاح مجاني ↗",
    langLabel: "اللغة",
    modelLabel: "النموذج",
    wake: "تفعيل التشغيل بالصوت (نادِ «يا روزي» لتعمل تلقائياً)",
    autoStart: "بدء الاستماع المباشر فور فتح البرنامج",
    boot: "تشغيل aboodi تلقائياً مع بدء Windows",
    launch: "تحقق وابدأ مع روزي",
    checking: "جارٍ التحقق من المفتاح...",
    empty: "يرجى لصق مفتاح Gemini API أولاً.",
    ok: "تم التحقق! أهلاً بك مع روزي...",
    fail: "المفتاح غير صحيح أو فشل الاتصال: ",
    privacy: "🔒 يُحفظ المفتاح محلياً على جهازك فقط. لا يتم حفظ أي صور شاشة أو تسجيل صوتي.",
    connecting: "جارٍ تشغيل المحرك الخلفي...",
  },
  en: {
    title: "Welcome to aboodi",
    subtitle: "Add your Gemini API key once, then say 'Hey Rosy' or press Ctrl+Space anytime!",
    keyLabel: "Gemini API Key",
    getKey: "Get a free key ↗",
    langLabel: "Language",
    modelLabel: "Model",
    wake: "Enable voice wake word (say 'Hey Rosy')",
    autoStart: "Start live listening immediately on launch",
    boot: "Launch aboodi automatically when Windows starts",
    launch: "Verify & Start with Rosy",
    checking: "Verifying API key...",
    empty: "Please paste your Gemini API key first.",
    ok: "Verified! Launching Rosy...",
    fail: "Invalid key or connection failed: ",
    privacy: "🔒 Your key stays local on your PC. Zero screenshots or audio are saved.",
    connecting: "Starting local engine...",
  },
};

function t(key) {
  const lang = el("langSelect").value === "en" ? "en" : "ar";
  return I18N[lang][key] || I18N.ar[key];
}

function applyLang() {
  const isAr = el("langSelect").value !== "en";
  document.documentElement.lang = isAr ? "ar" : "en";
  document.documentElement.dir = isAr ? "rtl" : "ltr";
  el("title").textContent = t("title");
  el("subtitle").textContent = t("subtitle");
  el("keyLabel").textContent = t("keyLabel");
  el("getKeyLink").textContent = t("getKey");
  el("langLabel").textContent = t("langLabel");
  el("modelLabel").textContent = t("modelLabel");
  el("wakeWordLabel").textContent = t("wake");
  el("autoStartLabel").textContent = t("autoStart");
  el("launchOnBootLabel").textContent = t("boot");
  el("launchText").textContent = waitingForTest ? t("checking") : t("launch");
  el("privacyNote").textContent = t("privacy");
}

function setStatus(msg, kind = "") {
  const s = el("statusMsg");
  s.textContent = msg;
  s.className = `status-msg ${kind}`;
}

function send(obj) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(obj));
    return true;
  }
  return false;
}

async function connectWS() {
  const url = await window.opendive.getBackendUrl();
  ws = new WebSocket(url);

  ws.onopen = () => {
    setStatus("");
    el("launchBtn").disabled = false;
  };

  ws.onmessage = (evt) => {
    let msg;
    try {
      msg = JSON.parse(evt.data);
    } catch {
      return;
    }

    if (msg.type === "api_key_test" && waitingForTest) {
      waitingForTest = false;
      if (msg.ok) {
        setStatus(t("ok"), "ok");
        const autoStart = el("autoStartCheck").checked;
        const launchOnBoot = el("launchOnBootCheck").checked;
        const wakeEnabled = el("wakeWordCheck").checked;
        send({
          cmd: "update_settings",
          patch: {
            gemini_api_key: pendingKey,
            language: el("langSelect").value,
            model: el("modelSelect").value,
            wake_word_enabled: wakeEnabled,
            auto_start_session: autoStart,
            launch_on_boot: launchOnBoot,
            onboarding_done: true,
          },
        });
        window.opendive.setLaunchOnBoot(launchOnBoot);
        setTimeout(() => {
          window.opendive.completeOnboarding({ autoStart });
        }, 450);
      } else {
        el("launchBtn").disabled = false;
        el("launchText").textContent = t("launch");
        setStatus(t("fail") + (msg.error || ""), "err");
      }
    }
  };

  ws.onclose = () => {
    setTimeout(connectWS, 1000);
  };
}

function submitKey() {
  const key = el("apiKeyInput").value.trim();
  if (!key || key === "your_gemini_api_key_here") {
    setStatus(t("empty"), "err");
    el("apiKeyInput").focus();
    return;
  }
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    setStatus(t("connecting"), "");
    return;
  }
  pendingKey = key;
  waitingForTest = true;
  el("launchBtn").disabled = true;
  el("launchText").textContent = t("checking");
  setStatus(t("checking"));
  send({ cmd: "test_api_key", api_key: key });
}

el("launchBtn").addEventListener("click", submitKey);
el("apiKeyInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    submitKey();
  }
});
el("toggleVisBtn").addEventListener("click", () => {
  const inp = el("apiKeyInput");
  inp.type = inp.type === "password" ? "text" : "password";
});
el("langSelect").addEventListener("change", applyLang);
el("getKeyLink").addEventListener("click", (e) => {
  e.preventDefault();
  window.opendive.openExternal("https://aistudio.google.com/apikey");
});
el("closeBtn").addEventListener("click", () => window.opendive.quitApp());

applyLang();
setStatus(t("connecting"));
el("launchBtn").disabled = true;
connectWS();
