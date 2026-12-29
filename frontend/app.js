const API = "";
let currentWorkId = null;
let currentScenario = null;
let currentPanelImages = [];
let currentPageNo = 1;
let currentSettings = null;

const form = document.querySelector("#create-form");
const characterApproval = document.querySelector("#character-approval");
const characterCards = document.querySelector("#character-cards");
const regenerateCharactersButton = document.querySelector("#regenerate-characters");
const autoApproveCharactersButton = document.querySelector("#auto-approve-characters");
const approveCharactersButton = document.querySelector("#approve-characters");
const status = document.querySelector("#status");
const scenario = document.querySelector("#scenario");
const layoutButton = document.querySelector("#layout-button");
const downloadButton = document.querySelector("#download-button");
const imageButton = document.querySelector("#image-button");
const rewriteDialogueButton = document.querySelector("#rewrite-dialogue-button");
const evaluateButton = document.querySelector("#evaluate-button");
const datasetButton = document.querySelector("#dataset-button");
const templateSelect = document.querySelector("#template");
const pageImage = document.querySelector("#page-image");
const panelsContainer = document.querySelector("#panels");
const scenarioEditor = document.querySelector("#scenario-editor");
const saveScenarioButton = document.querySelector("#save-scenario-button");
const progressBar = document.querySelector("#job-progress");
const progressLabel = document.querySelector("#progress-label");
const progressEta = document.querySelector("#progress-eta");
const progressPercent = document.querySelector("#progress-percent");
const emptyCanvas = document.querySelector("#empty-canvas");
const scenarioPreview = document.querySelector("#scenario-preview");
const scenarioTitle = document.querySelector("#scenario-title");
const scenarioStoryText = document.querySelector("#scenario-story-text");
const scenarioOutline = document.querySelector("#scenario-outline");
const qualityPanel = document.querySelector("#quality-panel");
const qualityScore = document.querySelector("#quality-score");
const qualityWarnings = document.querySelector("#quality-warnings");
const historyList = document.querySelector("#history-list");
const historySearch = document.querySelector("#history-search");
const historyGenre = document.querySelector("#history-genre");
const historyDate = document.querySelector("#history-date");
const pageSelect = document.querySelector("#page-select");
const pageControl = document.querySelector("#page-control");
const settingsButton = document.querySelector("#settings-button");
const settingsDialog = document.querySelector("#settings-dialog");
const settingsForm = document.querySelector("#settings-form");
const settingsCloseButton = document.querySelector("#settings-close-button");
const settingsResetButton = document.querySelector("#settings-reset-button");
let historyWorks = [];
let characterDrafts = [];
let scenarioRequestBase = null;


const STEP_ORDER = ["scenario", "characters", "generate", "accuracy", "confirm", "edit"];
let currentStep = "scenario";
let currentTemplateId = "";
let templateFrames = {};

function setStep(step) {
  // 旧工程名からの呼び出しをウィザードのステップへ読み替える。
  const aliases = {input: "scenario", images: "generate", evaluate: "accuracy"};
  step = aliases[step] || step;
  if (!STEP_ORDER.includes(step)) return;
  currentStep = step;
  const index = STEP_ORDER.indexOf(step);
  document.querySelectorAll("#stepper li").forEach((item) => {
    const itemIndex = STEP_ORDER.indexOf(item.dataset.step);
    item.classList.toggle("current", itemIndex === index);
    item.classList.toggle("done", itemIndex < index);
  });
  STEP_ORDER.forEach(name => {
    const section = document.querySelector(`#step-${name}`);
    if (section) section.hidden = name !== step;
  });
  document.querySelector("#aux-panel").hidden = true;
  if (step === "accuracy") { refreshQuality(); refreshEvaluations(); }
  if (step === "edit") renderLetteringEditor();
  window.scrollTo({top: 0});
}

function setNextEnabled(id, enabled) {
  const button = document.querySelector(id);
  if (button) button.disabled = !enabled;
}

document.querySelectorAll("[data-goto]").forEach(button => {
  button.addEventListener("click", () => setStep(button.dataset.goto));
});
document.querySelector("#history-button").addEventListener("click", () => {
  const aux = document.querySelector("#aux-panel");
  const opening = aux.hidden;
  STEP_ORDER.forEach(name => {
    const section = document.querySelector(`#step-${name}`);
    if (section) section.hidden = opening ? true : name !== currentStep;
  });
  aux.hidden = !opening;
  if (opening) refreshHistory();
});

pageSelect.addEventListener("change", () => {
  currentPageNo = Number(pageSelect.value) || 1;
  if (!currentScenario) return;
  renderScenarioEditor(currentScenario);
  showPanels(currentScenario.pages[currentPageNo - 1].panels, currentPanelImages);
  pageImage.src = `${API}/api/works/${currentWorkId}/pages/${currentPageNo}/image?t=${Date.now()}`;
  pageImage.onerror = () => setCanvasVisible(false);
  if (currentStep === "edit") renderLetteringEditor();
});

async function refreshQuality() {
  if (!currentWorkId || !qualityPanel) return;
  try {
    const response = await fetch(`${API}/api/works/${currentWorkId}/quality`);
    if (!response.ok) { qualityPanel.hidden = true; return; }
    const data = await response.json();
    qualityPanel.hidden = false;
    qualityScore.textContent = `${data.score}点`;
    qualityWarnings.replaceChildren();
    if (!data.warnings.length) {
      const item = document.createElement("li");
      item.textContent = "警告はありません。";
      qualityWarnings.append(item);
    }
    data.warnings.forEach(warning => {
      const item = document.createElement("li");
      item.textContent = warning.message;
      qualityWarnings.append(item);
    });
  } catch {
    qualityPanel.hidden = true;
  }
}

function updateScenarioJson() {
  scenario.textContent = currentScenario
    ? JSON.stringify(currentScenario, null, 2)
    : "";
  renderScenarioPreview(currentScenario);
  refreshQuality();
}

function setCanvasVisible(visible) {
  pageImage.style.display = visible ? "block" : "none";
  if (emptyCanvas) emptyCanvas.hidden = visible;
}

