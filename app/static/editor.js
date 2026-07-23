"use strict";

/* Editor manual estilo PowerPoint.
 * O slide roda num iframe same-origin em tamanho nativo (1920x1080);
 * o zoom visual é feito por transform:scale() no wrapper do documento pai,
 * assim todos os getBoundingClientRect() do iframe saem em px nativos. */

const SLIDE_W = 1920;
const SLIDE_H = 1080;
const MIN_SIZE = 20;
const MAX_UNDO = 50;

const pathParts = location.pathname.split("/").filter(Boolean); // ["editor", deck, n]
const deckId = pathParts[1];
const slideNumber = Number(pathParts[2]);
const slidePad = String(slideNumber).padStart(2, "0");

const iframe = document.querySelector("#slide-frame");
const stage = document.querySelector("#slide-stage");
const viewport = document.querySelector("#canvas-viewport");
const canvasArea = document.querySelector("#canvas-area");
const overlay = document.querySelector("#selection-overlay");
const dragShield = document.querySelector("#drag-shield");
const thumbsEl = document.querySelector("#thumbs");
const titleEl = document.querySelector("#editor-title");
const statusEl = document.querySelector("#save-status");

const btnUndo = document.querySelector("#btn-undo");
const btnRedo = document.querySelector("#btn-redo");
const btnBold = document.querySelector("#btn-bold");
const btnItalic = document.querySelector("#btn-italic");
const btnUnderline = document.querySelector("#btn-underline");
const fontFamilySelect = document.querySelector("#font-family");
const fontSizeSelect = document.querySelector("#font-size");
const textColorInput = document.querySelector("#text-color");
const textColorSwatch = document.querySelector("#text-color-swatch");
const btnAlignLeft = document.querySelector("#btn-align-left");
const btnAlignCenter = document.querySelector("#btn-align-center");
const btnAlignRight = document.querySelector("#btn-align-right");
const btnInsertText = document.querySelector("#btn-insert-text");
const btnInsertImage = document.querySelector("#btn-insert-image");
const btnInsertRect = document.querySelector("#btn-insert-rect");
const btnBringFront = document.querySelector("#btn-bring-front");
const btnSendBack = document.querySelector("#btn-send-back");
const btnDuplicate = document.querySelector("#btn-duplicate");
const btnDelete = document.querySelector("#btn-delete");
const btnSave = document.querySelector("#btn-save");
const btnDownload = document.querySelector("#btn-download");
const btnBack = document.querySelector("#btn-back");
const imageFileInput = document.querySelector("#image-file");

const aiForm = document.querySelector("#ai-form");
const aiInput = document.querySelector("#ai-input");
const aiButton = document.querySelector("#btn-ai");
const aiStatus = document.querySelector("#ai-status");

const inspX = document.querySelector("#insp-x");
const inspY = document.querySelector("#insp-y");
const inspW = document.querySelector("#insp-w");
const inspH = document.querySelector("#insp-h");
const inspFill = document.querySelector("#insp-fill");
const inspectorInputs = [inspX, inspY, inspW, inspH, inspFill];

let scale = 1;
let idoc = null;
let slideEl = null;
let selected = null;
let editingEl = null;
let editBaseline = "";
let gesture = null;
let undoStack = [];
let redoStack = [];
let savedSnapshot = "";
let savedLabel = "";
let dirty = false;
let saving = false;
let aiBusy = false;
let zTop = 0;
let zBottom = 0;
let nextEditableId = 1;
let snapshotTimer = null;

function pad2(number) {
  return String(number).padStart(2, "0");
}

/* ---------- status salvo / não salvo ---------- */

function setStatus(state, text) {
  statusEl.dataset.state = state;
  statusEl.textContent = text;
}

function updateSaveStatus() {
  if (saving) {
    setStatus("dirty", "Salvando…");
    return;
  }
  const top = undoStack[undoStack.length - 1] || "";
  dirty = top !== savedSnapshot;
  if (dirty) setStatus("dirty", "Alterações não salvas");
  else setStatus(savedLabel ? "saved" : "clean", savedLabel || "Sem alterações");
}

/* ---------- escala do canvas ---------- */

function fitCanvas() {
  const rect = canvasArea.getBoundingClientRect();
  const pad = 48;
  scale = Math.min((rect.width - pad) / SLIDE_W, (rect.height - pad) / SLIDE_H);
  scale = Math.max(0.05, Math.min(scale, 1));
  stage.style.transform = `scale(${scale})`;
  viewport.style.width = `${SLIDE_W * scale}px`;
  viewport.style.height = `${SLIDE_H * scale}px`;
  syncSelectionUI();
}

/* ---------- congelamento de layout ---------- */

