const svgLayer = document.getElementById("svgLayer");
const marksLayer = document.getElementById("marksLayer");
const agentCursor = document.getElementById("agentCursor");
const cursorLabel = document.getElementById("cursorLabel");

const marks = new Map();
let ws = null;
let hoverCount = 0;

function setInteractive(on) {
  window.opendive.setOverlayInteractive(on);
}

function attachHoverHandlers(el) {
  el.addEventListener("mouseenter", () => {
    hoverCount += 1;
    setInteractive(true);
  });
  el.addEventListener("mouseleave", () => {
    hoverCount = Math.max(0, hoverCount - 1);
    if (hoverCount === 0) setInteractive(false);
  });
}

function sendRemove(id) {
  removeMark(id);
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ cmd: "overlay_remove", id }));
  }
}

function createCloseBtn(id) {
  const btn = document.createElement("button");
  btn.className = "mark-close";
  btn.textContent = "×";
  btn.title = "إغلاق / Close";
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    hoverCount = Math.max(0, hoverCount - 1);
    if (hoverCount === 0) setInteractive(false);
    sendRemove(id);
  });
  return btn;
}

function addMark(item) {
  if (!item || !item.id) return;
  removeMark(item.id);

  if (item.kind === "pointer") {
    const el = document.createElement("div");
    el.className = "mark-pointer";
    el.style.left = `${item.x}%`;
    el.style.top = `${item.y}%`;
    el.style.setProperty("--c", item.color || "#38bdf8");

    const beacon = document.createElement("div");
    beacon.className = "beacon";
    el.appendChild(beacon);

    if (item.label) {
      const lbl = document.createElement("div");
      lbl.className = "mark-label";
      lbl.textContent = item.label;
      el.appendChild(lbl);
    }
    el.appendChild(createCloseBtn(item.id));
    attachHoverHandlers(el);
    marksLayer.appendChild(el);
    marks.set(item.id, { kind: "dom", el });
    return;
  }

  if (item.kind === "rect") {
    const x1 = Math.min(item.x, item.x2 ?? item.x + 12);
    const y1 = Math.min(item.y, item.y2 ?? item.y + 8);
    const w = Math.max(3, Math.abs((item.x2 ?? item.x + 12) - item.x));
    const h = Math.max(3, Math.abs((item.y2 ?? item.y + 8) - item.y));

    const el = document.createElement("div");
    el.className = "mark-rect";
    el.style.left = `${x1}%`;
    el.style.top = `${y1}%`;
    el.style.width = `${w}%`;
    el.style.height = `${h}%`;
    el.style.setProperty("--c", item.color || "#22d3ee");

    if (item.label) {
      const lbl = document.createElement("div");
      lbl.className = "mark-label";
      lbl.textContent = item.label;
      el.appendChild(lbl);
    }
    el.appendChild(createCloseBtn(item.id));
    attachHoverHandlers(el);
    marksLayer.appendChild(el);
    marks.set(item.id, { kind: "dom", el });
    return;
  }

  if (item.kind === "circle") {
    const dx = Math.abs((item.x2 ?? item.x + 6) - item.x);
    const dy = Math.abs((item.y2 ?? item.y + 6) - item.y);
    const diameter = Math.max(48, Math.hypot(dx * window.innerWidth / 100, dy * window.innerHeight / 100) * 1.4);

    const el = document.createElement("div");
    el.className = "mark-circle";
    el.style.left = `${item.x}%`;
    el.style.top = `${item.y}%`;
    el.style.width = `${diameter}px`;
    el.style.height = `${diameter}px`;
    el.style.setProperty("--c", item.color || "#38bdf8");

    if (item.label) {
      const lbl = document.createElement("div");
      lbl.className = "mark-label";
      lbl.style.position = "absolute";
      lbl.style.bottom = "-30px";
      lbl.style.left = "50%";
      lbl.style.transform = "translateX(-50%)";
      lbl.textContent = item.label;
      el.appendChild(lbl);
    }
    el.appendChild(createCloseBtn(item.id));
    attachHoverHandlers(el);
    marksLayer.appendChild(el);
    marks.set(item.id, { kind: "dom", el });
    return;
  }

  if (item.kind === "arrow") {
    const ns = "http://www.w3.org/2000/svg";
    const x1 = (item.x / 100) * window.innerWidth;
    const y1 = (item.y / 100) * window.innerHeight;
    const x2 = ((item.x2 ?? item.x + 10) / 100) * window.innerWidth;
    const y2 = ((item.y2 ?? item.y + 6) / 100) * window.innerHeight;
    const color = item.color || "#38bdf8";

    const g = document.createElementNS(ns, "g");
    const markerId = `arrow-${item.id}`;
    const defs = document.createElementNS(ns, "defs");
    const marker = document.createElementNS(ns, "marker");
    marker.setAttribute("id", markerId);
    marker.setAttribute("markerWidth", "10");
    marker.setAttribute("markerHeight", "10");
    marker.setAttribute("refX", "8");
    marker.setAttribute("refY", "3");
    marker.setAttribute("orient", "auto");
    const tip = document.createElementNS(ns, "path");
    tip.setAttribute("d", "M0,0 L0,6 L9,3 z");
    tip.setAttribute("fill", color);
    marker.appendChild(tip);
    defs.appendChild(marker);
    g.appendChild(defs);

    const line = document.createElementNS(ns, "line");
    line.setAttribute("x1", x1);
    line.setAttribute("y1", y1);
    line.setAttribute("x2", x2);
    line.setAttribute("y2", y2);
    line.setAttribute("stroke", color);
    line.setAttribute("stroke-width", "3.5");
    line.setAttribute("stroke-linecap", "round");
    line.setAttribute("marker-end", `url(#${markerId})`);
    g.appendChild(line);
    svgLayer.appendChild(g);

    const anchor = document.createElement("div");
    anchor.className = "mark-pointer";
    anchor.style.left = `${item.x}%`;
    anchor.style.top = `${item.y}%`;
    if (item.label) {
      const lbl = document.createElement("div");
      lbl.className = "mark-label";
      lbl.style.setProperty("--c", color);
      lbl.textContent = item.label;
      anchor.appendChild(lbl);
    }
    anchor.appendChild(createCloseBtn(item.id));
    attachHoverHandlers(anchor);
    marksLayer.appendChild(anchor);
    marks.set(item.id, { kind: "svg+dom", svgEl: g, el: anchor });
    return;
  }

  if (item.kind === "note") {
    const el = document.createElement("div");
    el.className = "mark-note";
    el.style.left = `${item.x ?? 50}%`;
    el.style.top = `${item.y ?? 15}%`;
    el.style.setProperty("--fg", item.text_color || "#f8fafc");
    el.style.setProperty("--bg", item.bg_color || "#0f172a");
    el.textContent = item.text || "";
    el.appendChild(createCloseBtn(item.id));
    attachHoverHandlers(el);
    marksLayer.appendChild(el);
    marks.set(item.id, { kind: "dom", el });
  }
}

