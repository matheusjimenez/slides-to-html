const form = document.querySelector("#upload-form");
const pptx = document.querySelector("#pptx");
const assets = document.querySelector("#brand-assets");
const pptxName = document.querySelector("#pptx-name");
const assetCount = document.querySelector("#asset-count");
const errorBox = document.querySelector("#form-error");
const button = document.querySelector("#submit-button");
const buttonLabel = button.querySelector("span");
const dropzone = document.querySelector("#pptx-dropzone");

const preview = document.querySelector("#preview");
const previewImage = document.querySelector("#preview-image");
const previewLabel = document.querySelector("#preview-label");
const previewPrevBtn = document.querySelector("#preview-prev");
const previewNextBtn = document.querySelector("#preview-next");
const previewLiveBtn = document.querySelector("#preview-live-btn");
const previewHint = document.querySelector("#preview-hint");
const stageLabel = document.querySelector("#stage-label");
const progressValue = document.querySelector("#progress-value");
const progressBar = document.querySelector("#progress-bar");
const resultLink = document.querySelector("#result-link");
const gallerySection = document.querySelector("#gallery-section");
const gallery = document.querySelector("#gallery");

const cancelButton = document.querySelector("#cancel-button");
const resumeButton = document.querySelector("#resume-button");
const elapsedTime = document.querySelector("#elapsed-time");
const usageTokens = document.querySelector("#usage-tokens");
const usageCost = document.querySelector("#usage-cost");
const slideActivity = document.querySelector("#slide-activity");
const slideList = document.querySelector("#slide-list");
const thinkingFeed = document.querySelector("#thinking-feed");
const thinkingList = document.querySelector("#thinking-list");
const agentsList = document.querySelector("#agents-list");

const AGENT_LABELS = {
  brand_curator: "Brand Curator",
  design_system: "Design System",
  ocr: "OCR",
  content_strategist: "Estrategista",
  designer: "Designer",
  reviewer: "Diretor de Arte",
  brand_guardian: "Brand Guardian",
};

const STAGE_LABELS = {
  extract: "Extraindo PPTX",
  brand: "Identidade visual",
  strategy: "Estratégia",
  wave1: "Onda 1 · Geração",
  wave2: "Onda 2 · Render",
  wave3: "Onda 3 · Crítica",
  empty: "Divisor aplicado",
  slide_complete: "Concluído",
  slide_error: "Erro",
  guardian: "Revisão final",
  complete: "Concluído",
  cancelled: "Cancelado",
  error: "Erro",
};

let currentDeckId = null;
let elapsedInterval = null;
let startedAt = null;
let totalSlidesSeen = 0;
let selectedSlide = null;
let liveSlide = null;
const slideState = new Map();

function refreshIcons(root = document) {
  if (window.lucide) window.lucide.createIcons({ root });
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text;
  return div.innerHTML;
}

function truncate(text, length) {
  if (text.length <= length) return text;
  return `${text.slice(0, length).trim()}…`;
}

function formatCost(value) {
  return `US$ ${(value || 0).toFixed(4)}`;
}

function formatTokens(value) {
  return Math.round(value || 0).toLocaleString("pt-BR");
}

pptx.addEventListener("change", () => {
  pptxName.textContent = pptx.files[0]?.name || "";
});

assets.addEventListener("change", () => {
  const count = assets.files.length;
  assetCount.textContent = count
    ? `${count} asset${count > 1 ? "s" : ""} selecionado${count > 1 ? "s" : ""}`
    : "Opcional";
});

for (const eventName of ["dragenter", "dragover"]) {
  dropzone.addEventListener(eventName, event => {
    event.preventDefault();
    dropzone.classList.add("is-dragging");
  });
}

for (const eventName of ["dragleave", "drop"]) {
  dropzone.addEventListener(eventName, () => dropzone.classList.remove("is-dragging"));
}