function freezeLayout() {
  slideEl = idoc.querySelector(".slide") || idoc.body;
  slideEl.setAttribute("data-editor-root", "1");

  const slideRect = slideEl.getBoundingClientRect();
  const children = [...slideEl.children].filter(el => {
    const tag = el.tagName;
    if (tag === "SCRIPT" || tag === "STYLE" || tag === "LINK" || tag === "TEMPLATE") return false;
    return idoc.defaultView.getComputedStyle(el).display !== "none";
  });

  // Captura todos os rects ANTES de mutar qualquer elemento.
  const rects = children.map(el => el.getBoundingClientRect());

  children.forEach((el, index) => {
    const rect = rects[index];
    el.style.position = "absolute";
    el.style.left = `${Math.round(rect.left - slideRect.left)}px`;
    el.style.top = `${Math.round(rect.top - slideRect.top)}px`;
    el.style.width = `${Math.round(rect.width)}px`;
    el.style.height = `${Math.round(rect.height)}px`;
    el.style.margin = "0";
    el.style.boxSizing = "border-box";
    el.setAttribute("data-editable-id", String(nextEditableId));
    nextEditableId += 1;
  });

  slideEl.style.position = "relative";
  slideEl.style.width = `${SLIDE_W}px`;
  slideEl.style.height = `${SLIDE_H}px`;
  slideEl.style.margin = "0";
  slideEl.style.overflow = "hidden";

  const editorStyle = idoc.createElement("style");
  editorStyle.setAttribute("data-editor-only", "1");
  editorStyle.textContent = `
    html, body { margin: 0; overflow: hidden; }
    [data-editable-id] { cursor: move; }
    [data-editable-id]:hover { outline: 1.5px dashed rgba(216, 29, 51, 0.75); outline-offset: -1.5px; }
    [data-editable-id][contenteditable="true"] { cursor: text; outline: 2px solid rgba(216, 29, 51, 0.9); outline-offset: -2px; }
  `;
  idoc.head.append(editorStyle);
}

function recomputeZBounds() {
  zTop = 0;
  zBottom = 0;
  for (const el of slideEl.querySelectorAll("[data-editable-id]")) {
    const z = parseInt(el.style.zIndex, 10);
    if (Number.isNaN(z)) continue;
    zTop = Math.max(zTop, z);
    zBottom = Math.min(zBottom, z);
  }
}

function recomputeNextId() {
  let max = 0;
  for (const el of slideEl.querySelectorAll("[data-editable-id]")) {
    max = Math.max(max, Number(el.getAttribute("data-editable-id")) || 0);
  }
  nextEditableId = max + 1;
}

/* ---------- seleção e overlay ---------- */

function select(el) {
  if (selected === el) {
    syncSelectionUI();
    return;
  }
  selected = el;
  document.body.classList.add("has-selection");
  for (const input of inspectorInputs) input.disabled = false;
  syncRibbonState();
  syncSelectionUI();
}

function deselect() {
  if (editingEl) exitTextEdit();
  selected = null;
  overlay.hidden = true;
  document.body.classList.remove("has-selection");
  for (const input of inspectorInputs) {
    input.disabled = true;
    if (input.type === "number") input.value = "";
  }
  syncRibbonState();
}

function elementGeometry(el) {
  return {
    x: parseFloat(el.style.left) || 0,
    y: parseFloat(el.style.top) || 0,
    w: parseFloat(el.style.width) || el.getBoundingClientRect().width,
    h: parseFloat(el.style.height) || el.getBoundingClientRect().height,
  };
}

function rgbToHex(rgb) {
  const match = /rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([\d.]+))?\)/.exec(rgb || "");
  if (!match) return "#ffffff";
  if (match[4] !== undefined && parseFloat(match[4]) === 0) return "#ffffff";
  const toHex = channel => Number(channel).toString(16).padStart(2, "0");
  return `#${toHex(match[1])}${toHex(match[2])}${toHex(match[3])}`;
}

function syncSelectionUI() {
  if (!selected || !idoc) {
    overlay.hidden = true;
    return;
  }
  if (!selected.isConnected) {
    deselect();
    return;
  }
  const rect = selected.getBoundingClientRect();
  overlay.hidden = false;
  overlay.style.left = `${rect.left * scale}px`;
  overlay.style.top = `${rect.top * scale}px`;
  overlay.style.width = `${rect.width * scale}px`;
  overlay.style.height = `${rect.height * scale}px`;

  const geometry = elementGeometry(selected);
  if (document.activeElement !== inspX) inspX.value = Math.round(geometry.x);
  if (document.activeElement !== inspY) inspY.value = Math.round(geometry.y);
  if (document.activeElement !== inspW) inspW.value = Math.round(geometry.w);
  if (document.activeElement !== inspH) inspH.value = Math.round(geometry.h);
  if (document.activeElement !== inspFill) {
    inspFill.value = rgbToHex(idoc.defaultView.getComputedStyle(selected).backgroundColor);
  }
}

