// Thin client of the backend API (OpenAPI: /api/docs when the backend runs; see backend/app.py).
// The API answers in English (machine-readable codes); the interface shows Ukrainian texts for the known codes.
export const ISSUE_UK = {
  too_short: "Текст закороткий: модель навчена на повних статтях, потрібно щонайменше 200 символів.",
  too_few_words: "У тексті замало слів: потрібно щонайменше 40.",
  not_english: "Модель підтримує лише англомовні тексти: більшість літер не латиниця.",
  no_letters: "У тексті немає літер.",
  too_long: "Текст задовгий: максимум 200 000 символів.",
};
const STATUS_UK = { 413: "Текст завеликий для завантаження.", 404: "Не знайдено.", 409: "Файл у сховищі не відповідає запису в ланцюгу: його змінено." };

export class ApiError extends Error {
  constructor(status, detail) {
    const issues = detail?.issues || [];
    super(issues.length ? "Текст не підходить для моделі, транзакцію не надіслано:" : STATUS_UK[status] && typeof detail === "string" && status !== 0 ? `${STATUS_UK[status]} (${detail})` : typeof detail === "string" ? detail : detail?.message || `HTTP ${status}`);
    this.status = status;
    this.issues = issues.map((i) => ({ code: i.code, message: ISSUE_UK[i.code] || i.message }));
  }
}

async function request(path, options) {
  let res;
  try {
    res = await fetch(`/api${path}`, options);
  } catch {
    throw new ApiError(0, "Сервер API недоступний. Запустіть backend (uvicorn backend.app:app).");
  }
  if (!res.ok) {
    let detail;
    try { detail = (await res.json()).detail; } catch { detail = res.statusText; }
    throw new ApiError(res.status, detail);
  }
  return res.json();
}

const post = (path, body) => request(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const api = {
  config: () => request("/config"),
  health: () => request("/health"),
  analyze: (text) => post("/analyze", { text }),
  upload: (text) => post("/articles/upload", { text }),
  articles: (limit = 50) => request(`/articles?limit=${limit}`),
  article: (id) => request(`/articles/${id}`),
  content: (id) => request(`/articles/${id}/content`),
  explanation: (id) => request(`/articles/${id}/explanation`),
  integrity: (id) => request(`/articles/${id}/integrity`),
  modelMetrics: () => request("/model/metrics"),
  drift: () => request("/model/drift"),
  modelVersions: () => request("/model/versions"),
  summary: () => request("/analytics/summary"),
};