fetch("/api/meta")
  .then(response => response.json())
  .then(meta => {
    document.querySelectorAll('[data-model-for="wave1"]').forEach(el => {
      el.textContent = meta.text_model;
    });
    document.querySelectorAll('[data-model-for="wave3"]').forEach(el => {
      el.textContent = meta.vision_model;
    });
    const wave3Desc = document.querySelector("[data-wave3-desc]");
    if (wave3Desc) {
      wave3Desc.textContent =
        `Diretor de Arte · score ≥ ${meta.min_score} · até ${meta.max_iterations} tentativas`;
    }
    if (agentsList && Array.isArray(meta.agents)) {
      agentsList.innerHTML = meta.agents
        .map(
          agent => `
        <li class="agent-row">
          <span class="body-small-strong text-text-default">${escapeHtml(agent.name)}</span>
          <span class="body-small text-text-secondary agent-model">${escapeHtml(agent.model)}</span>
        </li>`
        )
        .join("");
    }
  })
  .catch(() => {});

function startTimer() {
  startedAt = Date.now();
  elapsedTime.textContent = "00:00";
  stopTimer();
  elapsedInterval = setInterval(() => {
    const seconds = Math.floor((Date.now() - startedAt) / 1000);
    const mm = String(Math.floor(seconds / 60)).padStart(2, "0");
    const ss = String(seconds % 60).padStart(2, "0");
    elapsedTime.textContent = `${mm}:${ss}`;
  }, 500);
}

function stopTimer() {
  if (elapsedInterval) clearInterval(elapsedInterval);
  elapsedInterval = null;
}

function initSlideRows(total) {
  totalSlidesSeen = total;
  selectedSlide = null;
  liveSlide = null;
  slideState.clear();
  slideList.replaceChildren();
  slideActivity.hidden = total === 0;
  previewHint.hidden = total === 0;
  for (let number = 1; number <= total; number += 1) {
    slideState.set(number, { stage: "queued" });
    renderSlideRow(number, slideState.get(number));
  }
  updatePreviewControls();
}

function stageText(stage) {
  if (stage === "queued") return "Na fila";
  return STAGE_LABELS[stage] || stage;
}

function renderSlideRow(number, state) {
  let row = slideList.querySelector(`li[data-slide="${number}"]`);
  if (!row) {
    row = document.createElement("li");
    row.className = "slide-row";
    row.dataset.slide = String(number);
    row.tabIndex = 0;
    row.setAttribute("role", "button");
    row.setAttribute("aria-label", `Ver prévia do slide ${String(number).padStart(2, "0")}`);
    row.innerHTML = `
      <span class="slide-row-number body-small-strong">${String(number).padStart(2, "0")}</span>
      <span class="slide-row-stage body-small-strong"></span>
      <span class="slide-row-iter body-small"></span>
      <span class="slide-row-score body-small-strong"></span>`;
    const rows = [...slideList.children];
    const next = rows.find(candidate => Number(candidate.dataset.slide) > number);
    if (next) slideList.insertBefore(row, next);
    else slideList.append(row);
  }
  row.classList.toggle("is-done", Boolean(state.done));
  row.classList.toggle("is-error", Boolean(state.error));
  row.classList.toggle("is-empty", state.contentStatus === "empty");
  row.classList.toggle("is-selected", selectedSlide === number);
  row.querySelector(".slide-row-stage").textContent = stageText(state.stage);
  row.querySelector(".slide-row-iter").textContent = state.iteration
    ? `${state.iteration}/${state.maxIterations || "?"}`
    : "";
  const scoreEl = row.querySelector(".slide-row-score");
  if (state.contentStatus === "empty") {
    scoreEl.textContent = "Divisor";
  } else if (typeof state.score === "number") {
    scoreEl.textContent = state.score.toFixed(1);
  } else {
    scoreEl.textContent = "—";
  }
}

function upsertSlideRow(event) {
  const number = event.slide_number;
  if (!number) return;
  const state = slideState.get(number) || {};
  state.stage = event.stage;
  if (event.iteration) state.iteration = event.iteration;
  if (event.max_iterations) state.maxIterations = event.max_iterations;
  if (typeof event.score === "number") state.score = event.score;
  if (event.stage === "empty") state.contentStatus = "empty";
  state.error = event.stage === "slide_error";
  if (event.stage === "slide_complete" || event.stage === "empty") state.done = true;
  if (event.preview_url) state.previewUrl = event.preview_url;
  slideState.set(number, state);
  slideActivity.hidden = false;
  renderSlideRow(number, state);

  if (event.preview_url) {
    liveSlide = number;
    if (selectedSlide === null || selectedSlide === number) {
      renderPreviewFor(number);
    } else {
      updatePreviewControls();
    }
  }
}