function syncRibbonState() {
  const hasSelection = Boolean(selected);
  for (const btn of [btnBringFront, btnSendBack, btnDuplicate, btnDelete]) {
    btn.disabled = !hasSelection;
  }
}

/* ---------- snapshots (undo/redo) ---------- */

function slideSnapshotHtml() {
  const clone = slideEl.cloneNode(true);
  clone.removeAttribute("contenteditable");
  for (const node of clone.querySelectorAll("[contenteditable]")) {
    node.removeAttribute("contenteditable");
  }
  return clone.outerHTML;
}

function snapshot() {
  if (!slideEl) return;
  clearTimeout(snapshotTimer);
  snapshotTimer = null;
  const html = slideSnapshotHtml();
  if (undoStack[undoStack.length - 1] === html) {
    updateSaveStatus();
    return;
  }
  undoStack.push(html);
  if (undoStack.length > MAX_UNDO) undoStack.shift();
  redoStack = [];
  syncUndoButtons();
  updateSaveStatus();
}

function scheduleSnapshot() {
  clearTimeout(snapshotTimer);
  snapshotTimer = setTimeout(snapshot, 400);
}

function restore(html) {
  if (editingEl) {
    editingEl.removeEventListener("blur", onEditBlur);
    editingEl = null;
  }
  selected = null;
  slideEl.outerHTML = html;
  slideEl = idoc.querySelector("[data-editor-root]") || idoc.querySelector(".slide") || idoc.body;
  recomputeZBounds();
  recomputeNextId();
  deselect();
  syncUndoButtons();
  updateSaveStatus();
}

function undo() {
  if (editingEl || undoStack.length < 2) return;
  redoStack.push(undoStack.pop());
  restore(undoStack[undoStack.length - 1]);
}

function redo() {
  if (editingEl || !redoStack.length) return;
  const html = redoStack.pop();
  undoStack.push(html);
  if (undoStack.length > MAX_UNDO) undoStack.shift();
  restore(html);
}

function syncUndoButtons() {
  btnUndo.disabled = undoStack.length < 2;
  btnRedo.disabled = !redoStack.length;
}

/* ---------- gestos: mover e redimensionar ---------- */

function beginGestureTracking() {
  window.addEventListener("mousemove", onGestureMove);
  window.addEventListener("mouseup", onGestureEnd);
  if (idoc) {
    idoc.addEventListener("mousemove", onGestureMove);
    idoc.addEventListener("mouseup", onGestureEnd);
  }
}

function endGestureTracking() {
  window.removeEventListener("mousemove", onGestureMove);
  window.removeEventListener("mouseup", onGestureEnd);
  if (idoc) {
    idoc.removeEventListener("mousemove", onGestureMove);
    idoc.removeEventListener("mouseup", onGestureEnd);
  }
}

function startMoveGesture(event, el) {
  const geometry = elementGeometry(el);
  gesture = {
    type: "move",
    el,
    startScreenX: event.screenX,
    startScreenY: event.screenY,
    startLeft: geometry.x,
    startTop: geometry.y,
    moved: false,
  };
  beginGestureTracking();
}

function startResizeGesture(event, handle) {
  if (!selected) return;
  event.preventDefault();
  const geometry = elementGeometry(selected);
  gesture = {
    type: "resize",
    el: selected,
    handle,
    startScreenX: event.screenX,
    startScreenY: event.screenY,
    startLeft: geometry.x,
    startTop: geometry.y,
    startW: geometry.w,
    startH: geometry.h,
    moved: false,
  };
  dragShield.hidden = false;
  beginGestureTracking();
}