function renderScenarioPreview(scenarioData) {
  scenarioOutline.replaceChildren();
  if (!scenarioData?.pages?.length) {
    scenarioPreview.hidden = true;
    scenarioTitle.textContent = "";
    scenarioStoryText.textContent = "";
    return;
  }

  scenarioPreview.hidden = false;
  scenarioTitle.textContent = scenarioData.title || "タイトル未設定";
  scenarioStoryText.textContent =
    scenarioData.story_text || "この作品には、物語文が保存されていません。";
  const page = scenarioData.pages[Math.max(0, currentPageNo - 1)] || scenarioData.pages[0];
  const panels = page.panels || [];
  panels.forEach((panel, index) => {
    const item = document.createElement("li");
    const draft = panel.draft_dialogue || panel.dialogue || [];
    const finalDialogue = panel.dialogue || [];
    const lines = [
      `場面: ${panel.scene || "未設定"}`,
      `動作: ${panel.action || "未設定"}`,
      `表情: ${panel.expression || "未設定"}`,
      `登場人物: ${(panel.characters || []).join("、") || "なし"}`,
      `仮セリフ: ${draft.map(line => `${line.speaker || ""}「${line.text || ""}」`).join(" / ") || "なし"}`,
      `確定セリフ: ${finalDialogue.map(line => `${line.speaker || ""}「${line.text || ""}」`).join(" / ") || "画像生成後に清書"}`,
    ];
    item.textContent = `コマ ${index + 1}\n${lines.join("\n")}`;
    scenarioOutline.append(item);
  });
}

function appendTextField(parent, name, value, onInput, multiline = false) {
  const label = document.createElement("label");
  label.append(document.createTextNode(name));
  const input = document.createElement(multiline ? "textarea" : "input");
  input.value = value || "";
  if (multiline) input.rows = 2;
  input.addEventListener("input", () => {
    onInput(input.value);
    updateScenarioJson();
  });
  label.append(input);
  parent.append(label);
}

function appendSelectField(parent, name, value, options, onChange) {
  const label = document.createElement("label");
  label.append(document.createTextNode(name));
  const select = document.createElement("select");
  options.forEach(optionValue => {
    const option = document.createElement("option");
    option.value = optionValue;
    option.textContent = optionValue;
    select.append(option);
  });
  select.value = options.includes(value) ? value : options[0];
  select.addEventListener("change", () => {
    onChange(select.value);
    updateScenarioJson();
  });
  label.append(select);
  parent.append(label);
}

function renderScenarioEditor(scenarioData) {
  currentScenario = scenarioData;
  scenarioEditor.replaceChildren();
  const pageCount = currentScenario.pages?.length || 1;
  currentPageNo = Math.min(Math.max(1, currentPageNo), pageCount);
  pageSelect.replaceChildren();
  for (let pageNo = 1; pageNo <= pageCount; pageNo++) {
    const option = document.createElement("option");
    option.value = String(pageNo);
    option.textContent = `${pageNo} / ${pageCount}`;
    pageSelect.append(option);
  }
  pageSelect.value = String(currentPageNo);
  pageControl.hidden = pageCount < 2;
  const page = currentScenario.pages[currentPageNo - 1];
  page.panels.forEach((panel, panelIndex) => {
    const card = document.createElement("article");
    card.className = "scenario-card";
    const title = document.createElement("h3");
    title.textContent = `コマ ${panelIndex + 1}`;
    card.append(title);

    const draftHeading = document.createElement("h4");
    draftHeading.textContent = "仮セリフ（画像生成用の意図）";
    const draftText = document.createElement("p");
    const draftDialogue = panel.draft_dialogue || panel.dialogue || [];
    draftText.textContent = draftDialogue.length
      ? draftDialogue.map(item => `${item.speaker || ""}: ${item.text || ""}`).join(" / ")
      : "なし";
    card.append(draftHeading, draftText);

    if (!["normal", "large"].includes(panel.size)) panel.size = "normal";
    appendSelectField(card, "コマの大きさ", panel.size || "normal", ["normal", "large"], value => {
      panel.size = value;
    });

    appendTextField(card, "場面", panel.scene, value => { panel.scene = value; }, true);
    appendTextField(card, "登場人物（カンマ区切り）", (panel.characters || []).join(", "), value => {
      panel.characters = value.split(",").map(name => name.trim()).filter(Boolean);
    });
    appendTextField(card, "動作", panel.action, value => { panel.action = value; }, true);
    appendTextField(card, "表情", panel.expression, value => { panel.expression = value; });
    const compositions = [
      "wide_shot",
      "medium_shot",
      "close_up_eyes",
      "low_angle",
      "high_angle",
      "action_blur",
      "over_shoulder",
      "dutch_angle",
      "detail",
    ];
    if (!compositions.includes(panel.composition)) panel.composition = "medium_shot";
    appendSelectField(card, "カメラ構図", panel.composition, compositions, value => {
      panel.composition = value;
    });
    if (!["none", "breakout", "bleed"].includes(panel.effect)) panel.effect = "none";
    appendSelectField(card, "ページ演出", panel.effect || "none", ["none", "breakout", "bleed"], value => {
      panel.effect = value;
    });

    const dialogueHeading = document.createElement("h4");
    dialogueHeading.textContent = "確定セリフ";
    card.append(dialogueHeading);
    panel.dialogue_manual = Boolean(panel.dialogue_manual);
    const manualStatus = document.createElement("p");
    manualStatus.textContent = panel.dialogue_manual
      ? "手動編集で保護中（AI清書では変更されません）"
      : "AI清書の対象";
    const manualButton = document.createElement("button");
    manualButton.type = "button";
    manualButton.className = "secondary-button";
    manualButton.textContent = panel.dialogue_manual
      ? "AI清書を再び許可"
      : "手動編集として保護";
    manualButton.addEventListener("click", () => {
      panel.dialogue_manual = !panel.dialogue_manual;
      renderScenarioEditor(currentScenario);
    });
    card.append(manualStatus, manualButton);
    panel.dialogue = panel.dialogue || [];
    const dialogueList = document.createElement("div");
    dialogueList.className = "dialogue-list";
    panel.dialogue.forEach((dialogue, dialogueIndex) => {
      const dialogueCard = document.createElement("div");
      dialogueCard.className = "dialogue-card";
      appendTextField(dialogueCard, "話者", dialogue.speaker, value => {
        dialogue.speaker = value;
        panel.dialogue_manual = true;
        manualStatus.textContent = "手動編集で保護中（AI清書では変更されません）";
        manualButton.textContent = "AI清書を再び許可";
      });
      appendTextField(dialogueCard, "セリフ", dialogue.text, value => {
        dialogue.text = value;
        panel.dialogue_manual = true;
        manualStatus.textContent = "手動編集で保護中（AI清書では変更されません）";
        manualButton.textContent = "AI清書を再び許可";
      }, true);
      const bubbleLabel = document.createElement("label");
      bubbleLabel.append(document.createTextNode("吹き出し"));
      const bubbleSelect = document.createElement("select");
      ["normal", "shout", "thought", "whisper", "monologue"].forEach(bubble => {
        const option = document.createElement("option");
        option.value = bubble;
        option.textContent = bubble;
        bubbleSelect.append(option);
      });
      bubbleSelect.value = dialogue.bubble || "normal";
      bubbleSelect.addEventListener("change", () => {
        dialogue.bubble = bubbleSelect.value;
        panel.dialogue_manual = true;
        manualStatus.textContent = "手動編集で保護中（AI清書では変更されません）";
        manualButton.textContent = "AI清書を再び許可";
        updateScenarioJson();
      });
      bubbleLabel.append(bubbleSelect);
      dialogueCard.append(bubbleLabel);
      const removeButton = document.createElement("button");
      removeButton.type = "button";
      removeButton.className = "secondary-button";
      removeButton.textContent = "このセリフを削除";
      removeButton.addEventListener("click", () => {
        panel.dialogue.splice(dialogueIndex, 1);
        panel.dialogue_manual = true;
        renderScenarioEditor(currentScenario);
      });
      dialogueCard.append(removeButton);
      dialogueList.append(dialogueCard);
    });
    card.append(dialogueList);

    const addDialogueButton = document.createElement("button");
    addDialogueButton.type = "button";
    addDialogueButton.className = "secondary-button";
    addDialogueButton.textContent = "セリフを追加";
    addDialogueButton.addEventListener("click", () => {
      panel.dialogue.push({speaker: "", text: "", bubble: "normal"});
      panel.dialogue_manual = true;
      renderScenarioEditor(currentScenario);
    });
    card.append(addDialogueButton);
    appendTextField(card, "オノマトペ", panel.sfx, value => { panel.sfx = value; });
    scenarioEditor.append(card);
  });
  saveScenarioButton.disabled = false;
  updateRewriteDialogueButton();
  updateScenarioJson();
}