function highlightSelectedRow(number) {
  for (const row of slideList.children) {
    row.classList.toggle("is-selected", Number(row.dataset.slide) === number);
  }
}

function renderPreviewFor(number) {
  const state = slideState.get(number);
  if (state && state.previewUrl) {
    previewImage.src = `${state.previewUrl}?t=${Date.now()}`;
    preview.classList.add("has-image");
  } else {
    preview.classList.remove("has-image");
  }
  preview.classList.toggle("has-selection", Boolean(number));
  previewLabel.textContent = number
    ? state && state.previewUrl
      ? `Slide ${String(number).padStart(2, "0")}`
      : `Slide ${String(number).padStart(2, "0")} · sem prévia ainda`
    : "";
  highlightSelectedRow(number);
  updatePreviewControls();
}

function selectSlide(number) {
  if (!number || number < 1 || number > totalSlidesSeen) return;
  selectedSlide = number;
  renderPreviewFor(number);
}

function followLive() {
  selectedSlide = null;
  if (liveSlide) renderPreviewFor(liveSlide);
  else updatePreviewControls();
}

function stepPreview(delta) {
  if (!totalSlidesSeen) return;
  const current = selectedSlide || liveSlide || 1;
  const next = current + delta;
  if (next < 1 || next > totalSlidesSeen) return;
  selectSlide(next);
}

function updatePreviewControls() {
  const hasSlides = totalSlidesSeen > 0;
  previewPrevBtn.hidden = !hasSlides;
  previewNextBtn.hidden = !hasSlides;
  const current = selectedSlide || liveSlide;
  previewPrevBtn.disabled = !current || current <= 1;
  previewNextBtn.disabled = !current || current >= totalSlidesSeen;
  previewLiveBtn.hidden = !liveSlide || selectedSlide === null || selectedSlide === liveSlide;
}

slideList.addEventListener("click", event => {
  const row = event.target.closest(".slide-row");
  if (!row) return;
  selectSlide(Number(row.dataset.slide));
});

slideList.addEventListener("keydown", event => {
  if (event.key !== "Enter" && event.key !== " ") return;
  const row = event.target.closest(".slide-row");
  if (!row) return;
  event.preventDefault();
  selectSlide(Number(row.dataset.slide));
});

previewPrevBtn.addEventListener("click", () => stepPreview(-1));
previewNextBtn.addEventListener("click", () => stepPreview(1));
previewLiveBtn.addEventListener("click", followLive);

document.addEventListener("keydown", event => {
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  if (!totalSlidesSeen) return;
  const target = event.target;
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || target.isContentEditable) return;
  if (!preview.contains(target) && !slideList.contains(target) && target !== document.body) return;
  event.preventDefault();
  stepPreview(event.key === "ArrowLeft" ? -1 : 1);
});

function updateUsage(event) {
  if (typeof event.total_tokens === "number") usageTokens.textContent = formatTokens(event.total_tokens);
  if (typeof event.total_cost_usd === "number") usageCost.textContent = formatCost(event.total_cost_usd);
  addThinkingEntry(event);
}

function addThinkingEntry(event) {
  thinkingFeed.hidden = false;
  const agentLabel = AGENT_LABELS[event.agent] || event.agent || "Agente";
  const slideLabel = event.slide_number ? `Slide ${String(event.slide_number).padStart(2, "0")}` : "Deck";
  const item = document.createElement("li");
  item.className = "thinking-item";
  item.innerHTML = `
    <div class="thinking-item-head">
      <span class="thinking-agent body-small-strong">${escapeHtml(agentLabel)}</span>
      <span class="thinking-slide body-small">${escapeHtml(slideLabel)}</span>
      <span class="thinking-cost body-small">${formatCost(event.cost_usd)}</span>
    </div>
    <p class="thinking-model body-small">
      ${escapeHtml(event.model || "")} · ${event.input_tokens || 0} in / ${event.output_tokens || 0} out
    </p>
    ${
      event.thinking
        ? `<p class="thinking-text body-small">${escapeHtml(truncate(event.thinking, 360))}</p>`
        : ""
    }`;
  thinkingList.prepend(item);
  while (thinkingList.children.length > 40) {
    thinkingList.lastChild.remove();
  }
}

