import { useState } from "react";
import FileUpload from "./components/FileUpload.jsx";
import ResultsView from "./components/ResultsView.jsx";
import { analyzeFile, ApiError } from "./lib/api.js";

export default function App() {
  const [isLoading, setIsLoading] = useState(false);
  const [report, setReport] = useState(null);
  const [error, setError] = useState(null);

  async function handleAnalyze(file, language) {
    setIsLoading(true);
    setError(null);

    try {
      const data = await analyzeFile(file, language);
      setReport(data);
    } catch (err) {
      setReport(null);
      if (err instanceof ApiError) {
        setError({ status: err.status, code: err.code, message: err.message });
      } else {
        setError({
          status: 0,
          code: "unexpected_error",
          message: "An unexpected error occurred while analyzing the file.",
        });
      }
    } finally {
      setIsLoading(false);
    }
  }

  return (
    <main className="container">
      <header className="app-header">
        <h1>Multi-Agent Code Debugger</h1>
        <p className="muted">
          Zero-cost 3-agent review pipeline (Scanner → Fixer → Validator) with mandatory
          secret redaction and bounded retries.
        </p>
      </header>

      <FileUpload onSubmit={handleAnalyze} isLoading={isLoading} />

      {error && (
        <div
          className={`banner ${
            error.status === 429 ? "banner-quota" : "banner-error"
          }`}
          role="alert"
        >
          <strong>
            {error.status === 429
              ? "Daily Quota Reached (HTTP 429): "
              : error.status
              ? `Error (HTTP ${error.status}): `
              : "Network Error: "}
          </strong>
          {error.message}
        </div>
      )}

      <ResultsView report={report} />
    </main>
  );
}
