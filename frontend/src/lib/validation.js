export const MAX_FILE_SIZE_BYTES = 1_048_576; // 1 MB
export const MAX_LINES = 300;

/**
 * Mirrors backend upload guardrails:
 * - Non-empty single file
 * - <= 1 MB
 * - No binary null bytes
 * - Strict UTF-8 text
 * - <= 300 lines
 *
 * @param {File} file
 * @returns {Promise<{ ok: true, sizeBytes: number, lineCount: number } | { ok: false, error: string }>}
 */
export async function validateUploadFile(file) {
  if (!file) {
    return { ok: false, error: "Please select a single source code file." };
  }

  if (file.size === 0) {
    return { ok: false, error: "Uploaded file is empty." };
  }

  if (file.size > MAX_FILE_SIZE_BYTES) {
    const mb = (file.size / (1024 * 1024)).toFixed(2);
    return {
      ok: false,
      error: `File exceeds the 1 MB limit (${mb} MB). Upload a smaller UTF-8 file.`,
    };
  }

  const buffer = await file.arrayBuffer();
  const bytes = new Uint8Array(buffer);

  if (bytes.includes(0)) {
    return {
      ok: false,
      error: "Binary files are not supported. Upload a single UTF-8 text file.",
    };
  }

  let text;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return {
      ok: false,
      error: "File must be valid UTF-8 text.",
    };
  }

  const normalized = text.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  const lines = normalized.endsWith("\n")
    ? normalized.slice(0, -1).split("\n")
    : normalized.split("\n");
  const lineCount = normalized.length === 0 ? 0 : lines.length;

  if (lineCount > MAX_LINES) {
    return {
      ok: false,
      error: `File exceeds the ${MAX_LINES}-line limit (${lineCount} lines).`,
    };
  }

  return { ok: true, sizeBytes: file.size, lineCount };
}