function updateRewriteDialogueButton() {
  const expectedPanels = currentScenario?.pages?.[0]?.panels?.length || 0;
  const generatedPanelNumbers = new Set(
    currentPanelImages.map(panel => panel.panel_no),
  );
  rewriteDialogueButton.disabled = !currentWorkId
    || expectedPanels === 0
    || generatedPanelNumbers.size < expectedPanels;
}

async function persistCurrentScenario() {
  if (!currentWorkId || !currentScenario) return;
  const response = await fetch(`${API}/api/works/${currentWorkId}/scenario`, {
    method: "PUT",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({scenario: currentScenario}),
  });
  if (!response.ok) throw new Error(await response.text());
  const work = await response.json();
  currentScenario = work.scenario_json;
}

function renderHistory() {
  const query = historySearch.value.trim().toLocaleLowerCase();
  const genre = historyGenre.value;
  const date = historyDate.value;
  const matches = historyWorks.filter(work => {
    const searchable = `${work.title || ""} ${work.synopsis || ""} ${work.genre || ""}`.toLocaleLowerCase();
    return (!query || searchable.includes(query))
      && (!genre || work.genre === genre)
      && (!date || (work.created_at || "").startsWith(date));
  });
  historyList.replaceChildren();
  if (!matches.length) {
    const empty = document.createElement("p");
    empty.textContent = historyWorks.length ? "条件に一致する作品はありません。" : "保存済み作品はありません。";
    historyList.append(empty);
    return;
  }

  matches.forEach(work => {
    const card = document.createElement("article");
    card.className = "history-item";
    const title = document.createElement("h3");
    title.textContent = work.title || "タイトル未設定";
    const metadata = document.createElement("p");
    metadata.textContent = [
      work.genre || "ジャンル未設定",
      work.created_at || "",
      work.status || "",
    ].filter(Boolean).join(" ・ ");
    const openButton = document.createElement("button");
    openButton.type = "button";
    openButton.textContent = "開く・編集";
    openButton.addEventListener("click", () => openHistoryWork(work.id));
    const deleteButton = document.createElement("button");
    deleteButton.type = "button";
    deleteButton.className = "secondary-button";
    deleteButton.textContent = "削除";
    deleteButton.addEventListener("click", () => deleteHistoryWork(work));
    card.append(title, metadata, openButton, deleteButton);
    historyList.append(card);
  });
}

async function refreshHistory() {
  try {
    const response = await fetch(`${API}/api/works`);
    if (!response.ok) throw new Error(await response.text());
    const result = await response.json();
    historyWorks = result.works;
    renderHistory();
  } catch (error) {
    historyList.textContent = `履歴の取得に失敗しました: ${error.message}`;
  }
}

async function openHistoryWork(workId) {
  status.textContent = "作品を読み込んでいます";
  try {
    const response = await fetch(`${API}/api/works/${workId}`);
    if (!response.ok) throw new Error(await response.text());
    const work = await response.json();
    currentWorkId = work.id;
    currentPanelImages = work.panels || [];
    if (!work.scenario_json) {
      currentScenario = null;
      currentPanelImages = [];
      updateRewriteDialogueButton();
      scenarioEditor.textContent = "この作品にはシナリオがありません。";
      updateScenarioJson();
      panelsContainer.replaceChildren();
      saveScenarioButton.disabled = true;
      layoutButton.disabled = true;
      downloadButton.disabled = true;
      imageButton.disabled = true;
      evaluateButton.disabled = true;
      setCanvasVisible(false);
      status.textContent = "シナリオ未作成の作品です";
      return;
    }

    renderScenarioEditor(work.scenario_json);
    showPanels(work.scenario_json.pages[currentPageNo - 1].panels, currentPanelImages);
    layoutButton.disabled = false;
    imageButton.disabled = false;
    evaluateButton.disabled = false;
    const page = work.pages.find(item => item.page_no === 1);
    if (page) {
      templateSelect.value = page.template_id;
      currentTemplateId = page.template_id;
      pageImage.src = `${API}/api/works/${work.id}/pages/${currentPageNo}/image?t=${Date.now()}`;
      setCanvasVisible(true);
      downloadButton.disabled = false;
      pageImage.onerror = () => {
        setCanvasVisible(false);
        downloadButton.disabled = true;
      };
    } else {
      setCanvasVisible(false);
      downloadButton.disabled = true;
    }
    const evaluationCount = work.evaluations ? work.evaluations.length : 0;
    renderEvaluations(work.evaluations || []);
    setNextEnabled("#generate-next", true);
    setNextEnabled("#accuracy-next", true);
    setNextEnabled("#confirm-next", Boolean(page));
    setStep(page ? "confirm" : "generate");
    status.textContent = `作品を開きました（採点 ${evaluationCount} 回）`;
  } catch (error) {
    status.textContent = `作品を開けませんでした: ${error.message}`;
  }
}

