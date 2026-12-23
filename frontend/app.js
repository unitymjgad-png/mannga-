const API = "";
let currentWorkId = null;

const form = document.querySelector("#create-form");
const status = document.querySelector("#status");
const scenario = document.querySelector("#scenario");
const layoutButton = document.querySelector("#layout-button");
const imageButton = document.querySelector("#image-button");
const evaluateButton = document.querySelector("#evaluate-button");
const datasetButton = document.querySelector("#dataset-button");
const templateSelect = document.querySelector("#template");
const pageImage = document.querySelector("#page-image");

async function pollJob(jobId) {
  for (let i = 0; i < 120; i += 1) {
    const response = await fetch(`${API}/api/jobs/${jobId}`);
    const job = await response.json();
    status.textContent = `生成中 ${job.progress}%`;
    if (job.status === "done" || job.status === "failed") {
      return job;
    }
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  throw new Error("生成がタイムアウトしました");
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  const data = new FormData(form);
  const body = {
    genre: data.get("genre"),
    mood: data.get("mood"),
    format: "1-page",
    ending: data.get("ending"),
    characters: [],
    synopsis: data.get("synopsis"),
  };
  layoutButton.disabled = true;
  pageImage.style.display = "none";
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
    const job = await pollJob(result.job.id);
    if (job.status === "failed") throw new Error(job.error || "シナリオ生成に失敗しました");
    const workResponse = await fetch(`${API}/api/works/${currentWorkId}`);
    const work = await workResponse.json();
    scenario.textContent = JSON.stringify(work.scenario_json, null, 2);
    status.textContent = "シナリオ生成完了";
    layoutButton.disabled = false;
    imageButton.disabled = false;
    evaluateButton.disabled = false;
  } catch (error) {
    status.textContent = error.message;
  }
});

layoutButton.addEventListener("click", async () => {
  if (!currentWorkId) return;
  layoutButton.disabled = true;
  status.textContent = "ページを合成しています";
  try {
    const response = await fetch(`${API}/api/works/${currentWorkId}/layout`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({template_id: templateSelect.value, page_no: 1}),
    });
    if (!response.ok) throw new Error(await response.text());
    const result = await response.json();
    pageImage.src = `${API}/api/works/${currentWorkId}/pages/1/image?t=${Date.now()}`;
    pageImage.style.display = "block";
    status.textContent = `ページ合成完了: ${result.template_id}`;
  } catch (error) {
    status.textContent = error.message;
  } finally {
    layoutButton.disabled = false;
  }
});

imageButton.addEventListener("click", async () => {
  if (!currentWorkId) return;
  imageButton.disabled = true;
  layoutButton.disabled = true;
  status.textContent = "コマ画像を生成しています";
  try {
    const response = await fetch(`${API}/api/works/${currentWorkId}/images/generate?seed=2026`, {
      method: "POST",
    });
    if (!response.ok) throw new Error(await response.text());
    const result = await response.json();
    const job = await pollJob(result.job.id);
    if (job.status === "failed") throw new Error(job.error || "コマ画像生成に失敗しました");
    status.textContent = "コマ画像生成完了";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    imageButton.disabled = false;
    layoutButton.disabled = false;
  }
});

evaluateButton.addEventListener("click", async () => {
  if (!currentWorkId) return;
  evaluateButton.disabled = true;
  status.textContent = "再構成を採点しています";
  try {
    const response = await fetch(`${API}/api/works/${currentWorkId}/evaluate`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        thresholds: {
          "顔の一貫性": 70,
          "手・体の崩れ": 70,
          "吹き出しの被り": 80,
          "読み順": 90,
          "話のつながり": 60,
        },
        max_attempts: 3,
      }),
    });
    if (!response.ok) throw new Error(await response.text());
    const result = await response.json();
    const job = await pollJob(result.job.id);
    if (job.status === "failed") throw new Error(job.error || "再構成ループに失敗しました");
    const workResponse = await fetch(`${API}/api/works/${currentWorkId}`);
    const work = await workResponse.json();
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