function removeMark(id) {
  const entry = marks.get(id);
  if (!entry) return;
  if (entry.el && entry.el.parentNode) entry.el.parentNode.removeChild(entry.el);
  if (entry.svgEl && entry.svgEl.parentNode) entry.svgEl.parentNode.removeChild(entry.svgEl);
  marks.delete(id);
}

function clearMarks() {
  marksLayer.innerHTML = "";
  svgLayer.innerHTML = "";
  marks.clear();
  hoverCount = 0;
  setInteractive(false);
}

function updateCursor(msg) {
  if (!msg.visible) {
    agentCursor.classList.add("hidden");
    return;
  }
  agentCursor.classList.remove("hidden");
  agentCursor.style.left = `${msg.x}%`;
  agentCursor.style.top = `${msg.y}%`;
  cursorLabel.textContent = msg.label || "OpenDive";
  if (msg.state === "clicking") {
    agentCursor.classList.remove("clicking");
    // force reflow to replay ripple animation
    void agentCursor.offsetWidth;
    agentCursor.classList.add("clicking");
  }
}

async function connectWS() {
  const url = await window.opendive.getBackendUrl();
  ws = new WebSocket(url);

  ws.onmessage = (evt) => {
    let msg;
    try {
      msg = JSON.parse(evt.data);
    } catch {
      return;
    }
    if (msg.type === "overlay_add") addMark(msg.item);
    else if (msg.type === "overlay_remove") removeMark(msg.id);
    else if (msg.type === "overlay_clear") clearMarks();
    else if (msg.type === "agent_cursor") updateCursor(msg);
  };

  ws.onclose = () => {
    setTimeout(connectWS, 1500);
  };
}

connectWS();