async function deleteHistoryWork(work) {
  if (!window.confirm(`「${work.title || "タイトル未設定"}」を削除しますか？`)) return;
  try {
    const response = await fetch(`${API}/api/works/${work.id}`, {method: "DELETE"});
    if (!response.ok) throw new Error(await response.text());
    const result = await response.json();
    if (currentWorkId === work.id) {
      currentWorkId = null;
      currentScenario = null;
      currentPanelImages = [];
      updateRewriteDialogueButton();
      scenarioEditor.replaceChildren();
      panelsContainer.replaceChildren();
      updateScenarioJson();
      saveScenarioButton.disabled = true;
      layoutButton.disabled = true;
      downloadButton.disabled = true;
      imageButton.disabled = true;
      evaluateButton.disabled = true;
      setCanvasVisible(false);
    }
    status.textContent = result.cleanup_errors.length
      ? `作品を削除しました。画像ファイルの整理に注意してください: ${result.cleanup_errors.join(" / ")}`
      : "作品と関連画像を削除しました";
    await refreshHistory();
  } catch (error) {
    status.textContent = `作品を削除できませんでした: ${error.message}`;
  }
}

function formatDuration(seconds) {
  if (seconds < 60) return `約${Math.max(1, seconds)}秒`;
  return `約${Math.ceil(seconds / 60)}分`;
}

function showPanels(panels, generatedPanels = []) {
  panelsContainer.replaceChildren();
  const generatedPanelNumbers = new Set(
    generatedPanels.map(panel => panel.panel_no),
  );
  panels.forEach((panel, index) => {
    const offset = currentScenario?.pages
      ?.slice(0, currentPageNo - 1)
      .reduce((sum, page) => sum + (page.panels?.length || 0), 0) || 0;
    const panelNo = offset + index + 1;
    const card = document.createElement("article");
    card.className = "panel-card";
    const title = document.createElement("h3");
    title.textContent = `コマ ${panelNo}: ${panel.scene || "場面未設定"}`;
    const image = document.createElement("img");
    image.alt = `コマ ${panelNo} の画像`;
    image.className = "panel-thumbnail";
    if (generatedPanelNumbers.has(panelNo)) {
      image.src = `${API}/api/works/${currentWorkId}/panels/${panelNo}/image?t=${Date.now()}`;
      image.addEventListener("error", () => { image.hidden = true; }, {once: true});
    } else {
      image.hidden = true;
    }
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = `コマ ${panelNo} を再生成`;
    button.addEventListener("click", async () => {
      button.disabled = true;
      status.textContent = `コマ ${panelNo} を再生成しています`;
      try {
        await persistCurrentScenario();
        const response = await fetch(
          `${API}/api/works/${currentWorkId}/panels/${panelNo}/generate?seed=2026`,
          {method: "POST"},
        );
        if (!response.ok) throw new Error(await response.text());
        const result = await response.json();
        const job = await pollJob(result.job.id, `コマ ${panelNo} の画像生成`, 60);
        if (job.status === "failed") throw new Error(job.error || "コマ画像の再生成に失敗しました");
        const workResponse = await fetch(`${API}/api/works/${currentWorkId}`);
        if (!workResponse.ok) throw new Error(await workResponse.text());
        const work = await workResponse.json();
        currentPanelImages = work.panels || [];
        renderScenarioEditor(work.scenario_json);
        showPanels(work.scenario_json.pages[currentPageNo - 1].panels, currentPanelImages);
        pageImage.src = `${API}/api/works/${currentWorkId}/pages/${currentPageNo}/image?t=${Date.now()}`;
        setCanvasVisible(true);
        downloadButton.disabled = false;
        status.textContent = `コマ ${panelNo} の再生成が完了しました`;
      } catch (error) {
        status.textContent = error.message;
      } finally {
        button.disabled = false;
      }
    });
    card.append(title, image, button);
    panelsContainer.append(card);
  });
}

async function pollJob(jobId, label, estimateSeconds) {
  const startedAt = Date.now();
  const deadline = startedAt + Math.max(120000, estimateSeconds * 1500 + 120000);
  while (Date.now() < deadline) {
    const response = await fetch(`${API}/api/jobs/${jobId}`);
    if (!response.ok) throw new Error(await response.text());
    const job = await response.json();
    const progress = Math.max(0, Math.min(100, Number(job.progress) || 0));
    progressBar.value = progress;
    progressPercent.textContent = `${progress}%`;
    progressLabel.textContent = `${label}: ${progress}%`;
    if (job.status === "done") {
      progressBar.value = 100;
      progressPercent.textContent = "100%";
      progressLabel.textContent = `${label}: 完了`;
      progressEta.textContent = "完了しました。";
    } else if (job.status === "failed") {
      progressLabel.textContent = `${label}: 失敗`;
      progressEta.textContent = "エラーを確認してください。";
    } else {
      const remaining = Math.ceil(estimateSeconds * (1 - progress / 100));
      progressEta.textContent = remaining > 0
        ? `完了までの目安: ${formatDuration(remaining)}`
        : "目安時間を過ぎています。処理は続行中です。";
      status.textContent = `${label}を処理しています`;
    }
    if (job.status === "done" || job.status === "failed") {
      return job;
    }
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  throw new Error("生成がタイムアウトしました");
}

function readScenarioRequest() {
  const data = new FormData(form);
  const pageCount = Math.max(1, Math.min(24, Number(data.get("page_count")) || 1));
  return {
    genre: data.get("genre"),
    mood: data.get("mood"),
    format: `${pageCount}-page`,
    page_count: pageCount,
    ending: data.get("ending"),
    characters: [],
    synopsis: data.get("synopsis"),
  };
}

function renderCharacterCards() {
  characterCards.replaceChildren();
  characterDrafts.forEach((character, index) => {
    const card = document.createElement("article");
    card.className = "character-card";
    const heading = document.createElement("h3");
    heading.textContent = `${index === 0 ? "主人公" : "相手役"}の案`;
    card.append(heading);
    for (const [field, label, multiline] of [
      ["name", "名前", false],
      ["role_label", "役割（ヒロイン／相棒など）", false],
      ["age_group", "年齢層", false],
      ["hairstyle", "髪型・髪色", false],
      ["clothing", "服装", false],
      ["personality", "性格", false],
      ["visual_design", "画像生成用の固定外見", true],
    ]) {
      const fieldLabel = document.createElement("label");
      fieldLabel.append(document.createTextNode(label));
      const input = document.createElement(multiline ? "textarea" : "input");
      input.value = character[field] || "";
      if (multiline) input.rows = 3;
      input.addEventListener("input", () => {
        character[field] = input.value;
      });
      fieldLabel.append(input);
      card.append(fieldLabel);
    }
    characterCards.append(card);
  });
  characterApproval.hidden = false;
  document.querySelector("#characters-empty").hidden = true;
  approveCharactersButton.disabled = false;
}

async function requestCharacterDrafts(previousCharacters = []) {
  if (!scenarioRequestBase) return;
  const request = {
    genre: scenarioRequestBase.genre,
    mood: scenarioRequestBase.mood,
    ending: scenarioRequestBase.ending,
    page_count: scenarioRequestBase.page_count,
    synopsis: scenarioRequestBase.synopsis,
    previous_characters: previousCharacters,
  };
  const response = await fetch(`${API}/api/characters/generate`, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(request),
  });
  if (!response.ok) throw new Error(await response.text());
  const result = await response.json();
  if (!Array.isArray(result.characters) || result.characters.length !== 2) {
    throw new Error("キャラクター案の応答形式が正しくありません");
  }
  characterDrafts = result.characters;
  renderCharacterCards();
}

