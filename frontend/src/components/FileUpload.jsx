import { useRef, useState } from "react";
import { validateUploadFile } from "../lib/validation.js";

export default function FileUpload({ onSubmit, isLoading }) {
  const inputRef = useRef(null);
  const [selectedFile, setSelectedFile] = useState(null);
  const [fileMeta, setFileMeta] = useState(null);
  const [language, setLanguage] = useState("");
  const [validationError, setValidationError] = useState("");

  async function handleFileChange(event) {
    const file = event.target.files?.[0] || null;
    setValidationError("");
    setFileMeta(null);

    if (!file) {
      setSelectedFile(null);
      return;
    }

    const result = await validateUploadFile(file);
    if (!result.ok) {
      setSelectedFile(null);
      setValidationError(result.error);
      if (inputRef.current) {
        inputRef.current.value = "";
      }
      return;
    }

    setSelectedFile(file);
    setFileMeta({ sizeBytes: result.sizeBytes, lineCount: result.lineCount });
  }

  async function handleSubmit(event) {
    event.preventDefault();
    if (!selectedFile || isLoading) {
      return;
    }
    await onSubmit(selectedFile, language);
  }

  return (
    <section className="card">
      <h2>Upload Source File</h2>
      <p className="muted">
        Single UTF-8 file only · Max 1 MB · Max 300 lines · Code is never executed.
      </p>

      <form onSubmit={handleSubmit} className="upload-form">
        <label className="file-picker">
          <input
            ref={inputRef}
            type="file"
            onChange={handleFileChange}
            disabled={isLoading}
          />
          <span>
            {selectedFile
              ? `${selectedFile.name} (${fileMeta?.lineCount ?? 0} lines, ${(
                  (fileMeta?.sizeBytes ?? 0) / 1024
                ).toFixed(1)} KB)`
              : "Choose a single source file..."}
          </span>
        </label>

        <div className="form-row">
          <label className="language-field">
            <span>Language (optional)</span>
            <input
              type="text"
              placeholder="e.g. python, javascript, go"
              value={language}
              onChange={(event) => setLanguage(event.target.value)}
              disabled={isLoading}
            />
          </label>

          <button
            type="submit"
            className="btn btn-primary"
            disabled={!selectedFile || isLoading}
          >
            {isLoading ? "Analyzing..." : "Analyze Code"}
          </button>
        </div>

        {validationError && (
          <div className="banner banner-error" role="alert">
            {validationError}
          </div>
        )}

        {isLoading && (
          <div className="banner banner-info" role="status">
            <span className="spinner" aria-hidden="true" />
            Running Scanner → Fixer → Validator agents synchronously. Please wait...
          </div>
        )}
      </form>
    </section>
  );
}