function handleEvent(event) {
  if (event.stage === "usage") {
    updateUsage(event);
    return;
  }
  if (event.stage === "extract" && event.total_slides) {
    initSlideRows(event.total_slides);
  }
  if (event.total_slides) totalSlidesSeen = event.total_slides;
  if (event.slide_number) upsertSlideRow(event);

  stageLabel.textContent = event.message;
  let percent;
  if (typeof event.slides_completed === "number" && totalSlidesSeen) {
    percent = Math.round((event.slides_completed / totalSlidesSeen) * 100);
  } else {
    percent = Math.round((event.progress || 0) * 100);
  }
  progressValue.textContent = `${percent}%`;
  progressBar.style.width = `${percent}%`;
}

async function showGallery(deckId) {
  const response = await fetch(`/api/decks/${deckId}`);
  if (!response.ok) return;
  const report = await response.json();
  gallery.replaceChildren();

  for (const slide of report.slides || []) {
    const card = document.createElement("article");
    card.className = "container-outer shadow-100 comparison";
    const number = String(slide.slide_number).padStart(2, "0");
    const isEmpty = slide.content_status === "empty";
    const original = slide.source_preview_path
      ? `<img src="/output/${deckId}/source/slide-${number}.png" alt="Slide ${number} original">`
      : `<span class="source-missing body-small">Preview original indisponível.<br>Instale LibreOffice e pdftoppm.</span>`;
    const edits = slide.edits || [];
    const scoreBadge = isEmpty
      ? `<span class="score score-neutral body-small-strong">Divisor</span>`
      : `<span class="score body-small-strong">${slide.best_score.toFixed(1)} / 10</span>`;
    const editBadge = edits.length
      ? `<span class="score score-neutral body-small-strong">Editado ${edits.length}x</span>`
      : "";
    const attempts = slide.attempts || [];
    const wave3Runs = attempts.filter(attempt => attempt.visual_review).length;
    const metaLine = isEmpty
      ? "Sem conteúdo extraído do PPTX original."
      : `${attempts.length} tentativa(s) · Onda 3 executada ${wave3Runs}x`;
    const historyItems = edits
      .slice()
      .reverse()
      .map(edit => `<li class="body-small text-text-secondary">${escapeHtml(edit.instruction)}</li>`)
      .join("");

    card.innerHTML = `
      <div class="comparison-inner shadow-200">
        <header class="comparison-head">
          <b class="body-medium-strong text-text-default">SLIDE ${number}</b>
          <span class="comparison-badges">${scoreBadge}${editBadge}</span>
        </header>
        <p class="body-small text-text-secondary" style="margin:0.5rem 1.25rem 0;">${metaLine}</p>
        <div class="comparison-grid">
          <figure>${original}<figcaption class="body-small-strong">Antes</figcaption></figure>
          <figure>
            <img src="/output/${deckId}/slides/${number}/final.png" alt="Slide ${number} redesenhado">
            <figcaption class="body-small-strong">Depois</figcaption>
          </figure>
        </div>
        <div class="edit-panel">
          <form class="edit-form" data-deck="${deckId}" data-slide="${slide.slide_number}">
            <input
              type="text"
              class="edit-input body-medium"
              placeholder="Ex.: aumente o contraste do título, mova a métrica para a direita…"
              maxlength="500"
            >
            <button type="submit" class="btn btn-secondary btn-sm body-small-strong">
              <i data-lucide="wand-2" aria-hidden="true"></i>
              <span>Ajustar com IA</span>
            </button>
            <a class="btn btn-secondary btn-sm body-small-strong" href="/editor/${deckId}/${slide.slide_number}">
              <i data-lucide="pencil-ruler" aria-hidden="true"></i>
              <span>Editar manualmente</span>
            </a>
          </form>
          <p class="edit-status body-small text-text-secondary"></p>
          <ol class="edit-history">${historyItems}</ol>
        </div>
      </div>`;
    gallery.append(card);
  }

  refreshIcons(gallery);
  gallerySection.classList.add("visible");
}

