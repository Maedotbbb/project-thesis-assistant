(() => {
  "use strict";

  const viewUpload = document.getElementById("view-upload");
  const viewProgress = document.getElementById("view-progress");
  const viewReport = document.getElementById("view-report");

  const stepUpload = document.getElementById("step-upload");
  const stepCheck = document.getElementById("step-check");
  const stepReview = document.getElementById("step-review");

  const dropzone = document.getElementById("dropzone");
  const fileInput = document.getElementById("file-input");
  const selectedFileEl = document.getElementById("selected-file");
  const levelSelect = document.getElementById("context-level");
  const typeSelect = document.getElementById("context-type");
  const uploadForm = document.getElementById("upload-form");
  const uploadError = document.getElementById("upload-error");

  const progressStatus = document.getElementById("progress-status");
  const progressFill = document.getElementById("progress-fill");
  const progressError = document.getElementById("progress-error");
  const btnCancel = document.getElementById("btn-cancel");

  const navUpload = document.getElementById("nav-upload");
  const btnNewCheck = document.getElementById("btn-new-check");

  const reportAdvisoryNotice = document.getElementById("report-advisory-notice");
  const reportMeta = document.getElementById("report-meta");
  const reportDocInfo = document.getElementById("report-doc-info");
  const summaryCards = document.getElementById("summary-cards");
  const findingsList = document.getElementById("findings-list");
  const uncheckedSection = document.getElementById("unchecked-section");
  const uncheckedList = document.getElementById("unchecked-list");

  let activeJobId = null;
  let pollTimer = null;
  let currentReport = null;
  let activeFilter = "all";

  function showView(name) {
    viewUpload.classList.toggle("hidden", name !== "upload");
    viewProgress.classList.toggle("hidden", name !== "progress");
    viewReport.classList.toggle("hidden", name !== "report");

    stepUpload.classList.toggle("active", name === "upload");
    stepCheck.classList.toggle("active", name === "progress");
    stepReview.classList.toggle("active", name === "report");
  }

  function showError(el, msg) {
    el.textContent = msg;
    el.classList.toggle("hidden", !msg);
  }

  function syncDocTypesForLevel() {
    const level = levelSelect.value;
    if (level === "postgraduate") {
      typeSelect.innerHTML = `<option value="thesis" selected>Postgraduate thesis (demo)</option>`;
    } else {
      typeSelect.innerHTML = `
        <option value="proposal">Project proposal</option>
        <option value="fyp1_document" selected>Final Year Project I document</option>
        <option value="final_report">Final project report</option>
      `;
    }
  }

  levelSelect.addEventListener("change", syncDocTypesForLevel);

  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      fileInput.files = e.dataTransfer.files;
      updateSelectedFile();
    }
  });
  fileInput.addEventListener("change", updateSelectedFile);

  function updateSelectedFile() {
    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      selectedFileEl.textContent = "";
      return;
    }
    if (!file.name.toLowerCase().endsWith(".docx")) {
      selectedFileEl.textContent = "";
      showError(uploadError, "Only .docx files are accepted. Please select a Word (.docx) document.");
      fileInput.value = "";
      return;
    }
    showError(uploadError, "");
    selectedFileEl.textContent = `Selected: ${file.name} (${Math.round(file.size / 1024)} KB)`;
  }

  function resetToUpload() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    activeJobId = null;
    showError(uploadError, "");
    showError(progressError, "");
    showView("upload");
  }

  navUpload.addEventListener("click", resetToUpload);
  btnNewCheck.addEventListener("click", resetToUpload);

  uploadForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      showError(uploadError, "Please choose a .docx file before starting the check.");
      return;
    }
    showError(uploadError, "");
    const formData = new FormData();
    formData.append("file", file);
    formData.append("context_level", levelSelect.value);
    formData.append("context_type", typeSelect.value);

    try {
      const resp = await fetch("/api/v1/documents/check", {
        method: "POST",
        body: formData,
      });
      const data = await resp.json();
      if (!resp.ok) {
        showError(uploadError, data.detail || "Upload failed.");
        return;
      }
      activeJobId = data.job_id;
      progressStatus.textContent = `Status: ${data.status}`;
      progressFill.style.width = "20%";
      showError(progressError, "");
      showView("progress");
      startPolling(activeJobId);
    } catch (_err) {
      showError(uploadError, "Could not reach the local server at 127.0.0.1.");
    }
  });

  function startPolling(jobId) {
    if (pollTimer) clearInterval(pollTimer);
    const pollOnce = async () => {
      try {
        const resp = await fetch(`/api/v1/jobs/${jobId}`);
        if (!resp.ok) {
          clearInterval(pollTimer);
          showError(progressError, "Job not found or session expired (HTTP 404).");
          return;
        }
        const job = await resp.json();
        progressStatus.textContent = `Status: ${job.status}`;
        if (job.status === "Parsing") progressFill.style.width = "45%";
        if (job.status === "Deterministic checking") progressFill.style.width = "75%";
        if (job.status === "Completed") {
          clearInterval(pollTimer);
          progressFill.style.width = "100%";
          await loadReport(job.report_id);
        } else if (job.status === "Rejected" || job.status === "Failed" || job.status === "Cancelled") {
          clearInterval(pollTimer);
          showError(
            progressError,
            `Job ended with status "${job.status}".${job.error_ref ? ` Reference: ${job.error_ref}` : ""}`
          );
        }
      } catch (_err) {
        clearInterval(pollTimer);
        showError(progressError, "Lost connection while polling job status.");
      }
    };
    pollOnce();
    pollTimer = setInterval(pollOnce, 600);
  }

  btnCancel.addEventListener("click", async () => {
    if (!activeJobId) return;
    await fetch(`/api/v1/jobs/${activeJobId}/cancel`, { method: "POST" });
    resetToUpload();
  });

  async function loadReport(reportId) {
    const resp = await fetch(`/api/v1/reports/${reportId}`);
    if (!resp.ok) {
      showError(progressError, "Report could not be retrieved (HTTP 404).");
      return;
    }
    currentReport = await resp.json();
    activeFilter = "all";
    renderReport();
    showView("report");
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = String(text ?? "");
    return div.innerHTML;
  }

  function severityIcon(sev) {
    if (sev === "critical") return "▲";
    if (sev === "major") return "●";
    if (sev === "minor") return "◆";
    return "○";
  }

  function renderReport() {
    if (!currentReport) return;
    const meta = currentReport.header_metadata;
    reportAdvisoryNotice.textContent = meta.advisory_notice;
    reportMeta.textContent =
      `Rule set: ${meta.rule_set_id} v${meta.rule_set_version} | Guideline: ${meta.guideline_version} | ` +
      `Model: ${meta.model_name_version} | ${meta.rules_checked_count} rules checked | ` +
      `${currentReport.unchecked_rules.length} rules not checked`;
    reportDocInfo.textContent = `${currentReport.document_name} (${currentReport.context})`;

    const bySev = (currentReport.summary_counts && currentReport.summary_counts.by_severity) || {
      critical: 0, major: 0, minor: 0, advisory: 0,
    };
    summaryCards.innerHTML = ["critical", "major", "minor", "advisory"]
      .map(
        (sev) => `
        <div class="summary-card">
          <span class="summary-count">${bySev[sev] || 0}</span>
          <span class="summary-label">${severityIcon(sev)} ${sev}</span>
        </div>`
      )
      .join("");

    document.querySelectorAll(".filter-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.filter === activeFilter);
    });

    const showUncheckedOnly = activeFilter === "unchecked";
    findingsList.classList.toggle("hidden", showUncheckedOnly);
    uncheckedSection.classList.toggle("hidden", !(showUncheckedOnly || activeFilter === "all"));

    const findings = currentReport.findings.filter(
      (f) => activeFilter === "all" || f.severity === activeFilter
    );

    if (!showUncheckedOnly) {
      if (findings.length === 0) {
        findingsList.innerHTML = `<p class="subtitle">No findings match this filter.</p>`;
      } else {
        findingsList.innerHTML = findings
          .map(
            (f) => `
            <article class="finding-card">
              <div class="finding-top">
                <span class="badge badge-${escapeHtml(f.severity)}">${severityIcon(f.severity)} ${escapeHtml(f.severity)}</span>
                <span class="finding-rule">${escapeHtml(f.rule_id)}</span>
                <span class="finding-clause">${escapeHtml(f.guideline_clause)}</span>
              </div>
              <p class="finding-meta"><strong>Location:</strong> ${escapeHtml(f.location)}</p>
              <div class="evidence-box">${escapeHtml(f.evidence_quote)}</div>
              <p class="finding-meta"><strong>Suggested fix:</strong> ${escapeHtml(f.suggested_fix)}</p>
            </article>`
          )
          .join("");
      }
    }

    uncheckedList.innerHTML = currentReport.unchecked_rules
      .map(
        (u) => `
        <li>
          <strong>${escapeHtml(u.rule_id)}</strong> (${escapeHtml(u.guideline_clause || "")}):
          ${escapeHtml(u.reason)}
        </li>`
      )
      .join("");
  }

  document.querySelectorAll(".filter-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeFilter = btn.dataset.filter;
      renderReport();
    });
  });
})();