async function submitScenarioWithCharacters() {
  if (!scenarioRequestBase) return;
  if (characterDrafts.some(character =>
    !character.name?.trim() || !character.role_label?.trim() || !character.visual_design?.trim()
  )) {
    status.textContent = "名前・役割・画像生成用の固定外見を入力してください";
    return;
  }
  const body = {
    ...scenarioRequestBase,
    characters: characterDrafts.map(character => ({...character})),
  };
  setStep("generate");
  setNextEnabled("#generate-next", false);
  currentPageNo = 1;
  layoutButton.disabled = true;
  downloadButton.disabled = true;
  imageButton.disabled = true;
  evaluateButton.disabled = true;
  rewriteDialogueButton.disabled = true;
  saveScenarioButton.disabled = true;
  currentWorkId = null;
  currentScenario = null;
  currentPanelImages = [];
  updateRewriteDialogueButton();
  scenarioEditor.replaceChildren();
  updateScenarioJson();
  setCanvasVisible(false);
  status.textContent = "ジョブを開始しています";
  try {
    const response = await fetch(`${API}/api/scenario/generate`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body),
    });
    if (!response.ok) throw new Error(await response.text());
    const result = await response.json();
    currentWorkId = result.work.id;
    const job = await pollJob(
      result.job.id,
      "シナリオ生成",
      60 + scenarioRequestBase.page_count * 20,
    );
    if (job.status === "failed") throw new Error(job.error || "シナリオ生成に失敗しました");
    const workResponse = await fetch(`${API}/api/works/${currentWorkId}`);
    const work = await workResponse.json();
    currentPanelImages = work.panels || [];
    renderScenarioEditor(work.scenario_json);
    showPanels(work.scenario_json.pages[currentPageNo - 1].panels, currentPanelImages);
    setStep("scenario");
    status.textContent = "シナリオ生成完了";
    layoutButton.disabled = false;
    imageButton.disabled = false;
    evaluateButton.disabled = false;
    await refreshHistory();
  } catch (error) {
    status.textContent = error.message;
  }
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  scenarioRequestBase = readScenarioRequest();
  characterApproval.hidden = true;
  characterCards.replaceChildren();
  characterDrafts = [];
  const submitButton = form.querySelector('button[type="submit"]');
  submitButton.disabled = true;
  status.textContent = "主人公と相手役のキャラクター案を作っています";
  try {
    await requestCharacterDrafts();
    setStep("characters");
    status.textContent = "キャラクター案を確認・編集してください";
  } catch (error) {
    status.textContent = `キャラクター案を作成できませんでした: ${error.message}`;
  } finally {
    submitButton.disabled = false;
  }
});

regenerateCharactersButton.addEventListener("click", async () => {
  regenerateCharactersButton.disabled = true;
  approveCharactersButton.disabled = true;
  autoApproveCharactersButton.disabled = true;
  status.textContent = "別のキャラクター案を作っています";
  try {
    await requestCharacterDrafts(characterDrafts);
    status.textContent = "新しいキャラクター案を確認してください";
  } catch (error) {
    status.textContent = `キャラクター案を作成できませんでした: ${error.message}`;
  } finally {
    regenerateCharactersButton.disabled = false;
    approveCharactersButton.disabled = false;
    autoApproveCharactersButton.disabled = false;
  }
});

approveCharactersButton.addEventListener("click", submitScenarioWithCharacters);
autoApproveCharactersButton.addEventListener("click", submitScenarioWithCharacters);

saveScenarioButton.addEventListener("click", async () => {
  if (!currentWorkId || !currentScenario) return;
  saveScenarioButton.disabled = true;
  status.textContent = "シナリオを保存しています";
  try {
    await persistCurrentScenario();
    renderScenarioEditor(currentScenario);
    showPanels(currentScenario.pages[currentPageNo - 1].panels, currentPanelImages);
    status.textContent = "シナリオを保存しました";
    await refreshHistory();

    if (pageImage.style.display !== "none") {
      const layoutResponse = await fetch(`${API}/api/works/${currentWorkId}/layout`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({template_id: templateSelect.value, page_no: currentPageNo}),
      });
      if (!layoutResponse.ok) {
        throw new Error(`シナリオは保存済みですが、ページ再合成に失敗しました: ${await layoutResponse.text()}`);
      }
      pageImage.src = `${API}/api/works/${currentWorkId}/pages/${currentPageNo}/image?t=${Date.now()}`;
    }
  } catch (error) {
    status.textContent = error.message;
  } finally {
    saveScenarioButton.disabled = false;
  }
});

layoutButton.addEventListener("click", async () => {
  if (!currentWorkId) return;
  layoutButton.disabled = true;
  const layoutStartedAt = Date.now();
  status.textContent = "ページを合成しています";
  progressBar.value = 10;
  progressPercent.textContent = "10%";
  progressLabel.textContent = "ページ合成: 進行中";
  progressEta.textContent = `完了までの目安: ${formatDuration(5)}`;
  try {
    const response = await fetch(`${API}/api/works/${currentWorkId}/layout`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({template_id: templateSelect.value, page_no: currentPageNo}),
    });
    if (!response.ok) throw new Error(await response.text());
    const result = await response.json();
    pageImage.src = `${API}/api/works/${currentWorkId}/pages/${currentPageNo}/image?t=${Date.now()}`;
    setCanvasVisible(true);
    downloadButton.disabled = false;
    progressBar.value = 100;
    progressPercent.textContent = "100%";
    progressLabel.textContent = "ページ合成: 完了";
    progressEta.textContent = `完了しました（${formatDuration(Math.ceil((Date.now() - layoutStartedAt) / 1000))}）`;
    currentTemplateId = result.template_id;
    setNextEnabled("#confirm-next", true);
    status.textContent = `ページ合成完了: ${result.template_id}`;
  } catch (error) {
    status.textContent = error.message;
  } finally {
    layoutButton.disabled = false;
  }
});

