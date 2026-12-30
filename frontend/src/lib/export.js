/**
 * Format an AnalysisReport as Markdown matching the backend export format.
 *
 * @param {object} report
 * @returns {string}
 */
export function formatReportMarkdown(report) {
  const meta = report.metadata || {};
  const lines = [
    `# Code Analysis Report (\`${meta.run_id || "unknown"}\`)`,
    "",
    `- **Status:** \`${meta.status || "unknown"}\``,
    `- **Language:** \`${meta.language || "unknown"}\``,
    `- **Retries used:** ${meta.retries_used ?? 0}`,
    `- **Secrets redacted:** ${meta.redaction_count ?? 0}`,
    `- **Latency:** ${meta.latency_ms ?? 0} ms`,
  ];

  const models = Object.entries(meta.models_used || {});
  if (models.length > 0) {
    lines.push(
      `- **Models used:** ${models.map(([agent, model]) => `${agent}=${model}`).join(", ")}`
    );
  }

  if (Array.isArray(meta.warnings) && meta.warnings.length > 0) {
    lines.push("", "## Warnings", "");
    meta.warnings.forEach((warning) => lines.push(`- ${warning}`));
  }

  lines.push("", "## 1. Logical Errors", "");
  if (Array.isArray(report.logical_errors) && report.logical_errors.length > 0) {
    report.logical_errors.forEach((err) => {
      lines.push(
        `- **[${String(err.severity || "unknown").toUpperCase()}]** Lines \`${err.line_range}\`: ${err.description} — ${err.reason}`
      );
    });
  } else {
    lines.push("_No logical errors reported._");
  }

  lines.push("", "## 2. Coding Standards", "");
  if (Array.isArray(report.coding_standards) && report.coding_standards.length > 0) {
    report.coding_standards.forEach((rec) => {
      lines.push(
        `- **${rec.category}** (lines \`${rec.line_range}\`): ${rec.recommendation}`
      );
    });
  } else {
    lines.push("_No coding-standard recommendations reported._");
  }

  lines.push(
    "",
    "## 3. Unified Diff",
    "",
    "```diff",
    report.patch?.unified_diff || "",
    "```",
    "",
    "## 4. Validator Feedback",
    "",
    `- **Verdict:** \`${report.validator_feedback?.verdict || "unknown"}\``
  );

  const retryNotes = report.validator_feedback?.retry_notes || [];
  if (retryNotes.length > 0) {
    lines.push("- **Retry notes:**");
    retryNotes.forEach((note) => lines.push(`  - ${note}`));
  }

  const caveats = report.validator_feedback?.caveats || [];
  if (caveats.length > 0) {
    lines.push("- **Caveats:**");
    caveats.forEach((caveat) => lines.push(`  - ${caveat}`));
  }

  return `${lines.join("\n")}\n`;
}

function triggerDownload(content, filename, mimeType) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(url);
}

export function downloadJsonReport(report) {
  const runId = report?.metadata?.run_id || "report";
  triggerDownload(
    JSON.stringify(report, null, 2),
    `${runId}-report.json`,
    "application/json"
  );
}

export function downloadMarkdownReport(report) {
  const runId = report?.metadata?.run_id || "report";
  triggerDownload(
    formatReportMarkdown(report),
    `${runId}-report.md`,
    "text/markdown;charset=utf-8"
  );
}