gallery.addEventListener("submit", async event => {
  const form = event.target.closest(".edit-form");
  if (!form) return;
  event.preventDefault();

  const deckId = form.dataset.deck;
  const slideNumber = Number(form.dataset.slide);
  const input = form.querySelector(".edit-input");
  const instruction = input.value.trim();
  if (!instruction) return;

  const panel = form.closest(".edit-panel");
  const status = panel.querySelector(".edit-status");
  const history = panel.querySelector(".edit-history");
  const submitBtn = form.querySelector("button");
  submitBtn.disabled = true;
  input.disabled = true;
  status.textContent = "Aplicando ajuste com IA…";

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

    const card = form.closest(".comparison");
    const afterImg = card.querySelector(".comparison-grid figure:last-child img");
    afterImg.src = `${body.screenshot_url}?t=${Date.now()}`;

    const badges = card.querySelector(".comparison-badges");
    let editBadge = badges.querySelector(".edit-count-badge");
    const historyCount = history.children.length + 1;
    if (!editBadge) {
      editBadge = document.createElement("span");
      editBadge.className = "score score-neutral body-small-strong edit-count-badge";
      badges.append(editBadge);
    }
    editBadge.textContent = `Editado ${historyCount}x`;

    const item = document.createElement("li");
    item.className = "body-small text-text-secondary";
    item.textContent = instruction;
    history.prepend(item);

    status.textContent = body.warnings?.length
      ? `Ajuste aplicado. Alertas: ${body.warnings.slice(0, 2).join(" ")}`
      : "Ajuste aplicado com sucesso.";
    input.value = "";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    submitBtn.disabled = false;
    input.disabled = false;
  }
});

function resetHarnessPanel() {
  totalSlidesSeen = 0;
  selectedSlide = null;
  liveSlide = null;
  slideState.clear();
  slideList.replaceChildren();
  slideActivity.hidden = true;
  previewHint.hidden = true;
  thinkingList.replaceChildren();
  thinkingFeed.hidden = true;
  usageTokens.textContent = "0";
  usageCost.textContent = formatCost(0);
  progressValue.textContent = "0%";
  progressBar.style.width = "0%";
  preview.classList.remove("has-image", "has-selection");
  previewLabel.textContent = "";
  updatePreviewControls();
}

function finishProcessing(finalLabel) {
  stopTimer();
  cancelButton.hidden = true;
  button.disabled = false;
  buttonLabel.textContent = finalLabel;
}

function offerResume(message) {
  errorBox.textContent = message;
  resumeButton.hidden = false;
  resumeButton.disabled = false;
  refreshIcons();
}

function followEvents(deckId, eventsUrl) {
  currentDeckId = deckId;
  localStorage.setItem("activeDeck", deckId);
  resetHarnessPanel();
  resumeButton.hidden = true;
  cancelButton.hidden = false;
  cancelButton.disabled = false;
  cancelButton.querySelector("span").textContent = "Cancelar";
  startTimer();

  const source = new EventSource(eventsUrl);
  source.onmessage = message => {
    const event = JSON.parse(message.data);
    handleEvent(event);

    if (event.stage === "complete" || event.stage === "cancelled") {
      source.close();
      localStorage.removeItem("activeDeck");
      finishProcessing(event.stage === "cancelled" ? "Processamento cancelado" : "Transformação concluída");
      if (event.stage === "complete") {
        resultLink.href = `/output/${deckId}/index.html`;
        resultLink.classList.add("visible");
      }
      showGallery(deckId).catch(() => {});
    }
    if (event.stage === "error") {
      source.close();
      finishProcessing("Iniciar transformação");
      offerResume(event.message);
    }
  };
  source.onerror = () => {
    if (source.readyState === EventSource.CLOSED) return;
    errorBox.textContent =
      "Conexão de progresso interrompida. O processamento pode continuar em segundo plano.";
  };
}