downloadButton.addEventListener("click", () => {
  if (!currentWorkId || downloadButton.disabled) return;
  window.location.href = `${API}/api/works/${currentWorkId}/pages/${currentPageNo}/download`;
});

imageButton.addEventListener("click", async () => {
  if (!currentWorkId) return;
  imageButton.disabled = true;
  layoutButton.disabled = true;
  status.textContent = "コマ画像を生成しています";
  try {
    await persistCurrentScenario();
    const response = await fetch(`${API}/api/works/${currentWorkId}/images/generate?seed=2026`, {
      method: "POST",
    });
    if (!response.ok) throw new Error(await response.text());
    const result = await response.json();
    const panelCount = currentScenario.pages.reduce((sum, page) => sum + page.panels.length, 0);
    const job = await pollJob(result.job.id, "コマ画像生成・セリフ清書", 30 + panelCount * 80);
    if (job.status === "failed") throw new Error(job.error || "コマ画像生成に失敗しました");
    const workResponse = await fetch(`${API}/api/works/${currentWorkId}`);
    if (!workResponse.ok) throw new Error(await workResponse.text());
    const work = await workResponse.json();
    currentPanelImages = work.panels || [];
    renderScenarioEditor(work.scenario_json);
    showPanels(work.scenario_json.pages[currentPageNo - 1].panels, currentPanelImages);
    pageImage.src = `${API}/api/works/${currentWorkId}/pages/${currentPageNo}/image?t=${Date.now()}`;
    setCanvasVisible(true);
    downloadButton.disabled = false;
    setStep("generate");
    setNextEnabled("#generate-next", true);
    setNextEnabled("#accuracy-next", true);
    setNextEnabled("#confirm-next", true);
    status.textContent = "コマ画像生成完了。「精度を確認する」へ進んでください";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    imageButton.disabled = false;
    layoutButton.disabled = false;
  }
});

rewriteDialogueButton.addEventListener("click", async () => {
  if (!currentWorkId || rewriteDialogueButton.disabled) return;
  rewriteDialogueButton.disabled = true;
  status.textContent = "画像に合わせてセリフを清書しています";
  try {
    await persistCurrentScenario();
    const response = await fetch(
      `${API}/api/works/${currentWorkId}/dialogue/rewrite`,
      {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({page_no: currentPageNo}),
      },
    );
    if (!response.ok) throw new Error(await response.text());
    const result = await response.json();
    const panelCount = currentScenario.pages.reduce((sum, page) => sum + page.panels.length, 0);
    const job = await pollJob(result.job.id, "セリフ清書", 30 + panelCount * 20);
    if (job.status === "failed") throw new Error(job.error || "セリフ清書に失敗しました");
    const workResponse = await fetch(`${API}/api/works/${currentWorkId}`);
    if (!workResponse.ok) throw new Error(await workResponse.text());
    const work = await workResponse.json();
    currentPanelImages = work.panels || [];
    renderScenarioEditor(work.scenario_json);
    showPanels(work.scenario_json.pages[currentPageNo - 1].panels, currentPanelImages);
    pageImage.src = `${API}/api/works/${currentWorkId}/pages/${currentPageNo}/image?t=${Date.now()}`;
    setCanvasVisible(true);
    downloadButton.disabled = false;
    status.textContent = "セリフ清書が完了しました";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    updateRewriteDialogueButton();
  }
});

evaluateButton.addEventListener("click", async () => {
  if (!currentWorkId) return;
  evaluateButton.disabled = true;
  status.textContent = "再構成を採点しています";
  try {
    await persistCurrentScenario();
    if (!currentSettings) await loadSettings();
    const response = await fetch(`${API}/api/works/${currentWorkId}/evaluate`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        thresholds: currentSettings.thresholds,
        max_attempts: currentSettings.max_attempts,
        page_no: currentPageNo,
      }),
    });
    if (!response.ok) throw new Error(await response.text());
    const result = await response.json();
    const job = await pollJob(result.job.id, "採点・再構成", 180);
    if (job.status === "failed") throw new Error(job.error || "再構成ループに失敗しました");
    const workResponse = await fetch(`${API}/api/works/${currentWorkId}`);
    if (!workResponse.ok) throw new Error(await workResponse.text());
    const work = await workResponse.json();
    currentPanelImages = work.panels || [];
    renderScenarioEditor(work.scenario_json);
    showPanels(work.scenario_json.pages[currentPageNo - 1].panels, currentPanelImages);
    setStep("accuracy");
    renderEvaluations(work.evaluations || []);
    setNextEnabled("#accuracy-next", true);
    setNextEnabled("#confirm-next", true);
    pageImage.src = `${API}/api/works/${currentWorkId}/pages/${currentPageNo}/image?t=${Date.now()}`;
    setCanvasVisible(true);
    downloadButton.disabled = false;
    status.textContent = `再構成完了: ${work.evaluations.length}回`;
  } catch (error) {
    status.textContent = error.message;
  } finally {
    evaluateButton.disabled = false;
  }
});

datasetButton.addEventListener("click", async () => {
  datasetButton.disabled = true;
  status.textContent = "学習データを出力しています";
  try {
    const response = await fetch(`${API}/api/dataset/export`, {method: "POST"});
    if (!response.ok) throw new Error(await response.text());
    const result = await response.json();
    status.textContent = `学習データ出力完了: ${result.row_count}件`;
    window.open(`${API}/api/dataset/download`, "_blank");
  } catch (error) {
    status.textContent = error.message;
  } finally {
    datasetButton.disabled = false;
  }
});

historySearch.addEventListener("input", renderHistory);
historyGenre.addEventListener("change", renderHistory);
historyDate.addEventListener("change", renderHistory);
document.querySelector("#refresh-history").addEventListener("click", refreshHistory);

