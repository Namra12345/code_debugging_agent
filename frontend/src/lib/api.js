const API_BASE_URL = (
  import.meta.env.VITE_API_URL || "http://127.0.0.1:8000"
).replace(/\/+$/, "");

export class ApiError extends Error {
  /**
   * @param {string} message
   * @param {number} status
   * @param {string} code
   */
  constructor(message, status = 0, code = "network_error") {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

/**
 * Send a single validated file to the synchronous POST /debug endpoint.
 *
 * @param {File} file
 * @param {string} [language]
 * @returns {Promise<object>}
 */
export async function analyzeFile(file, language = "") {
  const formData = new FormData();
  formData.append("file", file);
  if (language.trim()) {
    formData.append("language", language.trim());
  }

  let response;
  try {
    response = await fetch(`${API_BASE_URL}/debug`, {
      method: "POST",
      body: formData,
    });
  } catch {
    throw new ApiError(
      `Could not reach the backend at ${API_BASE_URL}. Confirm the FastAPI server is running.`,
      0,
      "network_error"
    );
  }

  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }

  if (!response.ok) {
    const detail = payload?.detail;
    const message =
      (typeof detail === "object" && detail?.message) ||
      (typeof detail === "string" && detail) ||
      `Request failed with status ${response.status}.`;
    const code = (typeof detail === "object" && detail?.code) || "http_error";

    if (response.status === 429) {
      throw new ApiError(
        message || "Daily upload quota reached. Please try again tomorrow.",
        429,
        "quota_exceeded"
      );
    }

    throw new ApiError(message, response.status, code);
  }

  return payload;
}