resumeButton.addEventListener("click", async () => {
  if (!currentDeckId) return;
  resumeButton.disabled = true;
  errorBox.textContent = "";
  try {
    const response = await fetch(`/api/decks/${currentDeckId}/resume`, { method: "POST" });
    const body = await response.json();
    if (!response.ok) {
      throw new Error(body.detail || "Não foi possível retomar o processamento.");
    }
    button.disabled = true;
    buttonLabel.textContent = "Retomando processamento…";
    resultLink.classList.remove("visible");
    gallerySection.classList.remove("visible");
    gallery.replaceChildren();
    followEvents(body.deck_id, body.events_url);
  } catch (error) {
    resumeButton.disabled = false;
    errorBox.textContent = error.message;
  }
});

cancelButton.addEventListener("click", async () => {
  if (!currentDeckId) return;
  if (!window.confirm("Cancelar o processamento em andamento? O que já foi gerado permanece salvo.")) {
    return;
  }
  cancelButton.disabled = true;
  cancelButton.querySelector("span").textContent = "Cancelando…";
  try {
    await fetch(`/api/decks/${currentDeckId}/cancel`, { method: "POST" });
  } catch (error) {
    cancelButton.disabled = false;
    cancelButton.querySelector("span").textContent = "Cancelar";
  }
});

form.addEventListener("submit", async event => {
  event.preventDefault();
  errorBox.textContent = "";
  resumeButton.hidden = true;
  resultLink.classList.remove("visible");
  gallerySection.classList.remove("visible");
  gallery.replaceChildren();

  if (!pptx.files.length) {
    errorBox.textContent = "Selecione uma apresentação .pptx.";
    return;
  }

  button.disabled = true;
  buttonLabel.textContent = "Preparando apresentação…";

  try {
    const response = await fetch("/api/decks", {
      method: "POST",
      body: new FormData(form),
    });
    const body = await response.json();
    if (!response.ok) {
      throw new Error(body.detail || "Não foi possível iniciar o processamento.");
    }
    followEvents(body.deck_id, body.events_url);
  } catch (error) {
    button.disabled = false;
    buttonLabel.textContent = "Iniciar transformação";
    errorBox.textContent = error.message;
  }
});

async function restoreSession() {
  const deckId = localStorage.getItem("activeDeck");
  if (!deckId) return;
  let body;
  try {
    const response = await fetch(`/api/decks/${deckId}`);
    if (!response.ok) {
      localStorage.removeItem("activeDeck");
      return;
    }
    body = await response.json();
  } catch {
    return;
  }

  if (body.done === false) {
    // Ainda em processamento: o SSE reenvia todos os eventos e o painel se reconstrói.
    button.disabled = true;
    buttonLabel.textContent = "Processando…";
    followEvents(deckId, `/api/decks/${deckId}/events`);
    return;
  }

  if (body.status === "error" && Array.isArray(body.events)) {
    // Falhou antes de gerar o report: reconstrói o painel com os eventos salvos.
    currentDeckId = deckId;
    for (const event of body.events) handleEvent(event);
    const lastMessage = body.events.at(-1)?.message;
    offerResume(lastMessage || "O processamento anterior falhou. Você pode retomar de onde parou.");
    return;
  }

  if (Array.isArray(body.slides)) {
    if (body.failed_slides?.length) {
      currentDeckId = deckId;
      const count = body.failed_slides.length;
      const verb = count > 1 ? "slides falharam" : "slide falhou";
      offerResume(`${count} ${verb} na execução anterior. Você pode retomar de onde parou.`);
      showGallery(deckId).catch(() => {});
      return;
    }
    localStorage.removeItem("activeDeck");
    if (!body.cancelled) {
      resultLink.href = `/output/${deckId}/index.html`;
      resultLink.classList.add("visible");
    }
    showGallery(deckId).catch(() => {});
    return;
  }

  localStorage.removeItem("activeDeck");
}

// Ao voltar do editor manual (/?deck=<id>), restaura a galeria diretamente.
const initialDeck = new URLSearchParams(location.search).get("deck");
if (initialDeck) {
  showGallery(initialDeck).catch(() => {});
} else {
  restoreSession();
}

refreshIcons();