function fillSettingsForm(settings) {
  settingsForm.elements.ollama_url.value = settings.ollama_url;
  settingsForm.elements.llm_model.value = settings.llm_model;
  settingsForm.elements.vlm_model.value = settings.vlm_model;
  settingsForm.elements.image_model.value = settings.image_model;
  settingsForm.elements.face_model.value = settings.face_model;
  settingsForm.elements.face_confidence.value = settings.face_confidence;
  settingsForm.elements.max_attempts.value = settings.max_attempts;
  settingsForm.elements.threshold_face.value = settings.thresholds["顔の一貫性"];
  settingsForm.elements.threshold_body.value = settings.thresholds["手・体の崩れ"];
  settingsForm.elements.threshold_bubble.value = settings.thresholds["吹き出しの被り"];
  settingsForm.elements.threshold_reading.value = settings.thresholds["読み順"];
  settingsForm.elements.threshold_story.value = settings.thresholds["話のつながり"];
}

async function loadSettings() {
  const response = await fetch(`${API}/api/settings`);
  if (!response.ok) throw new Error(await response.text());
  currentSettings = await response.json();
  fillSettingsForm(currentSettings);
  return currentSettings;
}

settingsButton.addEventListener("click", async () => {
  try {
    await loadSettings();
    settingsDialog.showModal();
  } catch (error) {
    status.textContent = `設定を読み込めませんでした: ${error.message}`;
  }
});

settingsCloseButton.addEventListener("click", () => settingsDialog.close());

settingsResetButton.addEventListener("click", () => {
  fillSettingsForm({
    ollama_url: "http://127.0.0.1:11434",
    llm_model: "qwen3:14b",
    vlm_model: "qwen2.5vl:7b",
    image_model: "/Users/an/workspace/ComfyUI/models/checkpoints/illustriousXL_v01.safetensors",
    face_model: "/Users/an/workspace/models/yolov8x6_animeface.pt",
    face_confidence: 0.5,
    max_attempts: 3,
    thresholds: {
      "顔の一貫性": 70,
      "手・体の崩れ": 70,
      "吹き出しの被り": 80,
      "読み順": 90,
      "話のつながり": 60,
    },
  });
});

settingsForm.addEventListener("submit", async event => {
  event.preventDefault();
  const data = new FormData(settingsForm);
  const thresholds = {
    "顔の一貫性": Number(data.get("threshold_face")),
    "手・体の崩れ": Number(data.get("threshold_body")),
    "吹き出しの被り": Number(data.get("threshold_bubble")),
    "読み順": Number(data.get("threshold_reading")),
    "話のつながり": Number(data.get("threshold_story")),
  };
  const nextSettings = {
    ollama_url: data.get("ollama_url").trim(),
    llm_model: data.get("llm_model").trim(),
    vlm_model: data.get("vlm_model").trim(),
    image_model: data.get("image_model").trim(),
    face_model: data.get("face_model").trim(),
    face_confidence: Number(data.get("face_confidence")),
    max_attempts: Number(data.get("max_attempts")),
    thresholds,
  };
  try {
    const response = await fetch(`${API}/api/settings`, {
      method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(nextSettings),
    });
    if (!response.ok) throw new Error(await response.text());
    currentSettings = await response.json();
    fillSettingsForm(currentSettings);
    settingsDialog.close();
    status.textContent = "設定を保存しました";
  } catch (error) {
    status.textContent = `設定を保存できませんでした: ${error.message}`;
  }
});

// ---- 精度確認: 採点結果の表示 ----
function renderEvaluations(evaluations) {
  const list = document.querySelector("#evaluation-list");
  if (!list) return;
  list.replaceChildren();
  if (!evaluations.length) {
    const note = document.createElement("p");
    note.className = "step-note";
    note.textContent = "まだ採点していません。";
    list.append(note);
    return;
  }
  evaluations.forEach(evaluation => {
    const card = document.createElement("article");
    card.className = "evaluation-card";
    const heading = document.createElement("h3");
    heading.textContent = `${evaluation.attempt}回目: 合計${evaluation.total}点 ${evaluation.passed ? "（合格）" : "（未合格）"}`;
    card.append(heading);
    const scores = evaluation.scores_json || {};
    Object.entries(scores).forEach(([key, value]) => {
      const row = document.createElement("div");
      row.className = "score-row";
      const label = document.createElement("span");
      label.textContent = key;
      const bar = document.createElement("progress");
      bar.max = 100;
      bar.value = Number(value) || 0;
      const number = document.createElement("span");
      number.textContent = `${value}点`;
      row.append(label, bar, number);
      card.append(row);
    });
    if (evaluation.detail) {
      const detail = document.createElement("p");
      detail.className = "step-note";
      detail.textContent = evaluation.detail;
      card.append(detail);
    }
    list.append(card);
  });
}

async function refreshEvaluations() {
  if (!currentWorkId) return;
  try {
    const response = await fetch(`${API}/api/works/${currentWorkId}/evaluations`);
    if (!response.ok) return;
    const data = await response.json();
    renderEvaluations(data.evaluations || []);
  } catch { /* 表示だけなので失敗しても進める */ }
}

// ---- 漫画編集: 吹き出し・オノマトペ ----
async function loadTemplateFrames() {
  if (Object.keys(templateFrames).length) return;
  try {
    const response = await fetch(`${API}/api/layout/templates`);
    if (!response.ok) return;
    const data = await response.json();
    data.templates.forEach(template => {
      templateFrames[template.id] = template.frames || [];
    });
  } catch { /* 座標が取れなければマーカーなしで編集する */ }
}

function currentFrames(panelCount) {
  const preferred = currentTemplateId || templateSelect.value;
  if (preferred && templateFrames[preferred]?.length >= panelCount) {
    return templateFrames[preferred];
  }
  const match = Object.values(templateFrames).find(frames => frames.length === panelCount);
  return match || [];
}

function defaultBubbleRatio(index) {
  // 自動配置の目安（右上から）。ドラッグすると x/y が確定する。
  return [{x: 0.78, y: 0.2}, {x: 0.22, y: 0.2}, {x: 0.78, y: 0.8}, {x: 0.22, y: 0.8}][index % 4];
}