function onGestureMove(event) {
  if (!gesture) return;
  // screenX/screenY são um referencial comum ao pai e ao iframe;
  // o delta em px de tela é convertido para px nativos do slide pela escala.
  const dxScreen = event.screenX - gesture.startScreenX;
  const dyScreen = event.screenY - gesture.startScreenY;
  if (!gesture.moved && Math.hypot(dxScreen, dyScreen) < 3) return;
  gesture.moved = true;
  dragShield.hidden = false;

  const dx = dxScreen / scale;
  const dy = dyScreen / scale;
  const el = gesture.el;

  if (gesture.type === "move") {
    el.style.left = `${Math.round(gesture.startLeft + dx)}px`;
    el.style.top = `${Math.round(gesture.startTop + dy)}px`;
  } else {
    let width = gesture.startW;
    let height = gesture.startH;
    let left = gesture.startLeft;
    let top = gesture.startTop;
    if (gesture.handle.includes("e")) width = Math.max(MIN_SIZE, gesture.startW + dx);
    if (gesture.handle.includes("w")) {
      width = Math.max(MIN_SIZE, gesture.startW - dx);
      left = gesture.startLeft + (gesture.startW - width);
    }
    if (gesture.handle.includes("s")) height = Math.max(MIN_SIZE, gesture.startH + dy);
    if (gesture.handle.includes("n")) {
      height = Math.max(MIN_SIZE, gesture.startH - dy);
      top = gesture.startTop + (gesture.startH - height);
    }
    el.style.left = `${Math.round(left)}px`;
    el.style.top = `${Math.round(top)}px`;
    el.style.width = `${Math.round(width)}px`;
    el.style.height = `${Math.round(height)}px`;
  }
  syncSelectionUI();
}

function onGestureEnd() {
  if (!gesture) return;
  const moved = gesture.moved;
  gesture = null;
  dragShield.hidden = true;
  endGestureTracking();
  if (moved) snapshot();
}

/* ---------- edição de texto inline ---------- */

function enterTextEdit(el, clickX, clickY) {
  if (!el || el.tagName === "IMG" || el.tagName === "SVG") return;
  if (editingEl === el) return;
  if (editingEl) exitTextEdit();
  editingEl = el;
  editBaseline = el.innerHTML;
  el.setAttribute("contenteditable", "true");
  el.addEventListener("blur", onEditBlur);
  el.focus();
  if (clickX !== undefined && idoc.caretRangeFromPoint) {
    const range = idoc.caretRangeFromPoint(clickX, clickY);
    if (range) {
      const sel = idoc.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
    }
  }
}

function exitTextEdit() {
  if (!editingEl) return;
  const el = editingEl;
  el.removeEventListener("blur", onEditBlur);
  el.removeAttribute("contenteditable");
  editingEl = null;
  el.blur();
  if (el.innerHTML !== editBaseline) snapshot();
}

function onEditBlur() {
  exitTextEdit();
}

/* ---------- formatação ---------- */

function focusTextSelection() {
  if (!editingEl) return false;
  editingEl.focus();
  try {
    idoc.execCommand("styleWithCSS", false, true);
  } catch (error) {
    /* alguns comandos não suportam styleWithCSS; segue sem */
  }
  return true;
}

function toggleFormat(kind) {
  if (focusTextSelection()) {
    idoc.execCommand(kind, false, null);
    scheduleSnapshot();
    return;
  }
  if (!selected) return;
  const view = idoc.defaultView.getComputedStyle(selected);
  if (kind === "bold") {
    const isOn = parseInt(view.fontWeight, 10) >= 600;
    selected.style.fontWeight = isOn ? "400" : "700";
  } else if (kind === "italic") {
    selected.style.fontStyle = view.fontStyle === "italic" ? "normal" : "italic";
  } else if (kind === "underline") {
    const isOn = (view.textDecorationLine || view.textDecoration || "").includes("underline");
    selected.style.textDecoration = isOn ? "none" : "underline";
  }
  snapshot();
}

function applyFontFamily(family) {
  if (!family) return;
  if (focusTextSelection()) {
    idoc.execCommand("fontName", false, family);
    scheduleSnapshot();
    return;
  }
  if (!selected) return;
  selected.style.fontFamily = family;
  snapshot();
}

function applyFontSize(px) {
  if (!px) return;
  if (focusTextSelection()) {
    // execCommand só aceita 1-7; usa 7 como marcador e converte para px.
    idoc.execCommand("fontSize", false, "7");
    for (const font of idoc.querySelectorAll('font[size="7"]')) {
      font.removeAttribute("size");
      font.style.fontSize = `${px}px`;
    }
    for (const span of idoc.querySelectorAll('span[style*="xxx-large"]')) {
      span.style.fontSize = `${px}px`;
    }
    scheduleSnapshot();
    return;
  }
  if (!selected) return;
  selected.style.fontSize = `${px}px`;
  snapshot();
}

function applyTextColor(color) {
  textColorSwatch.style.background = color;
  if (focusTextSelection()) {
    idoc.execCommand("foreColor", false, color);
    scheduleSnapshot();
    return;
  }
  if (!selected) return;
  selected.style.color = color;
  scheduleSnapshot(); // o picker dispara "input" continuamente durante o arrasto
}

function applyAlign(direction) {
  const target = editingEl || selected;
  if (!target) return;
  target.style.textAlign = direction;
  snapshot();
}

/* ---------- inserir elementos ---------- */

