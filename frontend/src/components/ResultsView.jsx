import { useState } from "react";
import { downloadJsonReport, downloadMarkdownReport } from "../lib/export.js";

function renderDiffLine(line, index) {
  let cls = "diff-line";
  if (line.startsWith("+") && !line.startsWith("+++")) {
    cls += " diff-add";
  } else if (line.startsWith("-") && !line.startsWith("---")) {
    cls += " diff-del";
  } else if (line.startsWith("@@")) {
    cls += " diff-hunk";
  }
  return (
    <div key={index} className={cls}>
      {line || " "}
    </div>
  );
}

export default function ResultsView({ report }) {
  const [activeTab, setActiveTab] = useState("errors");
  const [codeView, setCodeView] = useState("diff");

  if (!report) {
    return null;
  }

  const meta = report.metadata || {};
  const verdict = report.validator_feedback?.verdict || meta.status || "needs_review";
  const isApproved = verdict === "approved";
  const redactionCount = meta.redaction_count ?? 0;
  const logicalErrors = report.logical_errors || [];
  const codingStandards = report.coding_standards || [];
  const retryNotes = report.validator_feedback?.retry_notes || [];
  const caveats = report.validator_feedback?.caveats || [];
  const diffText = report.patch?.unified_diff || "";
  const patchedCode = report.patch?.patched_code || "";
  const modelsUsed = Object.entries(meta.models_used || {});

  return (
    <section className="card results">
      <div className="results-header">
        <div>
          <h2>Analysis Report</h2>
          <p className="muted mono">
            Run {meta.run_id} · {meta.language} · retries: {meta.retries_used ?? 0} ·{" "}
            {meta.latency_ms ?? 0} ms
          </p>
        </div>

        <div className="header-actions">
          <span
            className={`badge ${isApproved ? "badge-approved" : "badge-review"}`}
          >
            {isApproved ? "approved" : "needs_review"}
          </span>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => downloadJsonReport(report)}
          >
            Export JSON
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => downloadMarkdownReport(report)}
          >
            Export Markdown
          </button>
        </div>
      </div>

      {redactionCount > 0 && (
        <div className="banner banner-warning" role="status">
          <strong>Secrets Redacted ({redactionCount}):</strong>{" "}
          {meta.warnings?.[0] ||
            `Masked ${redactionCount} potential secret(s) before outbound LLM analysis.`}
        </div>
      )}

      {modelsUsed.length > 0 && (
        <div className="models-strip">
          {modelsUsed.map(([agent, model]) => (
            <span key={agent} className="model-chip">
              <strong>{agent}:</strong> {model}
            </span>
          ))}
        </div>
      )}

      <div className="tabs" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "errors"}
          className={`tab ${activeTab === "errors" ? "tab-active" : ""}`}
          onClick={() => setActiveTab("errors")}
        >
          Logical Errors ({logicalErrors.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "standards"}
          className={`tab ${activeTab === "standards" ? "tab-active" : ""}`}
          onClick={() => setActiveTab("standards")}
        >
          Coding Standards ({codingStandards.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "validator"}
          className={`tab ${activeTab === "validator" ? "tab-active" : ""}`}
          onClick={() => setActiveTab("validator")}
        >
          Validator Feedback
        </button>
      </div>

      <div className="tab-panel">
        {activeTab === "errors" && (
          logicalErrors.length > 0 ? (
            <ul className="finding-list">
              {logicalErrors.map((err, idx) => (
                <li key={idx} className="finding-item">
                  <div className="finding-meta">
                    <span className={`severity severity-${err.severity}`}>
                      {err.severity}
                    </span>
                    <span className="mono muted">Lines {err.line_range}</span>
                  </div>
                  <p className="finding-desc">{err.description}</p>
                  <p className="muted">{err.reason}</p>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">No logical errors reported.</p>
          )
        )}

        {activeTab === "standards" && (
          codingStandards.length > 0 ? (
            <ul className="finding-list">
              {codingStandards.map((rec, idx) => (
                <li key={idx} className="finding-item">
                  <div className="finding-meta">
                    <span className="category-pill">{rec.category}</span>
                    <span className="mono muted">Lines {rec.line_range}</span>
                  </div>
                  <p className="finding-desc">{rec.recommendation}</p>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">No coding-standard recommendations reported.</p>
          )
        )}

        {activeTab === "validator" && (
          <div className="validator-panel">
            <p>
              <strong>Verdict:</strong>{" "}
              <span
                className={`badge ${isApproved ? "badge-approved" : "badge-review"}`}
              >
                {verdict}
              </span>
            </p>
            {retryNotes.length > 0 && (
              <div>
                <h4>Retry Notes</h4>
                <ul>
                  {retryNotes.map((note, idx) => (
                    <li key={idx}>{note}</li>
                  ))}
                </ul>
              </div>
            )}
            {caveats.length > 0 && (
              <div>
                <h4>Caveats</h4>
                <ul>
                  {caveats.map((caveat, idx) => (
                    <li key={idx}>{caveat}</li>
                  ))}
                </ul>
              </div>
            )}
            {retryNotes.length === 0 && caveats.length === 0 && (
              <p className="muted">No additional validator notes or caveats.</p>
            )}
          </div>
        )}
      </div>

      <div className="code-section">
        <div className="code-header">
          <h3>Suggested Fix</h3>
          <div className="toggle-group">
            <button
              type="button"
              className={`tab ${codeView === "diff" ? "tab-active" : ""}`}
              onClick={() => setCodeView("diff")}
            >
              Unified Diff
            </button>
            <button
              type="button"
              className={`tab ${codeView === "patched" ? "tab-active" : ""}`}
              onClick={() => setCodeView("patched")}
            >
              Patched Code
            </button>
          </div>
        </div>

        {codeView === "diff" ? (
          <pre className="code-block diff-block">
            {diffText
              ? diffText.split("\n").map(renderDiffLine)
              : "No unified diff produced."}
          </pre>
        ) : (
          <pre className="code-block">{patchedCode || "No patched code produced."}</pre>
        )}
      </div>
    </section>
  );
}