async function renderLetteringEditor() {
  const editor = document.querySelector("#lettering-editor");
  const overlay = document.querySelector("#edit-overlay");
  const editImage = document.querySelector("#edit-page-image");
  editor.replaceChildren();
  overlay.replaceChildren();
  if (!currentWorkId || !currentScenario) {
    editor.textContent = "先に漫画を生成してください。";
    return;
  }
  await loadTemplateFrames();
  const page = currentScenario.pages[currentPageNo - 1];
  const panels = page.panels || [];
  const frames = currentFrames(panels.length);
  editImage.src = `${API}/api/works/${currentWorkId}/pages/${currentPageNo}/image?t=${Date.now()}`;

  const addMarker = (frame, ratio, className, label, onMove) => {
    if (!frame) return;
    const marker = document.createElement("button");
    marker.type = "button";
    marker.className = `edit-marker ${className}`;
    marker.textContent = label;
    const place = () => {
      marker.style.left = `${((frame.x + ratio.x * frame.width) / 1200) * 100}%`;
      marker.style.top = `${((frame.y + ratio.y * frame.height) / 1600) * 100}%`;
    };
    place();
    marker.addEventListener("pointerdown", event => {
      event.preventDefault();
      marker.setPointerCapture(event.pointerId);
      const stage = document.querySelector("#edit-stage").getBoundingClientRect();
      const move = moveEvent => {
        const pageX = ((moveEvent.clientX - stage.left) / stage.width) * 1200;
        const pageY = ((moveEvent.clientY - stage.top) / stage.height) * 1600;
        ratio.x = Math.max(0, Math.min(1, (pageX - frame.x) / frame.width));
        ratio.y = Math.max(0, Math.min(1, (pageY - frame.y) / frame.height));
        place();
        onMove();
      };
      const up = () => {
        marker.removeEventListener("pointermove", move);
        marker.removeEventListener("pointerup", up);
      };
      marker.addEventListener("pointermove", move);
      marker.addEventListener("pointerup", up);
    });
    overlay.append(marker);
  };

  panels.forEach((panel, panelIndex) => {
    panel.dialogue = panel.dialogue || [];
    const card = document.createElement("article");
    card.className = "scenario-card";
    const title = document.createElement("h3");
    title.textContent = `コマ ${panelIndex + 1}`;
    card.append(title);
    const frame = frames[panelIndex];

    panel.dialogue.forEach((dialogue, dialogueIndex) => {
      const ratio = {
        x: dialogue.x ?? defaultBubbleRatio(dialogueIndex).x,
        y: dialogue.y ?? defaultBubbleRatio(dialogueIndex).y,
      };
      const sync = () => { dialogue.x = ratio.x; dialogue.y = ratio.y; };
      addMarker(frame, ratio, "bubble-marker", String(dialogueIndex + 1), sync);

      const row = document.createElement("div");
      row.className = "dialogue-card";
      appendTextField(row, "話者", dialogue.speaker, value => { dialogue.speaker = value; });
      appendTextField(row, "セリフ", dialogue.text, value => { dialogue.text = value; }, true);
      const bubbleLabel = document.createElement("label");
      bubbleLabel.append(document.createTextNode("吹き出しの種類"));
      const bubbleSelect = document.createElement("select");
      [["normal", "通常"], ["shout", "叫び"], ["thought", "心の声"], ["whisper", "小声"], ["monologue", "モノローグ"]]
        .forEach(([value, text]) => {
          const option = document.createElement("option");
          option.value = value;
          option.textContent = text;
          bubbleSelect.append(option);
        });
      bubbleSelect.value = dialogue.bubble || "normal";
      bubbleSelect.addEventListener("change", () => { dialogue.bubble = bubbleSelect.value; });
      bubbleLabel.append(bubbleSelect);
      row.append(bubbleLabel);
      const resetButton = document.createElement("button");
      resetButton.type = "button";
      resetButton.className = "secondary-button";
      resetButton.textContent = "位置を自動に戻す";
      resetButton.addEventListener("click", () => {
        dialogue.x = null;
        dialogue.y = null;
        renderLetteringEditor();
      });
      const removeButton = document.createElement("button");
      removeButton.type = "button";
      removeButton.className = "secondary-button";
      removeButton.textContent = "この吹き出しを削除";
      removeButton.addEventListener("click", () => {
        panel.dialogue.splice(dialogueIndex, 1);
        renderLetteringEditor();
      });
      row.append(resetButton, removeButton);
      card.append(row);
    });

    const addButton = document.createElement("button");
    addButton.type = "button";
    addButton.className = "secondary-button";
    addButton.textContent = "吹き出しを追加";
    addButton.addEventListener("click", () => {
      panel.dialogue.push({speaker: "", text: "", bubble: "normal", x: 0.5, y: 0.3});
      renderLetteringEditor();
    });
    card.append(addButton);

    const sfxRatio = {x: panel.sfx_x ?? 0.8, y: panel.sfx_y ?? 0.85};
    if (panel.sfx) {
      addMarker(frame, sfxRatio, "sfx-marker", "音", () => {
        panel.sfx_x = sfxRatio.x;
        panel.sfx_y = sfxRatio.y;
      });
    }
    appendTextField(card, "オノマトペ", panel.sfx, value => { panel.sfx = value; });
    const sfxNote = document.createElement("p");
    sfxNote.className = "step-note";
    sfxNote.textContent = panel.sfx
      ? "赤い丸をドラッグで位置変更。空にすると消えます。"
      : "入力して保存すると、次回から赤い丸で位置を動かせます。";
    card.append(sfxNote);
    editor.append(card);
  });
}

document.querySelector("#lettering-save").addEventListener("click", async () => {
  if (!currentWorkId || !currentScenario) return;
  const saveButton = document.querySelector("#lettering-save");
  saveButton.disabled = true;
  status.textContent = "吹き出しを保存して再レタリングしています";
  try {
    const page = currentScenario.pages[currentPageNo - 1];
    const response = await fetch(`${API}/api/works/${currentWorkId}/lettering`, {
      method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        page_no: currentPageNo,
        template_id: currentTemplateId || templateSelect.value,
        panels: page.panels.map((panel, panelIndex) => ({
          panel_index: panelIndex,
          dialogue: panel.dialogue || [],
          sfx: panel.sfx || "",
          sfx_x: panel.sfx_x ?? null,
          sfx_y: panel.sfx_y ?? null,
        })),
      }),
    });
    if (!response.ok) throw new Error(await response.text());
    const result = await response.json();
    currentScenario = result.work.scenario_json;
    if (result.page?.template_id) currentTemplateId = result.page.template_id;
    pageImage.src = `${API}/api/works/${currentWorkId}/pages/${currentPageNo}/image?t=${Date.now()}`;
    setCanvasVisible(true);
    downloadButton.disabled = false;
    await renderLetteringEditor();
    status.textContent = "保存しました。漫画確認で見てください";
  } catch (error) {
    status.textContent = `保存できませんでした: ${error.message}`;
  } finally {
    saveButton.disabled = false;
  }
});


refreshHistory();
setStep("scenario");