function insertElement(el, width, height) {
  el.style.position = "absolute";
  el.style.left = `${Math.round((SLIDE_W - width) / 2)}px`;
  el.style.top = `${Math.round((SLIDE_H - height) / 2)}px`;
  el.style.width = `${Math.round(width)}px`;
  el.style.height = `${Math.round(height)}px`;
  el.style.margin = "0";
  el.style.boxSizing = "border-box";
  zTop += 1;
  el.style.zIndex = String(zTop);
  el.setAttribute("data-editable-id", String(nextEditableId));
  nextEditableId += 1;
  slideEl.append(el);
  select(el);
  snapshot();
}

function insertTextBox() {
  if (!slideEl) return;
  const box = idoc.createElement("div");
  box.textContent = "Digite o texto";
  box.style.fontSize = "32px";
  box.style.lineHeight = "1.3";
  box.style.padding = "8px";
  box.style.color = "#1a1a1a";
  insertElement(box, 480, 80);
}

function insertRectangle() {
  if (!slideEl) return;
  const rect = idoc.createElement("div");
  rect.style.background = "#d81d33";
  rect.style.borderRadius = "8px";
  insertElement(rect, 320, 200);
}

function insertImageFromDataUri(dataUri) {
  const probe = new Image();
  probe.onload = () => {
    let width = probe.naturalWidth || 480;
    let height = probe.naturalHeight || 320;
    const maxSide = 600;
    const ratio = Math.min(1, maxSide / Math.max(width, height));
    width = Math.max(MIN_SIZE, Math.round(width * ratio));
    height = Math.max(MIN_SIZE, Math.round(height * ratio));
    const img = idoc.createElement("img");
    img.src = dataUri;
    img.alt = "";
    img.style.objectFit = "contain";
    insertElement(img, width, height);
  };
  probe.src = dataUri;
}

/* ---------- organizar ---------- */

function bringToFront() {
  if (!selected) return;
  zTop += 1;
  selected.style.zIndex = String(zTop);
  snapshot();
}

function sendToBack() {
  if (!selected) return;
  zBottom -= 1;
  selected.style.zIndex = String(zBottom);
  snapshot();
}

function duplicateSelected() {
  if (!selected) return;
  if (editingEl) exitTextEdit();
  const clone = selected.cloneNode(true);
  clone.removeAttribute("contenteditable");
  const geometry = elementGeometry(selected);
  clone.style.left = `${Math.round(geometry.x + 24)}px`;
  clone.style.top = `${Math.round(geometry.y + 24)}px`;
  zTop += 1;
  clone.style.zIndex = String(zTop);
  clone.setAttribute("data-editable-id", String(nextEditableId));
  nextEditableId += 1;
  for (const inner of clone.querySelectorAll("[data-editable-id]")) {
    inner.removeAttribute("data-editable-id");
  }
  slideEl.append(clone);
  select(clone);
  snapshot();
}

function deleteSelected() {
  if (!selected) return;
  if (editingEl) exitTextEdit();
  selected.remove();
  deselect();
  snapshot();
}

function nudgeSelected(dx, dy) {
  if (!selected) return;
  const geometry = elementGeometry(selected);
  selected.style.left = `${Math.round(geometry.x + dx)}px`;
  selected.style.top = `${Math.round(geometry.y + dy)}px`;
  syncSelectionUI();
  scheduleSnapshot();
}

/* ---------- serialização, salvar e baixar ---------- */

function serializeSlide() {
  const clone = idoc.documentElement.cloneNode(true);
  for (const el of clone.querySelectorAll("[data-editable-id]")) {
    el.removeAttribute("data-editable-id");
  }
  for (const el of clone.querySelectorAll("[contenteditable]")) {
    el.removeAttribute("contenteditable");
  }
  for (const el of clone.querySelectorAll("[data-editor-root]")) {
    el.removeAttribute("data-editor-root");
  }
  for (const el of clone.querySelectorAll("style[data-editor-only]")) {
    el.remove();
  }
  return `<!doctype html>\n${clone.outerHTML}`;
}

async function save() {
  if (saving || !idoc) return;
  if (editingEl) exitTextEdit();
  snapshot();
  saving = true;
  btnSave.disabled = true;
  updateSaveStatus();
  try {
    const response = await fetch(`/api/decks/${deckId}/slides/${slideNumber}/manual-save`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ html: serializeSlide() }),
    });
    const body = await response.json();
    if (!response.ok) {
      throw new Error(body.detail || "Não foi possível salvar o slide.");
    }
    savedSnapshot = undoStack[undoStack.length - 1] || "";
    const now = new Date();
    savedLabel = `Salvo às ${pad2(now.getHours())}:${pad2(now.getMinutes())}`;
    saving = false;
    updateSaveStatus();
    refreshThumb(slideNumber, body.screenshot_url);
  } catch (error) {
    saving = false;
    setStatus("error", error.message || "Erro ao salvar.");
  } finally {
    btnSave.disabled = false;
  }
}

const dataUriCache = new Map();

async function toDataURI(url) {
  if (dataUriCache.has(url)) return dataUriCache.get(url);
  const response = await fetch(url);
  if (!response.ok) throw new Error(`Falha ao embutir ${url}`);
  const blob = await response.blob();
  const dataUri = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error(`Falha ao ler ${url}`));
    reader.readAsDataURL(blob);
  });
  dataUriCache.set(url, dataUri);
  return dataUri;
}

const CSS_URL_PATTERN = /url\((['"]?)(\/(?:output|assets)\/[^)'"]+)\1\)/g;

async function inlineCssUrls(text) {
  const urls = new Set();
  for (const match of text.matchAll(CSS_URL_PATTERN)) {
    urls.add(match[2]);
  }
  let result = text;
  for (const url of urls) {
    try {
      const dataUri = await toDataURI(url);
      result = result.split(`url(${url})`).join(`url(${dataUri})`)
        .split(`url('${url}')`).join(`url('${dataUri}')`)
        .split(`url("${url}")`).join(`url("${dataUri}")`);
    } catch (error) {
      /* mantém a URL original se o fetch falhar */
    }
  }
  return result;
}

async function download() {
  if (!idoc) return;
  if (editingEl) exitTextEdit();
  btnDownload.disabled = true;
  try {
    const doc = new DOMParser().parseFromString(serializeSlide(), "text/html");

    for (const img of doc.querySelectorAll("img[src]")) {
      const src = img.getAttribute("src");
      if (src.startsWith("/output/") || src.startsWith("/assets/")) {
        try {
          img.setAttribute("src", await toDataURI(src));
        } catch (error) {
          /* mantém src original */
        }
      }
    }

    for (const el of doc.querySelectorAll("[style]")) {
      const style = el.getAttribute("style");
      if (style && style.includes("url(")) {
        el.setAttribute("style", await inlineCssUrls(style));
      }
    }

    for (const styleTag of doc.querySelectorAll("style")) {
      if (styleTag.textContent.includes("url(")) {
        styleTag.textContent = await inlineCssUrls(styleTag.textContent);
      }
    }

    const html = `<!doctype html>\n${doc.documentElement.outerHTML}`;
    const blob = new Blob([html], { type: "text/html" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `slide-${slidePad}.html`;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  } finally {
    btnDownload.disabled = false;
  }
}

/* ---------- IA ---------- */

async function submitAiEdit(event) {
  event.preventDefault();
  const instruction = aiInput.value.trim();
  if (!instruction || aiBusy) return;
  if (dirty) {
    const proceed = window.confirm(
      "Há alterações manuais não salvas. A IA parte da última versão salva e o que não foi salvo será perdido. Continuar?"
    );
    if (!proceed) return;
  }
  aiBusy = true;
  aiInput.disabled = true;
  aiButton.disabled = true;
  aiStatus.textContent = "Aplicando…";
  aiStatus.classList.add("is-busy");
  try {
    const response = await fetch(`/api/decks/${deckId}/slides/${slideNumber}/edit`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instruction }),
    });
    const body = await response.json();
    if (!response.ok) {
      throw new Error(body.detail || "Não foi possível aplicar o ajuste.");
    }
    aiInput.value = "";
    aiStatus.textContent = "Ajuste aplicado";
    refreshThumb(slideNumber, body.screenshot_url);
    loadSlide();
  } catch (error) {
    aiStatus.textContent = error.message || "Erro na IA";
  } finally {
    aiBusy = false;
    aiInput.disabled = false;
    aiButton.disabled = false;
    aiStatus.classList.remove("is-busy");
  }
}

/* ---------- miniaturas ---------- */

function refreshThumb(number, url) {
  const img = thumbsEl.querySelector(`img[data-slide="${number}"]`);
  if (!img) return;
  const base = url || `/output/${deckId}/slides/${pad2(number)}/final.png`;
  img.src = `${base}?t=${Date.now()}`;
}

async function loadThumbs() {
  try {
    const response = await fetch(`/api/decks/${deckId}`);
    if (!response.ok) return;
    const report = await response.json();
    thumbsEl.replaceChildren();
    for (const slide of report.slides || []) {
      const number = slide.slide_number;
      const item = document.createElement("li");
      item.className = "thumb";
      item.dataset.slide = String(number);
      if (number === slideNumber) item.classList.add("is-active");
      const scoreLabel =
        slide.content_status === "empty"
          ? "Divisor"
          : typeof slide.best_score === "number"
            ? slide.best_score.toFixed(1)
            : "";
      item.innerHTML = `
        <img data-slide="${number}" src="/output/${deckId}/slides/${pad2(number)}/final.png?t=${Date.now()}" alt="Slide ${pad2(number)}">
        <span class="thumb-caption body-small-strong"><span>${pad2(number)}</span><span>${scoreLabel}</span></span>`;
      thumbsEl.append(item);
    }
  } catch (error) {
    /* painel de miniaturas é opcional; segue sem */
  }
}

thumbsEl.addEventListener("click", event => {
  const item = event.target.closest(".thumb");
  if (!item) return;
  const number = Number(item.dataset.slide);
  if (number === slideNumber) return;
  if (dirty && !window.confirm("Há alterações não salvas neste slide. Sair mesmo assim?")) return;
  window.removeEventListener("beforeunload", onBeforeUnload);
  location.href = `/editor/${deckId}/${number}`;
});

/* ---------- carregamento do slide no iframe ---------- */

function loadSlide() {
  deselect();
  undoStack = [];
  redoStack = [];
  savedSnapshot = "";
  savedLabel = "";
  dirty = false;
  syncUndoButtons();
  setStatus("clean", "Carregando…");
  iframe.src = `/output/${deckId}/slides/${slidePad}/final.html?t=${Date.now()}`;
}

async function onFrameLoad() {
  try {
    idoc = iframe.contentDocument;
    if (!idoc || !idoc.body) throw new Error("Documento do slide inacessível.");
  } catch (error) {
    setStatus("error", "Não foi possível carregar o slide.");
    return;
  }

  // Espera as fontes para congelar o layout com medidas corretas.
  try {
    await Promise.race([
      idoc.fonts ? idoc.fonts.ready : Promise.resolve(),
      new Promise(resolve => setTimeout(resolve, 1500)),
    ]);
  } catch (error) {
    /* segue com as medidas atuais */
  }

  freezeLayout();
  recomputeZBounds();
  bindIframe();

  undoStack = [slideSnapshotHtml()];
  redoStack = [];
  savedSnapshot = undoStack[0];
  syncUndoButtons();
  updateSaveStatus();
  fitCanvas();
}

function closestEditable(target) {
  return target && target.closest ? target.closest("[data-editable-id]") : null;
}

function bindIframe() {
  idoc.addEventListener("mousedown", event => {
    const el = closestEditable(event.target);
    if (editingEl && el !== editingEl) exitTextEdit();
    if (!el) {
      deselect();
      return;
    }
    if (el === editingEl) return; // deixa o caret/seleção de texto trabalhar
    select(el);
    event.preventDefault(); // evita seleção nativa de texto durante o drag
    startMoveGesture(event, el);
  });

  idoc.addEventListener("dblclick", event => {
    const el = closestEditable(event.target);
    if (!el) return;
    select(el);
    enterTextEdit(el, event.clientX, event.clientY);
  });

  idoc.addEventListener("keydown", handleShortcut);
}

/* ---------- atalhos de teclado ---------- */

function handleShortcut(event) {
  const mod = event.metaKey || event.ctrlKey;
  const key = event.key.toLowerCase();
  const target = event.target;
  const inFormField =
    target &&
    (target.tagName === "INPUT" || target.tagName === "SELECT" || target.tagName === "TEXTAREA");

  if (mod && key === "s") {
    event.preventDefault();
    save();
    return;
  }
  if (inFormField) return;

  if (mod && key === "z") {
    if (editingEl) return; // deixa o undo nativo do contenteditable agir
    event.preventDefault();
    if (event.shiftKey) redo();
    else undo();
    return;
  }
  if (mod && key === "y") {
    if (editingEl) return;
    event.preventDefault();
    redo();
    return;
  }
  if (mod && key === "b") {
    event.preventDefault();
    toggleFormat("bold");
    return;
  }
  if (mod && key === "i") {
    event.preventDefault();
    toggleFormat("italic");
    return;
  }
  if (mod && key === "u") {
    event.preventDefault();
    toggleFormat("underline");
    return;
  }
  if (mod && key === "d") {
    event.preventDefault();
    duplicateSelected();
    return;
  }

  if (editingEl) {
    if (event.key === "Escape") {
      event.preventDefault();
      exitTextEdit();
    }
    return; // Delete/setas pertencem à edição de texto
  }

  if (event.key === "Escape") {
    deselect();
    return;
  }
  if (!selected) return;

  if (event.key === "Delete" || event.key === "Backspace") {
    event.preventDefault();
    deleteSelected();
    return;
  }

  const step = event.shiftKey ? 10 : 1;
  if (event.key === "ArrowLeft") {
    event.preventDefault();
    nudgeSelected(-step, 0);
  } else if (event.key === "ArrowRight") {
    event.preventDefault();
    nudgeSelected(step, 0);
  } else if (event.key === "ArrowUp") {
    event.preventDefault();
    nudgeSelected(0, -step);
  } else if (event.key === "ArrowDown") {
    event.preventDefault();
    nudgeSelected(0, step);
  }
}

/* ---------- inspector ---------- */

function applyInspector() {
  if (!selected) return;
  const x = parseFloat(inspX.value);
  const y = parseFloat(inspY.value);
  const w = parseFloat(inspW.value);
  const h = parseFloat(inspH.value);
  if (!Number.isNaN(x)) selected.style.left = `${x}px`;
  if (!Number.isNaN(y)) selected.style.top = `${y}px`;
  if (!Number.isNaN(w)) selected.style.width = `${Math.max(MIN_SIZE, w)}px`;
  if (!Number.isNaN(h)) selected.style.height = `${Math.max(MIN_SIZE, h)}px`;
  syncSelectionUI();
}

for (const input of [inspX, inspY, inspW, inspH]) {
  input.addEventListener("input", applyInspector);
  input.addEventListener("change", () => {
    applyInspector();
    snapshot();
  });
}

inspFill.addEventListener("input", () => {
  if (!selected) return;
  selected.style.background = inspFill.value;
});
inspFill.addEventListener("change", () => {
  if (!selected) return;
  selected.style.background = inspFill.value;
  snapshot();
});

/* ---------- ligação da ribbon ---------- */

for (const btn of document.querySelectorAll("[data-keep-focus]")) {
  // Impede que o clique na ribbon roube o foco/seleção do contenteditable.
  btn.addEventListener("mousedown", event => event.preventDefault());
}

btnUndo.addEventListener("click", undo);
btnRedo.addEventListener("click", redo);
btnBold.addEventListener("click", () => toggleFormat("bold"));
btnItalic.addEventListener("click", () => toggleFormat("italic"));
btnUnderline.addEventListener("click", () => toggleFormat("underline"));

fontFamilySelect.addEventListener("change", () => {
  applyFontFamily(fontFamilySelect.value);
  fontFamilySelect.value = "";
});

fontSizeSelect.addEventListener("change", () => {
  applyFontSize(parseInt(fontSizeSelect.value, 10));
  fontSizeSelect.value = "";
});

textColorInput.addEventListener("input", () => applyTextColor(textColorInput.value));

btnAlignLeft.addEventListener("click", () => applyAlign("left"));
btnAlignCenter.addEventListener("click", () => applyAlign("center"));
btnAlignRight.addEventListener("click", () => applyAlign("right"));

btnInsertText.addEventListener("click", insertTextBox);
btnInsertRect.addEventListener("click", insertRectangle);
btnInsertImage.addEventListener("click", () => {
  if (!slideEl) return;
  imageFileInput.click();
});

imageFileInput.addEventListener("change", () => {
  const file = imageFileInput.files[0];
  imageFileInput.value = "";
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => insertImageFromDataUri(reader.result);
  reader.readAsDataURL(file);
});

btnBringFront.addEventListener("click", bringToFront);
btnSendBack.addEventListener("click", sendToBack);
btnDuplicate.addEventListener("click", duplicateSelected);
btnDelete.addEventListener("click", deleteSelected);
btnSave.addEventListener("click", save);
btnDownload.addEventListener("click", download);
aiForm.addEventListener("submit", submitAiEdit);

for (const handle of overlay.querySelectorAll(".handle")) {
  handle.addEventListener("mousedown", event => startResizeGesture(event, handle.dataset.handle));
}

canvasArea.addEventListener("mousedown", event => {
  if (event.target === canvasArea || event.target === viewport) deselect();
});

/* ---------- aviso ao sair ---------- */

function onBeforeUnload(event) {
  if (!dirty) return;
  event.preventDefault();
  event.returnValue = "";
}

window.addEventListener("beforeunload", onBeforeUnload);

/* ---------- init ---------- */

function init() {
  if (!deckId || Number.isNaN(slideNumber)) {
    setStatus("error", "URL inválida.");
    return;
  }
  titleEl.textContent = `Slide ${slidePad}`;
  document.title = `Slide ${slidePad} · Editor · MedCof Slide Studio`;
  btnBack.href = `/?deck=${deckId}`;
  textColorSwatch.style.background = textColorInput.value;

  iframe.addEventListener("load", onFrameLoad);
  document.addEventListener("keydown", handleShortcut);
  window.addEventListener("resize", fitCanvas);

  fitCanvas();
  loadThumbs();
  loadSlide();
  if (window.lucide) window.lucide.createIcons();
}

init();
