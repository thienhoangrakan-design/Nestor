const state = {
  apiBase: "",
  authToken: "",
  assignments: [],
  currentAssignmentId: null,
  currentSubmissions: [],
  currentSubmissionId: null,
  currentReviewData: null,
  samples: [],
  students: [],
  studentClasses: [],
  classSummary: { total_students: 0, unassigned_count: 0 },
  selectedClassFilter: "__all__",
  selectedStudentMsv: null,
  selectedStudentMsvs: new Set(),
  batchPollTimer: null,
  downloadPollTimer: null,
  brainStatus: null,
  geminiPresets: [],
};

const $ = (id) => document.getElementById(id);

function esc(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function showToast(msg, type = "info") {
  const el = $("toast");
  el.textContent = msg;
  el.className = "fixed bottom-5 right-5 z-50 px-4 py-2.5 rounded-lg shadow-lg text-sm font-medium text-white toast-enter " +
    (type === "error" ? "bg-red-700" : type === "success" ? "bg-emerald-700" : "bg-slate-900");
  el.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), 3400);
}

async function api(url, options = {}) {
  const headers = new Headers(options.headers || {});
  if (state.authToken) {
    headers.set("X-Nestor-Token", state.authToken);
  }
  const fullUrl = state.apiBase ? state.apiBase + url : url;
  const res = await fetch(fullUrl, { ...options, headers });
  if (!res.ok) {
    let errText = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      errText = data.detail || data.message || errText;
    } catch (_) {}
    throw new Error(errText);
  }
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) return res.json();
  return res;
}

// ---------------- Navigation ----------------

function switchTab(tabName) {
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
  document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
  $(`tab-${tabName}`).classList.remove("hidden");
  document.querySelector(`.nav-btn[data-tab="${tabName}"]`).classList.add("active");

  if (tabName === "students") loadStudentTab();
  if (tabName === "samples") loadSamples();
  if (tabName === "memory") loadMemoryRules();
  if (tabName === "settings") {
    loadSettings();
    loadCatalog();
  }
}

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

// ---------------- Brain Status & Picker Modal ----------------

async function refreshBrainStatus() {
  try {
    const st = await api("/api/brain/status");
    state.brainStatus = st;
    const netTag = st.internet_reachable ? "Online" : "Offline";
    $("brain-pill-text").textContent = `${st.active_brain_label} • ${netTag}`;
    const ready =
      (st.active_brain === "gemini" && st.gemini_configured && st.internet_reachable) ||
      (st.active_brain === "openai_compat" && st.openai_configured && st.internet_reachable) ||
      (st.active_brain === "local_gguf" && st.local_llm_online);
    $("brain-dot").className = "w-2.5 h-2.5 rounded-full " + (ready ? "bg-emerald-500" : "bg-amber-500");

    const banner = $("quickstart-banner");
    if (banner && !sessionStorage.getItem("nestor_qs_dismissed")) {
      if (!st.gemini_configured && !st.openai_configured) {
        banner.classList.remove("hidden");
        const localHint = st.active_local_model
          ? `Não Cục bộ (${st.active_local_model}) đã sẵn sàng trên máy này. Hoặc bấm Chọn Não để nhập Gemini API Key (ưu tiên Internet).`
          : `Bấm Chọn Não để nhập Gemini API Key (ưu tiên Internet) hoặc tải Não Cục bộ GGUF.`;
        $("quickstart-text").textContent = localHint;
      } else {
        banner.classList.add("hidden");
      }
    }
  } catch (_) {}
}

function populateGeminiSelect(selectEl, currentValue, presets, extraModels = [], includeCustom = true) {
  if (!selectEl) return;
  const knownIds = new Set();
  const options = [];
  (presets || []).forEach((p) => {
    knownIds.add(p.id);
    options.push(`<option value="${esc(p.id)}">${esc(p.label)}</option>`);
  });
  (extraModels || []).forEach((m) => {
    if (!knownIds.has(m)) {
      knownIds.add(m);
      options.push(`<option value="${esc(m)}">${esc(m)}</option>`);
    }
  });
  if (includeCustom) {
    options.push(`<option value="__custom__">Tự nhập tên model khác...</option>`);
  }
  selectEl.innerHTML = options.join("");
  if (currentValue && knownIds.has(currentValue)) {
    selectEl.value = currentValue;
  } else if (includeCustom) {
    selectEl.value = "__custom__";
  }
}

async function openBrainModal() {
  $("brain-modal").classList.remove("hidden");
  await refreshBrainStatus();
  const [st, cat, setInfo] = await Promise.all([
    Promise.resolve(state.brainStatus || {}),
    api("/api/brain/catalog"),
    api("/api/settings"),
  ]);
  state.geminiPresets = setInfo.gemini_presets || state.geminiPresets;

  $("brain-modal-status").innerHTML = `
    <div><strong>Não đang hoạt động:</strong> ${esc(st.active_brain_label || "-")}</div>
    <div><strong>Internet:</strong> ${st.internet_reachable ? "Đã kết nối (Ưu tiên tra cứu & xác thực)" : "Đang Offline (Dùng chế độ cục bộ)"}</div>
    <div><strong>Não Cục bộ (${esc(st.local_engine || "offline")}):</strong> ${
      st.local_llm_online ? `Đang chạy (${esc(st.active_local_model)})` : "Chưa bật"
    }</div>
  `;

  document.querySelectorAll(".quick-mode-btn").forEach((b) => {
    const active = b.dataset.quickMode === st.brain_mode;
    b.classList.toggle("border-[#1e3a5f]", active);
    b.classList.toggle("bg-blue-50", active);
  });

  populateGeminiSelect($("bm-gemini-default"), setInfo.gemini_default_model, state.geminiPresets, [], false);
  populateGeminiSelect($("bm-gemini-strong"), setInfo.gemini_strong_model, state.geminiPresets, [], false);

  renderCatalogCards($("brain-modal-models"), cat, true);
}

function renderCatalogCards(container, cat, compact = false) {
  const installed = new Set(cat.installed_models || []);
  const activeLocal = cat.active_local_model || "";

  container.innerHTML = (cat.catalog || [])
    .map((m) => {
      const isInstalled = installed.has(m.filename);
      const isActive = m.filename === activeLocal;
      let actionBtn = "";
      if (isActive) {
        actionBtn = `<span class="px-2.5 py-1 text-[11px] font-semibold rounded bg-emerald-100 text-emerald-800">Đang chọn</span>`;
      } else if (isInstalled) {
        actionBtn = `<button data-select-gguf="${esc(m.filename)}" class="px-2.5 py-1 text-[11px] font-medium bg-[#1e3a5f] text-white rounded hover:bg-slate-800">Dùng não này</button>`;
      } else {
        actionBtn = `<button data-dl-gguf="${esc(m.key)}" class="px-2.5 py-1 text-[11px] font-medium border border-slate-300 rounded hover:bg-slate-100">Tải về máy</button>`;
      }
      return `
        <div class="p-3 rounded-lg border ${isActive ? "border-[#1e3a5f] bg-blue-50/40" : "border-slate-200"} flex items-center justify-between gap-2">
          <div>
            <div class="font-semibold text-xs text-slate-900">${esc(m.title)}</div>
            ${compact ? "" : `<p class="text-[11px] text-slate-500 mt-0.5">${esc(m.desc)}</p>`}
          </div>
          <div class="shrink-0">${actionBtn}</div>
        </div>`;
    })
    .join("");

  container.querySelectorAll("[data-select-gguf]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const fname = btn.dataset.selectGguf;
        await api("/api/brain/select-local", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ filename: fname }),
        });
        if (window.nestorBridge?.restartLlm) {
          showToast("Đang nạp lại bộ não cục bộ...", "info");
          await window.nestorBridge.restartLlm();
        }
        showToast(`Đã chọn não cục bộ: ${fname}`, "success");
        await refreshBrainStatus();
        await loadCatalog();
        if (!$("brain-modal").classList.contains("hidden")) await openBrainModal();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });

  container.querySelectorAll("[data-dl-gguf]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api("/api/brain/download", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ model_key: btn.dataset.dlGguf }),
        });
        showToast("Đã bắt đầu tải model GGUF về máy...");
        pollDownloadProgress();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

async function pollDownloadProgress() {
  clearTimeout(state.downloadPollTimer);
  const cat = await api("/api/brain/catalog");
  const box = $("download-progress-box");
  if (cat.downloading) {
    box.classList.remove("hidden");
    $("dl-status-text").textContent = `${cat.status_text} (${cat.downloaded_mb}/${cat.total_mb} MB • ${cat.speed_mbs} MB/s)`;
    $("dl-pct-text").textContent = `${cat.progress_pct}%`;
    $("dl-bar").style.width = `${cat.progress_pct}%`;
    state.downloadPollTimer = setTimeout(pollDownloadProgress, 1200);
  } else {
    if (cat.completed) {
      box.classList.add("hidden");
      showToast(cat.status_text || "Tải model xong!", "success");
      if (window.nestorBridge?.restartLlm) {
        await window.nestorBridge.restartLlm();
      }
      await loadCatalog();
      await refreshBrainStatus();
    } else if (cat.error) {
      box.classList.remove("hidden");
      $("dl-status-text").textContent = cat.error;
    }
  }
}

async function loadCatalog() {
  const cat = await api("/api/brain/catalog");
  $("local-runtime-badge").textContent = cat.llama_binary_present
    ? `llama-server sẵn sàng | Đã cài ${cat.installed_models.length} model`
    : `Chế độ Ollama / Chưa có llama-server.exe | Đã cài ${cat.installed_models.length} model`;
  renderCatalogCards($("local-catalog-list"), cat, false);
  if (cat.downloading) pollDownloadProgress();
}

$("btn-open-brain-modal").addEventListener("click", openBrainModal);
if ($("btn-qs-brain")) $("btn-qs-brain").addEventListener("click", openBrainModal);
if ($("btn-qs-dismiss")) {
  $("btn-qs-dismiss").addEventListener("click", () => {
    sessionStorage.setItem("nestor_qs_dismissed", "1");
    $("quickstart-banner").classList.add("hidden");
  });
}
$("btn-close-brain-modal").addEventListener("click", () => $("brain-modal").classList.add("hidden"));
$("btn-goto-brain-settings").addEventListener("click", () => {
  $("brain-modal").classList.add("hidden");
  switchTab("settings");
});

document.querySelectorAll(".quick-mode-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const mode = btn.dataset.quickMode;
    await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ brain_mode: mode }),
    });
    if (mode === "local_gguf" && window.nestorBridge?.startLlm) {
      await window.nestorBridge.startLlm();
    }
    showToast("Đã chuyển chế độ Não cho Nestor.", "success");
    await openBrainModal();
  });
});

$("btn-bm-save-gemini").addEventListener("click", async () => {
  try {
    await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        gemini_default_model: $("bm-gemini-default").value,
        gemini_strong_model: $("bm-gemini-strong").value,
      }),
    });
    showToast("Đã cập nhật model Gemini cho Nestor.", "success");
    await openBrainModal();
    if (!$("tab-settings").classList.contains("hidden")) await loadSettings();
  } catch (err) {
    showToast(err.message, "error");
  }
});

// ---------------- Assignments & Samples Picker ----------------

async function loadSamplesPicker(selectedIds = []) {
  state.samples = await api("/api/samples");
  const container = $("asg-samples-picker");
  if (!state.samples.length) {
    container.innerHTML = `<span class="text-slate-400">Chưa có bài mẫu nào trong Kho Bài mẫu.</span>`;
    return;
  }
  const set = new Set(selectedIds.map(Number));
  container.innerHTML = state.samples
    .map(
      (s) => `
      <label class="flex items-center gap-2 cursor-pointer py-0.5">
        <input type="checkbox" class="asg-sample-cb rounded border-slate-300" value="${s.id}" ${set.has(s.id) ? "checked" : ""} />
        <span class="truncate">${esc(s.tieu_de)} (${s.cap_hoc === "cao_hoc" ? "Cao học" : "Cử nhân"} - ${s.diem_so}đ)</span>
      </label>`
    )
    .join("");
}

async function deleteAssignmentById(assignmentId, title, totalSubs) {
  const msg = `Bạn chắc chắn muốn XÓA VĨNH VIỄN đợt chấm "${title}"?\nToàn bộ ${totalSubs || 0} bài nộp, điểm số, nhận xét và lịch sử hỏi-đáp thuộc đợt chấm này sẽ bị xóa sạch.`;
  if (!confirm(msg)) return;
  try {
    const res = await api(`/api/assignments/${assignmentId}`, { method: "DELETE" });
    if (state.currentAssignmentId === assignmentId) {
      clearTimeout(state.batchPollTimer);
      state.currentAssignmentId = null;
      state.currentSubmissions = [];
      if (state.currentReviewData?.submission?.assignment_id === assignmentId) {
        state.currentSubmissionId = null;
        state.currentReviewData = null;
        $("review-workspace").classList.add("hidden");
        $("review-empty").classList.remove("hidden");
      }
      populateAssignmentForm(null);
      $("assignment-workspace").classList.add("hidden");
      $("no-assignment-selected").classList.remove("hidden");
    }
    showToast(`Đã xóa đợt chấm và ${res.deleted_submissions || 0} bài nộp.`, "success");
    await loadAssignments();
    await loadClasses();
  } catch (err) {
    showToast("Lỗi xóa đợt chấm: " + err.message, "error");
  }
}

async function loadAssignments(selectId = null) {
  state.assignments = await api("/api/assignments");
  const listEl = $("assignments-list");
  const delAllBtn = $("btn-delete-all-assignments");
  if (delAllBtn) delAllBtn.classList.toggle("hidden", !state.assignments.length);
  if (!state.assignments.length) {
    listEl.innerHTML = `<p class="text-xs text-slate-400 py-3 text-center">Chưa có đợt chấm nào.</p>`;
    state.currentAssignmentId = null;
    state.currentSubmissions = [];
    $("assignment-workspace").classList.add("hidden");
    $("no-assignment-selected").classList.remove("hidden");
  } else {
    listEl.innerHTML = state.assignments
      .map((a) => {
        const active = a.id === state.currentAssignmentId;
        return `
          <div data-id="${a.id}" class="asg-item p-2.5 rounded-lg border cursor-pointer transition ${
            active ? "bg-blue-50 border-[#1e3a5f]" : "border-slate-200 hover:bg-slate-50"
          }">
            <div class="flex items-center justify-between gap-1.5">
              <span class="font-semibold text-sm text-slate-800 truncate">${esc(a.tieu_de)}</span>
              <div class="flex items-center gap-1 shrink-0">
                <span class="text-[11px] px-1.5 py-0.5 rounded bg-slate-100 text-slate-600">${
                  a.cap_hoc === "cao_hoc" ? "Cao học" : "Cử nhân"
                }</span>
                <button type="button" data-delete-asg="${a.id}" data-asg-title="${esc(a.tieu_de)}" data-asg-total="${a.total_submissions || 0}" class="px-1.5 py-0.5 text-[11px] rounded text-red-600 hover:bg-red-50 border border-transparent hover:border-red-200" title="Xóa đợt chấm và toàn bộ dữ liệu">Xóa</button>
              </div>
            </div>
            <div class="text-[11px] text-slate-500 mt-1 flex justify-between gap-2">
              <span class="truncate">${a.lop_hoc ? `<span class="text-[#1e3a5f] font-medium">${esc(a.lop_hoc)}</span> &bull; ` : ""}${a.completed_count || 0}/${a.total_submissions || 0} bài xong</span>
              ${a.marked_count ? `<span class="text-amber-700 font-medium shrink-0">${a.marked_count} Marked</span>` : ""}
            </div>
          </div>`;
      })
      .join("");
    listEl.querySelectorAll(".asg-item").forEach((el) => {
      el.addEventListener("click", () => selectAssignment(Number(el.dataset.id)));
    });
    listEl.querySelectorAll("[data-delete-asg]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        deleteAssignmentById(Number(btn.dataset.deleteAsg), btn.dataset.asgTitle || "", Number(btn.dataset.asgTotal || 0));
      });
    });
  }

  if (selectId) {
    await selectAssignment(selectId);
  } else if (!state.currentAssignmentId && state.assignments.length) {
    await selectAssignment(state.assignments[0].id);
  }
}

function populateAssignmentForm(asg) {
  if (!asg) {
    $("asg-id").value = "";
    $("asg-title").value = "";
    if ($("asg-class")) $("asg-class").value = "";
    $("asg-level").value = "cu_nhan";
    $("asg-scale").value = "10";
    $("asg-rounding").value = "0.25";
    $("asg-prompt").value = "";
    $("asg-rubric").value = "";
    $("assignment-form-title").textContent = "Tạo đợt chấm mới";
    loadSamplesPicker([]);
    return;
  }
  $("asg-id").value = asg.id;
  $("asg-title").value = asg.tieu_de || "";
  if ($("asg-class")) $("asg-class").value = asg.lop_hoc || "";
  $("asg-level").value = asg.cap_hoc || "cu_nhan";
  $("asg-scale").value = asg.thang_diem ?? 10;
  $("asg-rounding").value = String(asg.buoc_lam_tron ?? 0.25);
  $("asg-prompt").value = asg.de_bai || "";
  $("asg-rubric").value = asg.yeu_cau_va_rubric || "";
  $("assignment-form-title").textContent = `Cập nhật đợt chấm #${asg.id}`;
  loadSamplesPicker(asg.sample_ids || []);
}

async function selectAssignment(assignmentId) {
  state.currentAssignmentId = assignmentId;
  const data = await api(`/api/assignments/${assignmentId}`);
  const asg = data.assignment;
  state.currentSubmissions = data.submissions || [];

  $("no-assignment-selected").classList.add("hidden");
  $("assignment-workspace").classList.remove("hidden");

  $("ws-asg-title").textContent = asg.tieu_de;
  $("ws-asg-level").textContent = asg.cap_hoc === "cao_hoc" ? "Cao học" : "Cử nhân";
  const classTag = asg.lop_hoc ? `Lớp: ${asg.lop_hoc} | ` : "";
  $("ws-asg-meta").textContent = `${classTag}Thang điểm: ${asg.thang_diem} | Làm tròn: ${asg.buoc_lam_tron} | Tạo ngày: ${(asg.ngay_tao || "").slice(0, 10)}`;

  populateAssignmentForm(asg);
  renderSubmissionsTable();
  await refreshBatchStatus();

  document.querySelectorAll(".asg-item").forEach((el) => {
    const isThis = Number(el.dataset.id) === assignmentId;
    el.classList.toggle("bg-blue-50", isThis);
    el.classList.toggle("border-[#1e3a5f]", isThis);
  });
}

$("btn-new-assignment").addEventListener("click", () => populateAssignmentForm(null));
$("btn-cancel-asg-edit").addEventListener("click", () => populateAssignmentForm(null));
if ($("btn-delete-all-assignments")) {
  $("btn-delete-all-assignments").addEventListener("click", async () => {
    if (!state.assignments.length) return;
    const totalSubs = state.assignments.reduce((acc, a) => acc + (a.total_submissions || 0), 0);
    const msg = `Bạn chắc chắn muốn XÓA SẠCH TẤT CẢ ${state.assignments.length} đợt chấm và toàn bộ ${totalSubs} bài nộp?\nMọi điểm số, nhận xét, lịch sử chat và hồ sơ sinh viên đi kèm sẽ bị xóa vĩnh viễn.`;
    if (!confirm(msg)) return;
    try {
      const res = await api("/api/assignments", { method: "DELETE" });
      clearTimeout(state.batchPollTimer);
      state.currentAssignmentId = null;
      state.currentSubmissions = [];
      state.currentSubmissionId = null;
      state.currentReviewData = null;
      state.selectedStudentMsv = null;
      state.selectedStudentMsvs.clear();
      populateAssignmentForm(null);
      $("assignment-workspace").classList.add("hidden");
      $("no-assignment-selected").classList.remove("hidden");
      $("review-workspace").classList.add("hidden");
      $("review-empty").classList.remove("hidden");
      showToast(`Đã xóa sạch ${res.deleted_assignments || 0} đợt chấm và ${res.deleted_submissions || 0} bài nộp.`, "success");
      await loadAssignments();
      await loadClasses();
    } catch (err) {
      showToast("Lỗi xóa toàn bộ danh sách: " + err.message, "error");
    }
  });
}

$("assignment-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = $("asg-id").value;
  const sampleIds = Array.from(document.querySelectorAll(".asg-sample-cb:checked")).map((cb) => Number(cb.value));
  const payload = {
    tieu_de: $("asg-title").value.trim(),
    cap_hoc: $("asg-level").value,
    lop_hoc: $("asg-class") ? $("asg-class").value.trim() : "",
    thang_diem: Number($("asg-scale").value) || 10,
    buoc_lam_tron: Number($("asg-rounding").value),
    de_bai: $("asg-prompt").value,
    yeu_cau_va_rubric: $("asg-rubric").value,
    sample_ids: sampleIds,
  };
  try {
    let saved;
    if (id) {
      saved = await api(`/api/assignments/${id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast("Đã cập nhật đợt chấm.", "success");
    } else {
      saved = await api("/api/assignments", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast("Đã tạo đợt chấm mới.", "success");
    }
    await loadAssignments(saved.id);
    await loadClasses();
  } catch (err) {
    showToast(err.message, "error");
  }
});

// ---------------- Submissions Table & Upload ----------------

function statusBadge(s) {
  const map = {
    pending: `<span class="px-2 py-0.5 text-[11px] rounded bg-slate-100 text-slate-700">Chờ chấm</span>`,
    grading: `<span class="px-2 py-0.5 text-[11px] rounded bg-blue-100 text-blue-800">Đang chấm...</span>`,
    completed: `<span class="px-2 py-0.5 text-[11px] rounded bg-emerald-100 text-emerald-800">Đã chấm</span>`,
    error: `<span class="px-2 py-0.5 text-[11px] rounded bg-red-100 text-red-800" title="${esc(s.error_message)}">Lỗi</span>`,
  };
  return map[s.status] || esc(s.status);
}

function riskBadges(s) {
  if (s.status !== "completed") {
    return `<span class="text-xs text-slate-400">-</span>`;
  }
  const parts = [];
  if (s.anomaly_flag) {
    parts.push(`<span class="inline-block px-1.5 py-0.5 text-[11px] font-semibold rounded bg-red-100 text-red-800 border border-red-300">Nhảy vọt phong độ</span>`);
  }
  const r = s.ai_risk_level || "Chưa chấm";
  if (r === "Cao") {
    parts.push(`<span class="inline-block px-1.5 py-0.5 text-[11px] font-semibold rounded bg-red-50 text-red-700 border border-red-200">AI: Cao</span>`);
  } else if (r === "Trung bình") {
    parts.push(`<span class="inline-block px-1.5 py-0.5 text-[11px] font-semibold rounded bg-amber-50 text-amber-800 border border-amber-200">AI: Trung bình</span>`);
  } else if (r === "Thấp") {
    parts.push(`<span class="inline-block px-1.5 py-0.5 text-[11px] rounded bg-emerald-50 text-emerald-700">AI: Thấp</span>`);
  }
  if (s.marked) {
    parts.push(`<span class="inline-block px-1.5 py-0.5 text-[11px] font-bold rounded bg-amber-200 text-amber-950">Marked</span>`);
  }
  return parts.join(" ") || `<span class="text-xs text-slate-400">-</span>`;
}

function renderSubmissionsTable() {
  const tbody = $("submissions-tbody");
  if (!state.currentSubmissions.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="px-4 py-8 text-center text-xs text-slate-400">Chưa có bài nộp nào. Kéo-thả file hoặc dán link Google Docs ở trên.</td></tr>`;
    return;
  }

  tbody.innerHTML = state.currentSubmissions
    .map((s) => {
      const scoreText = s.diem_so !== null && s.diem_so !== undefined ? Number(s.diem_so).toFixed(2) : "-";
      const missingBtn = s.metadata_missing
        ? `<button data-edit-meta="${s.id}" class="ml-1 px-1.5 py-0.5 text-[10px] font-semibold rounded bg-amber-100 text-amber-900 border border-amber-300 hover:bg-amber-200">Thiếu TT - Bổ sung</button>`
        : "";
      return `
        <tr class="hover:bg-slate-50">
          <td class="px-3 py-2.5">
            <div class="font-medium text-slate-900">${esc(s.extracted_ho_ten || "(Chưa rõ họ tên)")}${missingBtn}</div>
            <div class="text-[11px] text-slate-500 truncate max-w-[220px]">${esc(s.source_name)} (${s.word_count || 0} từ)</div>
          </td>
          <td class="px-3 py-2.5 text-xs">
            <div class="font-mono text-slate-800">${esc(s.msv || s.extracted_msv || "-")}</div>
            <div class="text-slate-500">${esc(s.extracted_chuyen_nganh || "")}</div>
          </td>
          <td class="px-3 py-2.5">${statusBadge(s)}</td>
          <td class="px-3 py-2.5 font-bold text-slate-900">${scoreText}</td>
          <td class="px-3 py-2.5 space-y-1">${riskBadges(s)}</td>
          <td class="px-3 py-2.5 text-right whitespace-nowrap space-x-1">
            <button data-open-review="${s.id}" class="px-2.5 py-1 text-xs font-medium bg-[#1e3a5f] text-white rounded hover:bg-slate-800">Duyệt bài</button>
            <button data-edit-meta="${s.id}" class="px-2 py-1 text-xs border border-slate-300 rounded hover:bg-slate-100">Sửa TT</button>
            <button data-delete-sub="${s.id}" data-sub-label="${esc(s.extracted_ho_ten || s.source_name || "#" + s.id)}" class="px-2 py-1 text-xs border border-red-200 text-red-700 rounded hover:bg-red-50">Xóa</button>
          </td>
        </tr>`;
    })
    .join("");

  tbody.querySelectorAll("[data-open-review]").forEach((btn) => {
    btn.addEventListener("click", () => openReview(Number(btn.dataset.openReview)));
  });
  tbody.querySelectorAll("[data-edit-meta]").forEach((btn) => {
    btn.addEventListener("click", () => openMetaModal(Number(btn.dataset.editMeta)));
  });
  tbody.querySelectorAll("[data-delete-sub]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const subId = Number(btn.dataset.deleteSub);
      const label = btn.dataset.subLabel || `#${subId}`;
      if (!confirm(`Xóa bài nộp "${label}" khỏi đợt chấm này?`)) return;
      try {
        await api(`/api/submissions/${subId}`, { method: "DELETE" });
        if (state.currentSubmissionId === subId) {
          state.currentSubmissionId = null;
          state.currentReviewData = null;
          $("review-workspace").classList.add("hidden");
          $("review-empty").classList.remove("hidden");
        }
        showToast("Đã xóa bài nộp.", "success");
        if (state.currentAssignmentId) {
          await selectAssignment(state.currentAssignmentId);
          await loadAssignments();
        }
      } catch (err) {
        showToast("Lỗi xóa bài nộp: " + err.message, "error");
      }
    });
  });
}

const dropzone = $("dropzone");
const fileInput = $("file-input");

dropzone.addEventListener("click", () => fileInput.click());
dropzone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropzone.classList.add("dropzone-active");
});
dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dropzone-active"));
dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("dropzone-active");
  if (e.dataTransfer.files?.length) handleUploadFiles(e.dataTransfer.files);
});
fileInput.addEventListener("change", () => {
  if (fileInput.files?.length) handleUploadFiles(fileInput.files);
  fileInput.value = "";
});

async function handleUploadFiles(files) {
  if (!state.currentAssignmentId) return;
  const fd = new FormData();
  for (const f of files) fd.append("files", f);
  try {
    showToast(`Đang nạp & phân tích Lớp 1 cho ${files.length} file...`);
    const res = await api(`/api/assignments/${state.currentAssignmentId}/upload`, { method: "POST", body: fd });
    showUploadFeedback(res.results || []);
    await selectAssignment(state.currentAssignmentId);
  } catch (err) {
    showToast(err.message, "error");
  }
}

$("btn-import-gdocs").addEventListener("click", async () => {
  if (!state.currentAssignmentId) return;
  const urls = $("gdocs-urls")
    .value.split(/\r?\n/)
    .map((u) => u.trim())
    .filter(Boolean);
  if (!urls.length) {
    showToast("Vui lòng dán ít nhất 1 đường link Google Docs.", "error");
    return;
  }
  try {
    showToast(`Đang tải ${urls.length} link Google Docs...`);
    const res = await api(`/api/assignments/${state.currentAssignmentId}/import-gdocs`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ urls }),
    });
    showUploadFeedback(res.results || []);
    await selectAssignment(state.currentAssignmentId);
  } catch (err) {
    showToast(err.message, "error");
  }
});

$("btn-load-demo-samples").addEventListener("click", async () => {
  if (!state.currentAssignmentId) return;
  try {
    showToast("Đang nạp 2 bài tiểu luận mẫu...");
    const res = await api(`/api/assignments/${state.currentAssignmentId}/load-demo-samples`, { method: "POST" });
    showUploadFeedback(res.results || []);
    await selectAssignment(state.currentAssignmentId);
  } catch (err) {
    showToast(err.message, "error");
  }
});

$("btn-reextract-meta").addEventListener("click", async () => {
  if (!state.currentAssignmentId) return;
  try {
    showToast("Đang quét lại Họ tên / MSV từ nội dung và tên file...");
    const res = await api(`/api/assignments/${state.currentAssignmentId}/reextract-metadata`, { method: "POST" });
    state.currentSubmissions = res.submissions || [];
    renderSubmissionsTable();
    showToast(`Đã cập nhật thông tin cho ${res.updated_count || 0} bài nộp.`, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
});

function showUploadFeedback(results) {
  const box = $("upload-feedback");
  if (!results.length) {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");
  box.innerHTML = results
    .map((r) => {
      const label = esc(r.filename || r.url || "File");
      if (r.ok) {
        return `<div class="text-emerald-700">&#10003; <strong>${label}</strong>: Đã nạp thành công.</div>`;
      }
      return `<div class="text-red-700">&#10007; <strong>${label}</strong>: ${esc(r.error)}</div>`;
    })
    .join("");
}

// ---------------- Batch Controls & Excel Export ----------------

async function refreshBatchStatus() {
  if (!state.currentAssignmentId) return;
  const st = await api(`/api/assignments/${state.currentAssignmentId}/batch/status`);
  const pct = st.total > 0 ? Math.round(((st.completed + st.errors) / st.total) * 100) : 0;
  $("batch-progress-bar").style.width = `${pct}%`;

  let txt = `Tổng: ${st.total} bài | Đã xong: ${st.completed} | Chờ: ${st.pending} | Lỗi: ${st.errors}`;
  if (st.running) {
    txt = (st.paused ? "[ĐANG TẠM DỪNG] " : `[NESTOR ĐANG CHẤM: ${st.current_file}] `) + txt;
  }
  $("batch-summary-text").textContent = txt;

  $("btn-batch-pause").classList.toggle("hidden", !(st.running && !st.paused));
  $("btn-batch-resume").classList.toggle("hidden", !(st.running && st.paused));
  $("btn-batch-start").disabled = st.running;

  if (st.running) {
    clearTimeout(state.batchPollTimer);
    state.batchPollTimer = setTimeout(async () => {
      if (state.currentAssignmentId) {
        const data = await api(`/api/assignments/${state.currentAssignmentId}`);
        state.currentSubmissions = data.submissions || [];
        renderSubmissionsTable();
        await refreshBatchStatus();
      }
    }, 2000);
  }
}

$("btn-batch-start").addEventListener("click", async () => {
  if (!state.currentAssignmentId) return;
  await api(`/api/assignments/${state.currentAssignmentId}/batch/start`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({}),
  });
  showToast("Nestor đã bắt đầu chấm hàng loạt.");
  await refreshBatchStatus();
});

$("btn-batch-pause").addEventListener("click", async () => {
  if (!state.currentAssignmentId) return;
  await api(`/api/assignments/${state.currentAssignmentId}/batch/pause`, { method: "POST" });
  await refreshBatchStatus();
});

$("btn-batch-resume").addEventListener("click", async () => {
  if (!state.currentAssignmentId) return;
  await api(`/api/assignments/${state.currentAssignmentId}/batch/resume`, { method: "POST" });
  await refreshBatchStatus();
});

$("btn-batch-retry").addEventListener("click", async () => {
  if (!state.currentAssignmentId) return;
  await api(`/api/assignments/${state.currentAssignmentId}/batch/retry-errors`, { method: "POST" });
  showToast("Đang chạy lại các bài lỗi.");
  await refreshBatchStatus();
});

$("btn-delete-assignment").addEventListener("click", async () => {
  if (!state.currentAssignmentId) return;
  const cur = state.assignments.find((a) => a.id === state.currentAssignmentId);
  await deleteAssignmentById(
    state.currentAssignmentId,
    cur?.tieu_de || `#${state.currentAssignmentId}`,
    state.currentSubmissions.length
  );
});

$("btn-export-excel").addEventListener("click", async () => {
  if (!state.currentAssignmentId) return;
  const inc = $("export-include-marked").checked ? "true" : "false";
  try {
    const res = await api(`/api/assignments/${state.currentAssignmentId}/export?include_marked=${inc}`);
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `Nestor_KetQua_${state.currentAssignmentId}.xlsx`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  } catch (err) {
    showToast("Lỗi xuất Excel: " + err.message, "error");
  }
});

// ---------------- Metadata Modal ----------------

function openMetaModal(submissionId) {
  const sub = state.currentSubmissions.find((s) => s.id === submissionId) ||
    (state.currentReviewData && state.currentReviewData.submission.id === submissionId ? state.currentReviewData.submission : null);
  if (!sub) return;
  $("mm-sub-id").value = sub.id;
  $("mm-ho-ten").value = sub.extracted_ho_ten || "";
  $("mm-msv").value = sub.msv || sub.extracted_msv || "";
  $("mm-nganh").value = sub.extracted_chuyen_nganh || "";
  $("mm-dob").value = sub.extracted_dob || "";
  $("meta-modal").classList.remove("hidden");
}

$("btn-mm-cancel").addEventListener("click", () => $("meta-modal").classList.add("hidden"));

$("meta-modal-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const subId = Number($("mm-sub-id").value);
  try {
    await api(`/api/submissions/${subId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        extracted_ho_ten: $("mm-ho-ten").value.trim(),
        extracted_msv: $("mm-msv").value.trim(),
        extracted_chuyen_nganh: $("mm-nganh").value.trim(),
        extracted_dob: $("mm-dob").value.trim(),
      }),
    });
    $("meta-modal").classList.add("hidden");
    showToast("Đã cập nhật thông tin sinh viên.", "success");
    if (state.currentAssignmentId) await selectAssignment(state.currentAssignmentId);
    if (state.currentSubmissionId === subId) await openReview(subId);
  } catch (err) {
    showToast(err.message, "error");
  }
});

// ---------------- Review 2-Column View & Nestor Q&A ----------------

function findQuoteRange(text, quote) {
  if (!quote || quote.length < 8) return null;
  const idx = text.indexOf(quote);
  if (idx !== -1) return [idx, idx + quote.length];

  const normChars = [];
  const origIndices = [];
  let prevSpace = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (/\s/.test(ch)) {
      if (!prevSpace && normChars.length > 0) {
        normChars.push(" ");
        origIndices.push(i);
      }
      prevSpace = true;
    } else {
      normChars.push(ch.toLowerCase());
      origIndices.push(i);
      prevSpace = false;
    }
  }
  const normText = normChars.join("");
  const normQuote = quote.replace(/\s+/g, " ").trim().toLowerCase();
  const nIdx = normText.indexOf(normQuote);
  if (nIdx === -1) return null;
  const startOrig = origIndices[nIdx];
  const endPos = Math.min(origIndices.length - 1, nIdx + normQuote.length - 1);
  return [startOrig, origIndices[endPos] + 1];
}

function renderHighlightedEssay(rawText, passages) {
  const ranges = [];
  (passages || []).forEach((p, idx) => {
    const span = findQuoteRange(rawText, p.exact_quote);
    if (span) ranges.push({ start: span[0], end: span[1], idx, passage: p });
  });
  ranges.sort((a, b) => a.start - b.start);

  const nonOverlapping = [];
  let cursor = 0;
  for (const r of ranges) {
    if (r.start >= cursor) {
      nonOverlapping.push(r);
      cursor = r.end;
    }
  }

  let html = "";
  let pos = 0;
  for (const r of nonOverlapping) {
    if (r.start > pos) html += esc(rawText.slice(pos, r.start));
    const cls = r.passage.risk_level === "Cao" ? "ai-hl ai-hl-high" : "ai-hl ai-hl-medium";
    html += `<span class="${cls}" data-flag-idx="${r.idx}" title="${esc(r.passage.category + ": " + r.passage.reason)}">${esc(
      rawText.slice(r.start, r.end)
    )}</span>`;
    pos = r.end;
  }
  if (pos < rawText.length) html += esc(rawText.slice(pos));
  return `<div class="whitespace-pre-wrap">${html}</div>`;
}

function showFlagExplanation(idx) {
  const passages = state.currentReviewData?.submission?.ai_flagged_passages || [];
  const p = passages[idx];
  if (!p) return;

  document.querySelectorAll(".ai-hl").forEach((el) => el.classList.toggle("active", Number(el.dataset.flagIdx) === idx));
  const box = $("rev-active-reason");
  box.classList.remove("hidden");
  box.innerHTML = `
    <div class="flex items-center gap-2 mb-1">
      <span class="px-1.5 py-0.5 text-[10px] font-bold rounded ${
        p.risk_level === "Cao" ? "bg-red-100 text-red-800" : "bg-amber-100 text-amber-800"
      }">${esc(p.risk_level)}</span>
      <strong class="text-slate-900">${esc(p.category)}</strong>
    </div>
    <p class="text-slate-700">${esc(p.reason)}</p>
  `;
}

function renderReviewChats(chats) {
  const listEl = $("rev-chat-list");
  if (!chats || !chats.length) {
    listEl.innerHTML = `<p class="text-slate-400">Hỏi Nestor để kiểm chứng sâu hơn luận điểm, phong cách hoặc trích dẫn trong bài này.</p>`;
    return;
  }
  listEl.innerHTML = chats
    .map((c) => {
      const isUser = c.role === "user";
      return `
        <div class="p-2 rounded-lg ${isUser ? "bg-slate-100 text-slate-800 ml-6" : "bg-blue-50 text-slate-900 mr-4 border border-blue-100"}">
          <div class="text-[10px] font-bold ${isUser ? "text-slate-500" : "text-[#1e3a5f]"} mb-0.5">${
            isUser ? "Giảng viên" : `Nestor (${esc(c.brain_used || "")})`
          }</div>
          <div class="whitespace-pre-wrap">${esc(c.content)}</div>
        </div>`;
    })
    .join("");
  listEl.scrollTop = listEl.scrollHeight;
}

async function openReview(submissionId) {
  state.currentSubmissionId = submissionId;
  const data = await api(`/api/submissions/${submissionId}`);
  state.currentReviewData = data;
  const sub = data.submission;
  const longCtx = data.longitudinal_context || {};

  switchTab("review");
  $("review-empty").classList.add("hidden");
  $("review-workspace").classList.remove("hidden");

  $("rev-header-title").textContent = `${sub.extracted_ho_ten || "(Chưa rõ tên)"} — ${sub.source_name}`;
  $("rev-model-badge").textContent = sub.model_used ? `${sub.brain_used || ""}: ${sub.model_used}` : sub.status;

  const passages = sub.ai_flagged_passages || [];
  $("rev-essay-body").innerHTML = renderHighlightedEssay(sub.raw_text || "", passages);

  if (passages.length) {
    $("rev-highlight-bar").classList.remove("hidden");
    $("rev-flag-count").textContent = `${passages.length} đoạn`;
    $("rev-flag-chips").innerHTML = passages
      .map(
        (p, i) => `
        <button data-chip-idx="${i}" class="px-2 py-1 text-[11px] rounded border ${
          p.risk_level === "Cao" ? "bg-red-100 border-red-300 text-red-900" : "bg-yellow-100 border-yellow-300 text-amber-900"
        } hover:opacity-80">#${i + 1} ${esc(p.category)}</button>`
      )
      .join("");
    $("rev-flag-chips").querySelectorAll("[data-chip-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.chipIdx);
        showFlagExplanation(idx);
        const span = $("rev-essay-body").querySelector(`[data-flag-idx="${idx}"]`);
        if (span) span.scrollIntoView({ behavior: "smooth", block: "center" });
      });
    });
    $("rev-essay-body").querySelectorAll(".ai-hl").forEach((sp) => {
      sp.addEventListener("click", () => showFlagExplanation(Number(sp.dataset.flagIdx)));
      sp.addEventListener("mouseenter", () => showFlagExplanation(Number(sp.dataset.flagIdx)));
    });
    showFlagExplanation(0);
  } else {
    $("rev-highlight-bar").classList.add("hidden");
    $("rev-active-reason").classList.add("hidden");
  }

  const l1 = sub.layer1_metrics || {};
  const signalsHtml = (l1.signals || []).map((sig) => `<li>${esc(sig)}</li>`).join("") || "<li>Không có dấu hiệu bất thường rõ rệt.</li>";
  const clicheHtml = (l1.cliche_hits || []).map((c) => `<span class="px-1.5 py-0.5 rounded bg-slate-100">${esc(c.pattern)} (${c.count}x)</span>`).join(" ");
  $("rev-layer1-panel").innerHTML = `
    <div class="grid grid-cols-2 sm:grid-cols-4 gap-2">
      <div class="p-2 rounded bg-slate-50 border border-slate-200"><div class="text-slate-500">Số từ / câu</div><strong>${l1.word_count || 0} / ${l1.sentence_count || 0}</strong></div>
      <div class="p-2 rounded bg-slate-50 border border-slate-200"><div class="text-slate-500">TB câu / Burstiness SD</div><strong>${l1.avg_sentence_len || 0} / ${l1.burstiness_std || 0}</strong></div>
      <div class="p-2 rounded bg-slate-50 border border-slate-200"><div class="text-slate-500">Em-dash (—) / Zero-width</div><strong>${l1.em_dash_count || 0} / ${l1.zero_width_count || 0}</strong></div>
      <div class="p-2 rounded bg-slate-50 border border-slate-200"><div class="text-slate-500">Nhảy font / Rủi ro L1</div><strong>${l1.font_anomaly_count || 0} / ${l1.layer1_risk_score || 0}/100</strong></div>
    </div>
    <div><strong>Tín hiệu kỹ thuật:</strong><ul class="list-disc pl-5 mt-1 space-y-0.5 text-slate-700">${signalsHtml}</ul></div>
    ${clicheHtml ? `<div class="flex flex-wrap gap-1 pt-1"><strong class="mr-1">Cụm AI sáo mòn:</strong>${clicheHtml}</div>` : ""}
  `;

  if (sub.anomaly_flag) {
    $("rev-anomaly-banner").classList.remove("hidden");
    $("rev-anomaly-reason").textContent = sub.anomaly_reason || longCtx.anomaly_reason || "";
    const priors = longCtx.prior_submissions_summary || [];
    $("rev-anomaly-history").innerHTML = priors
      .map((p) => `<div>&bull; ${esc(p.assignment_title)}: Điểm ${p.diem_so ?? "-"}/${p.thang_diem} (Burstiness SD: ${p.burstiness_std})</div>`)
      .join("");
  } else {
    $("rev-anomaly-banner").classList.add("hidden");
  }

  $("rev-ho-ten").textContent = sub.extracted_ho_ten || "(Chưa rõ)";
  $("rev-msv").textContent = sub.msv || sub.extracted_msv || "(Chưa rõ)";
  $("rev-nganh").textContent = sub.extracted_chuyen_nganh || "-";
  $("rev-dob").textContent = sub.extracted_dob || "-";

  $("rev-ai-score").textContent = sub.diem_de_xuat !== null && sub.diem_de_xuat !== undefined ? sub.diem_de_xuat : "-";
  $("rev-ai-risk").textContent = sub.ai_risk_level || "Chưa chấm";
  $("rev-score-input").value = sub.diem_so !== null && sub.diem_so !== undefined ? sub.diem_so : (sub.diem_de_xuat ?? "");
  $("rev-marked-check").checked = Boolean(sub.marked);
  $("rev-marked-note").value = sub.marked_note || "";
  const summaryEl = $("rev-ai-summary");
  summaryEl.textContent = sub.ai_summary || (sub.status === "error" ? `Lỗi: ${sub.error_message}` : "Bài chưa được Nestor chấm.");
  summaryEl.className =
    sub.status === "error"
      ? "text-xs p-2.5 rounded-lg border bg-red-50 border-red-200 text-red-800"
      : "text-xs text-slate-700 bg-slate-50 p-2.5 rounded-lg border border-slate-200";

  renderFeedbackCard(sub);

  const oral = sub.oral_questions || [];
  if (oral.length) {
    $("rev-oral-card").classList.remove("hidden");
    $("rev-oral-list").innerHTML = oral.map((q) => `<li>${esc(q)}</li>`).join("");
  } else {
    $("rev-oral-card").classList.add("hidden");
  }

  const rubric = sub.rubric_breakdown || [];
  $("rev-rubric-list").innerHTML = rubric.length
    ? rubric
        .map(
          (r) => `
          <div class="p-2.5 rounded-lg bg-slate-50 border border-slate-200">
            <div class="flex justify-between font-semibold text-slate-800">
              <span>${esc(r.criterion)}</span>
              <span>${r.score} / ${r.max_score}</span>
            </div>
            <p class="text-slate-600 mt-1">${esc(r.comment)}</p>
          </div>`
        )
        .join("")
    : `<p class="text-slate-400">Chưa có chi tiết Rubric.</p>`;

  const cits = sub.citation_checks || [];
  $("rev-citation-list").innerHTML = cits.length
    ? cits
        .map((c) => {
          const bad = c.status === "Sai lệch / Nhầm lẫn" || c.status === "Nghi vấn bịa đặt";
          const cls = bad
            ? "bg-red-100 text-red-800"
            : c.status === "Chính xác"
            ? "bg-emerald-100 text-emerald-800"
            : "bg-slate-100 text-slate-700";
          return `
            <div class="p-2.5 rounded-lg border border-slate-200">
              <div class="flex items-start justify-between gap-2">
                <strong class="text-slate-800">${esc(c.quote_or_claim)}</strong>
                <span class="px-1.5 py-0.5 text-[10px] font-semibold rounded shrink-0 ${cls}">${esc(c.status)}</span>
              </div>
              <p class="text-slate-600 mt-1">${esc(c.explanation)}</p>
            </div>`;
        })
        .join("")
    : `<p class="text-slate-400">Chưa có kiểm chứng trích dẫn.</p>`;

  const sources = sub.grounding_sources || [];
  $("rev-grounding-sources").innerHTML = sources.length
    ? `<strong>Nguồn kiểm chứng Internet:</strong> ` +
      sources
        .map((s) => `<a href="${esc(s.uri)}" data-ext-url="${esc(s.uri)}" target="_blank" rel="noopener" class="ext-link text-blue-700 underline mr-2">${esc(s.title)}</a>`)
        .join("")
    : "";
  $("rev-grounding-sources").querySelectorAll(".ext-link").forEach((a) => {
    a.addEventListener("click", (e) => {
      if (window.nestorBridge?.openExternal) {
        e.preventDefault();
        window.nestorBridge.openExternal(a.dataset.extUrl);
      }
    });
  });

  $("rev-nhan-xet-sv").value = sub.nhan_xet_gui_sinh_vien || sub.nhan_xet_chi_tiet || "";
  $("rev-ghi-chu-bai").value = sub.ghi_chu_bai_lam || "";
  $("rev-student-attention").value = sub.student_muc_do_chu_y || "binh_thuong";
  $("rev-student-note").value = sub.student_ghi_chu_giang_vien || "";
  renderReviewChats(data.chats || []);
}

function renderFeedbackCard(sub) {
  const strengths = sub.diem_manh || [];
  const weaknesses = sub.diem_can_cai_thien || [];
  const suggestions = sub.goi_y_sua_bai || [];
  const hasAny = strengths.length || weaknesses.length || suggestions.length;
  $("rev-fb-structured").classList.toggle("hidden", !hasAny);

  const fmtList = (title, items) =>
    items.length
      ? `<strong>${title}:</strong><ul class="list-disc pl-5 mt-1 space-y-0.5">${items.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`
      : "";

  $("rev-fb-strengths").innerHTML = fmtList("Điểm mạnh", strengths);
  $("rev-fb-strengths").classList.toggle("hidden", !strengths.length);
  $("rev-fb-weaknesses").innerHTML = fmtList("Hạn chế cần sửa", weaknesses);
  $("rev-fb-weaknesses").classList.toggle("hidden", !weaknesses.length);
  $("rev-fb-suggestions").innerHTML = fmtList("Gợi ý chỉnh sửa", suggestions);
  $("rev-fb-suggestions").classList.toggle("hidden", !suggestions.length);
}

$("btn-back-to-asg").addEventListener("click", () => switchTab("assignments"));
$("btn-rev-edit-meta").addEventListener("click", () => {
  if (state.currentSubmissionId) openMetaModal(state.currentSubmissionId);
});

$("btn-rev-prev").addEventListener("click", () => {
  const idx = state.currentSubmissions.findIndex((s) => s.id === state.currentSubmissionId);
  if (idx > 0) openReview(state.currentSubmissions[idx - 1].id);
});
$("btn-rev-next").addEventListener("click", () => {
  const idx = state.currentSubmissions.findIndex((s) => s.id === state.currentSubmissionId);
  if (idx >= 0 && idx < state.currentSubmissions.length - 1) openReview(state.currentSubmissions[idx + 1].id);
});

$("btn-rev-save").addEventListener("click", async () => {
  if (!state.currentSubmissionId) return;
  const scoreVal = $("rev-score-input").value;
  try {
    await api(`/api/submissions/${state.currentSubmissionId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        diem_so: scoreVal === "" ? null : Number(scoreVal),
        marked: $("rev-marked-check").checked,
        marked_note: $("rev-marked-note").value,
        nhan_xet_chi_tiet: $("rev-nhan-xet-sv").value,
        nhan_xet_gui_sinh_vien: $("rev-nhan-xet-sv").value,
        ghi_chu_bai_lam: $("rev-ghi-chu-bai").value,
        student_muc_do_chu_y: $("rev-student-attention").value,
        student_ghi_chu_giang_vien: $("rev-student-note").value,
      }),
    });
    showToast("Đã lưu điểm, Marked và ghi chú sinh viên vào SQLite.", "success");
    if (state.currentAssignmentId) {
      const data = await api(`/api/assignments/${state.currentAssignmentId}`);
      state.currentSubmissions = data.submissions || [];
      renderSubmissionsTable();
    }
  } catch (err) {
    showToast(err.message, "error");
  }
});

async function regradeCurrentSubmission(forceStrong) {
  if (!state.currentSubmissionId) return;
  const btnDef = $("btn-rev-grade-default");
  const btnStrong = $("btn-rev-regrade-strong");
  if (btnDef) btnDef.disabled = true;
  if (btnStrong) btnStrong.disabled = true;
  try {
    showToast(
      forceStrong
        ? "Nestor đang chấm lại bằng Model mạnh (bài dài sẽ tự chia nhiều phần)..."
        : "Nestor đang đọc & chấm bài (bài dài sẽ tự chia nhiều phần)..."
    );
    const res = await api(`/api/submissions/${state.currentSubmissionId}/grade`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force_strong: forceStrong }),
    });
    await openReview(state.currentSubmissionId);
    if (state.currentAssignmentId) {
      const data = await api(`/api/assignments/${state.currentAssignmentId}`);
      state.currentSubmissions = data.submissions || [];
      renderSubmissionsTable();
    }
    const sub = res?.submission;
    if (sub?.status === "error") {
      showToast(sub.error_message || "Chấm bài thất bại.", "error");
    } else {
      showToast("Nestor đã chấm xong!", "success");
    }
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    if (btnDef) btnDef.disabled = false;
    if (btnStrong) btnStrong.disabled = false;
  }
}

$("btn-rev-grade-default").addEventListener("click", () => regradeCurrentSubmission(false));
$("btn-rev-regrade-strong").addEventListener("click", () => regradeCurrentSubmission(true));

$("btn-rev-gen-feedback").addEventListener("click", async () => {
  if (!state.currentSubmissionId) return;
  const btn = $("btn-rev-gen-feedback");
  btn.disabled = true;
  try {
    showToast("Nestor đang viết nhận xét gửi sinh viên...");
    const res = await api(`/api/submissions/${state.currentSubmissionId}/generate-feedback`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tone: $("rev-fb-tone").value }),
    });
    const sub = res.submission;
    if (state.currentReviewData) state.currentReviewData.submission = sub;
    renderFeedbackCard(sub);
    $("rev-nhan-xet-sv").value = sub.nhan_xet_gui_sinh_vien || "";
    showToast("Nestor đã viết xong nhận xét!", "success");
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
});

$("btn-rev-copy-feedback").addEventListener("click", async () => {
  const txt = $("rev-nhan-xet-sv").value.trim();
  if (!txt) {
    showToast("Chưa có nội dung nhận xét để sao chép.", "error");
    return;
  }
  const sub = state.currentReviewData?.submission || {};
  const parts = [txt];
  if (sub.diem_manh?.length) parts.push("\nĐiểm mạnh:\n- " + sub.diem_manh.join("\n- "));
  if (sub.diem_can_cai_thien?.length) parts.push("\nCần cải thiện:\n- " + sub.diem_can_cai_thien.join("\n- "));
  if (sub.goi_y_sua_bai?.length) parts.push("\nGợi ý chỉnh sửa:\n- " + sub.goi_y_sua_bai.join("\n- "));
  try {
    await navigator.clipboard.writeText(parts.join("\n"));
    showToast("Đã sao chép nhận xét gửi sinh viên.", "success");
  } catch (_) {
    $("rev-nhan-xet-sv").select();
    document.execCommand("copy");
    showToast("Đã sao chép nhận xét.", "success");
  }
});

$("rev-chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.currentSubmissionId) return;
  const msg = $("rev-chat-input").value.trim();
  if (!msg) return;
  $("rev-chat-input").value = "";
  $("btn-rev-chat-send").disabled = true;
  try {
    const res = await api(`/api/submissions/${state.currentSubmissionId}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: msg }),
    });
    renderReviewChats(res.chats || []);
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    $("btn-rev-chat-send").disabled = false;
  }
});

// ---------------- Students & Class Portfolios Tab ----------------

function syncClassDatalistAndSelects() {
  const dl = $("classes-datalist");
  if (dl) {
    dl.innerHTML = (state.studentClasses || [])
      .map((c) => `<option value="${esc(c.ten_lop)}"></option>`)
      .join("");
  }
  const bulkSel = $("bulk-class-select");
  if (bulkSel) {
    bulkSel.innerHTML =
      `<option value="">-- Chưa phân lớp --</option>` +
      (state.studentClasses || [])
        .map((c) => `<option value="${esc(c.ten_lop)}">${esc(c.ten_lop)}</option>`)
        .join("");
  }
}

function renderClassFolders() {
  const container = $("classes-folder-list");
  if (!container) return;
  const summary = state.classSummary || {};
  const total = summary.total_students || 0;
  const unassigned = summary.unassigned_count || 0;

  const isAll = state.selectedClassFilter === "__all__";
  let html = `
    <div data-class-filter="__all__" class="class-folder-item p-2.5 rounded-lg border cursor-pointer transition ${
      isAll ? "bg-blue-50 border-[#1e3a5f]" : "border-slate-200 hover:bg-slate-50"
    }">
      <div class="flex items-center justify-between gap-1">
        <span class="font-semibold text-xs text-slate-900">Tất cả sinh viên</span>
        <span class="px-1.5 py-0.5 text-[11px] rounded bg-slate-100 text-slate-700 font-semibold">${total}</span>
      </div>
    </div>`;

  (state.studentClasses || []).forEach((c) => {
    const active = state.selectedClassFilter === c.ten_lop;
    const avgTxt = c.avg_score !== null && c.avg_score !== undefined ? `TB ${Number(c.avg_score).toFixed(2)}` : "Chưa có điểm";
    html += `
      <div data-class-filter="${esc(c.ten_lop)}" class="class-folder-item p-2.5 rounded-lg border cursor-pointer transition ${
        active ? "bg-blue-50 border-[#1e3a5f]" : "border-slate-200 hover:bg-slate-50"
      }">
        <div class="flex items-center justify-between gap-1">
          <span class="font-semibold text-xs text-slate-900 truncate" title="${esc(c.ten_lop)}">${esc(c.ten_lop)}</span>
          <div class="flex items-center gap-1 shrink-0">
            <span class="px-1.5 py-0.5 text-[11px] rounded bg-slate-100 text-slate-700 font-semibold">${c.student_count || 0}</span>
            <button type="button" data-del-class="${c.id}" data-class-name="${esc(c.ten_lop)}" class="px-1 py-0.5 text-[10px] rounded text-red-600 hover:bg-red-50" title="Xóa tập hồ sơ lớp">Xóa</button>
          </div>
        </div>
        <div class="text-[11px] text-slate-500 mt-0.5 flex items-center justify-between gap-1">
          <span>${avgTxt}</span>
          ${c.attention_count ? `<span class="text-red-700 font-medium">${c.attention_count} chú ý</span>` : ""}
        </div>
      </div>`;
  });

  if (unassigned > 0) {
    const activeUn = state.selectedClassFilter === "__unassigned__";
    html += `
      <div data-class-filter="__unassigned__" class="class-folder-item p-2.5 rounded-lg border cursor-pointer transition ${
        activeUn ? "bg-amber-50 border-amber-500" : "border-slate-200 hover:bg-slate-50"
      }">
        <div class="flex items-center justify-between gap-1">
          <span class="font-medium text-xs text-amber-900">Chưa phân lớp</span>
          <span class="px-1.5 py-0.5 text-[11px] rounded bg-amber-100 text-amber-900 font-semibold">${unassigned}</span>
        </div>
      </div>`;
  }

  container.innerHTML = html;
  container.querySelectorAll(".class-folder-item").forEach((el) => {
    el.addEventListener("click", () => {
      state.selectedClassFilter = el.dataset.classFilter || "__all__";
      state.selectedStudentMsvs.clear();
      renderClassFolders();
      loadStudents();
    });
  });
  container.querySelectorAll("[data-del-class]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const cid = Number(btn.dataset.delClass);
      const cname = btn.dataset.className || "";
      if (!confirm(`Xóa tập hồ sơ lớp "${cname}"?\nCác sinh viên trong lớp này sẽ được chuyển về mục "Chưa phân lớp" (không mất dữ liệu bài nộp).`)) return;
      try {
        await api(`/api/classes/${cid}`, { method: "DELETE" });
        if (state.selectedClassFilter === cname) state.selectedClassFilter = "__all__";
        showToast(`Đã xóa tập hồ sơ lớp ${cname}.`, "success");
        await loadStudentTab();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

async function loadClasses() {
  try {
    const data = await api("/api/classes");
    state.studentClasses = data.classes || [];
    state.classSummary = {
      total_students: data.total_students || 0,
      unassigned_count: data.unassigned_count || 0,
    };
    syncClassDatalistAndSelects();
    renderClassFolders();
  } catch (_) {}
}

function updateBulkClassBar() {
  const bar = $("bulk-class-bar");
  if (!bar) return;
  const cnt = state.selectedStudentMsvs.size;
  bar.classList.toggle("hidden", cnt === 0);
  if ($("bulk-selected-count")) {
    $("bulk-selected-count").textContent = `Đã chọn ${cnt} SV`;
  }
}

async function loadStudentTab() {
  await loadClasses();
  await loadStudents();
}

async function loadStudents() {
  const q = encodeURIComponent($("student-search").value.trim());
  const att = $("student-attention-filter").checked ? "true" : "false";
  const lop = encodeURIComponent(state.selectedClassFilter || "__all__");
  state.students = await api(`/api/students?q=${q}&attention_only=${att}&lop_hoc=${lop}`);

  const titleEl = $("students-folder-title");
  const subEl = $("students-folder-subtitle");
  if (titleEl && subEl) {
    if (state.selectedClassFilter === "__all__") {
      titleEl.textContent = "Tất cả sinh viên";
    } else if (state.selectedClassFilter === "__unassigned__") {
      titleEl.textContent = "Sinh viên chưa phân lớp";
    } else {
      titleEl.textContent = `Lớp: ${state.selectedClassFilter}`;
    }
    subEl.textContent = `${state.students.length} sinh viên trong tập hồ sơ này`;
  }

  const tbody = $("students-tbody");
  if ($("st-select-all")) $("st-select-all").checked = false;
  updateBulkClassBar();

  if (!state.students.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="px-3 py-6 text-center text-slate-400">Không có hồ sơ sinh viên phù hợp trong tập này.</td></tr>`;
    return;
  }
  tbody.innerHTML = state.students
    .map((st) => {
      const checked = state.selectedStudentMsvs.has(st.msv) ? "checked" : "";
      const clsBadge = st.lop_hoc
        ? `<div class="text-[10px] text-[#1e3a5f] font-medium mt-0.5">${esc(st.lop_hoc)}</div>`
        : `<div class="text-[10px] text-slate-400 mt-0.5">Chưa phân lớp</div>`;
      return `
      <tr data-msv="${esc(st.msv)}" class="student-row cursor-pointer hover:bg-slate-50 ${
        st.msv === state.selectedStudentMsv ? "bg-blue-50" : ""
      }">
        <td class="px-2 py-2"><input type="checkbox" class="st-cb rounded border-slate-300" value="${esc(st.msv)}" ${checked} /></td>
        <td class="px-2 py-2 font-mono">${esc(st.msv)}</td>
        <td class="px-2 py-2">
          <div class="font-medium text-slate-900">${esc(st.ho_ten || "(Chưa rõ)")}</div>
          ${clsBadge}
        </td>
        <td class="px-2 py-2">${st.submission_count || 0}</td>
        <td class="px-2 py-2">${st.avg_score !== null && st.avg_score !== undefined ? Number(st.avg_score).toFixed(2) : "-"}</td>
        <td class="px-2 py-2">${
          st.muc_do_chu_y === "can_theo_doi_ky"
            ? `<span class="px-1.5 py-0.5 rounded bg-red-100 text-red-800 font-semibold">Cần theo dõi</span>`
            : `<span class="text-slate-500">Bình thường</span>`
        }</td>
      </tr>`;
    })
    .join("");
  tbody.querySelectorAll(".st-cb").forEach((cb) => {
    cb.addEventListener("click", (e) => e.stopPropagation());
    cb.addEventListener("change", () => {
      if (cb.checked) state.selectedStudentMsvs.add(cb.value);
      else state.selectedStudentMsvs.delete(cb.value);
      updateBulkClassBar();
    });
  });
  tbody.querySelectorAll(".student-row").forEach((tr) => {
    tr.addEventListener("click", () => selectStudentDetail(tr.dataset.msv));
  });
}

async function selectStudentDetail(msv) {
  state.selectedStudentMsv = msv;
  const data = await api(`/api/students/${encodeURIComponent(msv)}`);
  const st = data.student;
  $("student-detail-empty").classList.add("hidden");
  $("student-detail-panel").classList.remove("hidden");
  $("st-det-name").textContent = `${st.ho_ten || "(Chưa rõ)"} (${st.msv})`;
  $("st-det-meta").textContent = `Chuyên ngành: ${st.chuyen_nganh || "-"} | DOB: ${st.dob || "-"}`;
  if ($("st-det-class")) $("st-det-class").value = st.lop_hoc || "";
  $("st-det-attention").value = st.muc_do_chu_y || "binh_thuong";
  $("st-det-note").value = st.ghi_chu_giang_vien || "";
  const subs = data.submissions || [];
  $("st-det-history").innerHTML = subs.length
    ? subs
        .map(
          (s) => `
          <div class="p-2.5 rounded-lg border border-slate-200 bg-slate-50 text-xs">
            <div class="flex justify-between font-semibold">
              <span>${esc(s.assignment_title)}</span>
              <span>Điểm: ${s.diem_so ?? "-"}</span>
            </div>
            <div class="text-slate-600 mt-0.5">
              TB câu: ${s.avg_sentence_len} từ | Burstiness SD: ${s.burstiness_std} | AI: ${esc(s.ai_risk_level)}
              ${s.anomaly_flag ? `<span class="text-red-700 font-semibold"> (Nhảy vọt)</span>` : ""}
            </div>
          </div>`
        )
        .join("")
    : `<p class="text-xs text-slate-400">Chưa có bài nộp nào.</p>`;
}

if ($("btn-toggle-new-class")) {
  $("btn-toggle-new-class").addEventListener("click", () => {
    $("new-class-form").classList.toggle("hidden");
    if (!$("new-class-form").classList.contains("hidden")) $("new-class-name").focus();
  });
}
if ($("btn-cancel-new-class")) {
  $("btn-cancel-new-class").addEventListener("click", () => $("new-class-form").classList.add("hidden"));
}
if ($("new-class-form")) {
  $("new-class-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const ten_lop = $("new-class-name").value.trim();
    const mo_ta = $("new-class-desc").value.trim();
    if (!ten_lop) return;
    try {
      await api("/api/classes", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ten_lop, mo_ta }),
      });
      $("new-class-form").reset();
      $("new-class-form").classList.add("hidden");
      state.selectedClassFilter = ten_lop;
      showToast(`Đã tạo tập hồ sơ lớp "${ten_lop}".`, "success");
      await loadStudentTab();
    } catch (err) {
      showToast(err.message, "error");
    }
  });
}
if ($("st-select-all")) {
  $("st-select-all").addEventListener("change", () => {
    const checked = $("st-select-all").checked;
    document.querySelectorAll(".st-cb").forEach((cb) => {
      cb.checked = checked;
      if (checked) state.selectedStudentMsvs.add(cb.value);
      else state.selectedStudentMsvs.delete(cb.value);
    });
    updateBulkClassBar();
  });
}
if ($("btn-bulk-assign-class")) {
  $("btn-bulk-assign-class").addEventListener("click", async () => {
    const msvs = Array.from(state.selectedStudentMsvs);
    if (!msvs.length) return;
    const targetClass = $("bulk-class-select").value;
    try {
      const res = await api("/api/students/bulk-assign-class", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ msvs, lop_hoc: targetClass }),
      });
      state.selectedStudentMsvs.clear();
      showToast(`Đã chuyển ${res.updated_count || 0} sinh viên vào ${targetClass || "Chưa phân lớp"}.`, "success");
      await loadStudentTab();
    } catch (err) {
      showToast(err.message, "error");
    }
  });
}

$("student-search").addEventListener("input", loadStudents);
$("student-attention-filter").addEventListener("change", loadStudents);
if ($("btn-resync-students")) {
  $("btn-resync-students").addEventListener("click", async () => {
    try {
      showToast("Đang quét lại tên, MSV & phân lớp từ bài nộp...");
      const res = await api("/api/students/resync-metadata", { method: "POST" });
      await loadStudentTab();
      showToast(`Đã chuẩn hóa ${res.updated_submissions || 0} bài nộp và ${res.updated_students || 0} hồ sơ SV.`, "success");
    } catch (err) {
      showToast("Lỗi quét lại tên SV: " + err.message, "error");
    }
  });
}
$("btn-save-student-profile").addEventListener("click", async () => {
  if (!state.selectedStudentMsv) return;
  await api(`/api/students/${encodeURIComponent(state.selectedStudentMsv)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      lop_hoc: $("st-det-class") ? $("st-det-class").value.trim() : "",
      muc_do_chu_y: $("st-det-attention").value,
      ghi_chu_giang_vien: $("st-det-note").value,
    }),
  });
  showToast("Đã cập nhật hồ sơ sinh viên.", "success");
  await loadStudentTab();
  await selectStudentDetail(state.selectedStudentMsv);
});

// ---------------- Samples Tab ----------------

async function loadSamples() {
  const list = await api("/api/samples");
  const container = $("samples-list");
  if (!list.length) {
    container.innerHTML = `<p class="text-xs text-slate-400 py-4 text-center">Kho bài mẫu đang trống.</p>`;
    return;
  }
  container.innerHTML = list
    .map(
      (s) => `
      <div class="p-3 rounded-lg border border-slate-200 space-y-1.5">
        <div class="flex items-center justify-between">
          <strong class="text-sm text-slate-900">${esc(s.tieu_de)}</strong>
          <span class="px-2 py-0.5 text-xs font-semibold rounded bg-blue-50 text-blue-800">${
            s.cap_hoc === "cao_hoc" ? "Cao học" : "Cử nhân"
          } &bull; ${s.diem_so} điểm</span>
        </div>
        <p class="text-xs text-slate-600">${esc(s.noi_dung.slice(0, 260))}...</p>
        ${s.nhan_xet_cua_giang_vien ? `<p class="text-xs text-emerald-800 bg-emerald-50 p-2 rounded">Nhận xét GV: ${esc(s.nhan_xet_cua_giang_vien)}</p>` : ""}
      </div>`
    )
    .join("");
}

$("sample-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const file = $("smp-file").files[0];
  try {
    if (file) {
      const fd = new FormData();
      fd.append("tieu_de", $("smp-title").value.trim());
      fd.append("cap_hoc", $("smp-level").value);
      fd.append("diem_so", $("smp-score").value);
      fd.append("nhan_xet_cua_giang_vien", $("smp-comment").value);
      fd.append("file", file);
      await api("/api/samples/upload", { method: "POST", body: fd });
    } else {
      const noiDung = $("smp-content").value.trim();
      if (!noiDung) {
        showToast("Hãy tải file hoặc dán nội dung bài mẫu.", "error");
        return;
      }
      await api("/api/samples", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          tieu_de: $("smp-title").value.trim(),
          cap_hoc: $("smp-level").value,
          diem_so: Number($("smp-score").value),
          noi_dung: noiDung,
          nhan_xet_cua_giang_vien: $("smp-comment").value,
        }),
      });
    }
    $("sample-form").reset();
    showToast("Đã thêm bài mẫu.", "success");
    await loadSamples();
    await loadSamplesPicker();
  } catch (err) {
    showToast(err.message, "error");
  }
});

// ---------------- Instructor Memory Tab ----------------

async function loadMemoryRules() {
  const rules = await api("/api/memory");
  const container = $("memory-list");
  const labels = { cham_diem: "Chấm điểm", check_ai: "Check AI", trich_dan: "Trích dẫn", chung: "Chung" };
  container.innerHTML = rules
    .map(
      (r) => `
      <div class="p-3 rounded-lg border ${r.is_active ? "border-slate-200 bg-white" : "border-slate-200 bg-slate-100 opacity-70"} flex items-start justify-between gap-3">
        <div class="space-y-1">
          <span class="px-2 py-0.5 text-[10px] font-semibold rounded bg-slate-100 text-slate-700">${labels[r.nhom] || esc(r.nhom)}</span>
          <p class="text-sm text-slate-800">${esc(r.noi_dung)}</p>
        </div>
        <button data-toggle-mem="${r.id}" class="px-2.5 py-1 text-xs font-medium rounded border shrink-0 ${
          r.is_active ? "bg-emerald-50 border-emerald-300 text-emerald-800" : "bg-white border-slate-300 text-slate-600"
        }">${r.is_active ? "Đang bật" : "Đang tắt"}</button>
      </div>`
    )
    .join("");
  container.querySelectorAll("[data-toggle-mem]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/memory/${btn.dataset.toggleMem}/toggle`, { method: "PATCH" });
      await loadMemoryRules();
    });
  });
}

$("memory-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/memory", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        nhom: $("mem-group").value,
        noi_dung: $("mem-content").value.trim(),
      }),
    });
    $("mem-content").value = "";
    showToast("Đã thêm quy tắc mới cho Nestor.", "success");
    await loadMemoryRules();
  } catch (err) {
    showToast(err.message, "error");
  }
});

// ---------------- Settings Tab ----------------

async function loadSettings() {
  const s = await api("/api/settings");
  state.geminiPresets = s.gemini_presets || state.geminiPresets;
  $("set-brain-mode").value = s.brain_mode || "auto_online_first";
  $("set-gemini-key-status").textContent = s.has_gemini_key ? `(Đã lưu: ${s.gemini_key_masked})` : "(Chưa có)";
  $("set-gemini-key").value = "";
  $("set-gemini-default").value = s.gemini_default_model;
  $("set-gemini-strong").value = s.gemini_strong_model;
  populateGeminiSelect($("set-gemini-default-select"), s.gemini_default_model, state.geminiPresets);
  populateGeminiSelect($("set-gemini-strong-select"), s.gemini_strong_model, state.geminiPresets);

  $("set-openai-url").value = s.openai_base_url;
  $("set-openai-key-status").textContent = s.has_openai_key ? `(Đã lưu: ${s.openai_key_masked})` : "(Chưa có)";
  $("set-openai-key").value = "";
  $("set-openai-model").value = s.openai_model;
  $("set-openai-strong").value = s.openai_strong_model;

  $("set-web-grounding").checked = Boolean(s.enable_web_grounding);
  $("set-strong-cao-hoc").checked = Boolean(s.use_strong_for_cao_hoc);
  $("set-strong-high-risk").checked = Boolean(s.use_strong_for_high_risk);
  $("set-scale").value = s.default_scale;
  $("set-rounding").value = s.default_rounding;
  $("set-concurrency").value = s.max_concurrency;
}

$("settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const payload = {
    brain_mode: $("set-brain-mode").value,
    gemini_default_model: $("set-gemini-default").value.trim(),
    gemini_strong_model: $("set-gemini-strong").value.trim(),
    openai_base_url: $("set-openai-url").value.trim(),
    openai_model: $("set-openai-model").value.trim(),
    openai_strong_model: $("set-openai-strong").value.trim(),
    enable_web_grounding: $("set-web-grounding").checked,
    use_strong_for_cao_hoc: $("set-strong-cao-hoc").checked,
    use_strong_for_high_risk: $("set-strong-high-risk").checked,
    default_scale: Number($("set-scale").value),
    default_rounding: Number($("set-rounding").value),
    max_concurrency: Number($("set-concurrency").value),
  };
  if ($("set-gemini-key").value.trim()) payload.gemini_api_key = $("set-gemini-key").value.trim();
  if ($("set-openai-key").value.trim()) payload.openai_api_key = $("set-openai-key").value.trim();

  try {
    await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    showToast("Đã lưu cấu hình Bộ Não Nestor.", "success");
    await loadSettings();
    await refreshBrainStatus();
  } catch (err) {
    showToast(err.message, "error");
  }
});

$("btn-test-brain").addEventListener("click", async () => {
  const box = $("settings-test-result");
  box.className = "text-xs p-3 rounded-lg bg-slate-100 text-slate-700";
  box.textContent = "Đang kiểm tra kết nối bộ não...";
  box.classList.remove("hidden");
  try {
    const mode = $("set-brain-mode").value;
    const res = await api("/api/brain/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        brain_mode: mode === "auto_online_first" ? null : mode,
        gemini_api_key: $("set-gemini-key").value.trim() || null,
        gemini_model: $("set-gemini-default").value.trim() || null,
        openai_base_url: $("set-openai-url").value.trim() || null,
        openai_api_key: $("set-openai-key").value.trim() || null,
        openai_model: $("set-openai-model").value.trim() || null,
      }),
    });
    box.className = "text-xs p-3 rounded-lg " + (res.ok ? "bg-emerald-50 text-emerald-800 border border-emerald-200" : "bg-red-50 text-red-800 border border-red-200");
    box.textContent = res.message;
  } catch (err) {
    box.className = "text-xs p-3 rounded-lg bg-red-50 text-red-800 border border-red-200";
    box.textContent = err.message;
  }
});

$("set-gemini-default-select").addEventListener("change", () => {
  const v = $("set-gemini-default-select").value;
  if (v !== "__custom__") $("set-gemini-default").value = v;
});
$("set-gemini-strong-select").addEventListener("change", () => {
  const v = $("set-gemini-strong-select").value;
  if (v !== "__custom__") $("set-gemini-strong").value = v;
});
$("set-gemini-default").addEventListener("input", () => {
  const v = $("set-gemini-default").value.trim();
  const hasOpt = Array.from($("set-gemini-default-select").options).some((o) => o.value === v);
  $("set-gemini-default-select").value = hasOpt ? v : "__custom__";
});
$("set-gemini-strong").addEventListener("input", () => {
  const v = $("set-gemini-strong").value.trim();
  const hasOpt = Array.from($("set-gemini-strong-select").options).some((o) => o.value === v);
  $("set-gemini-strong-select").value = hasOpt ? v : "__custom__";
});

$("btn-fetch-gemini-models").addEventListener("click", async () => {
  const statusEl = $("gemini-models-status");
  statusEl.textContent = "Đang tải...";
  try {
    const res = await api("/api/brain/gemini-models", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ gemini_api_key: $("set-gemini-key").value.trim() || null }),
    });
    statusEl.textContent = res.message || "";
    if (res.ok && res.models?.length) {
      $("gemini-models-list").innerHTML = res.models.map((m) => `<option value="${esc(m)}"></option>`).join("");
      populateGeminiSelect($("set-gemini-default-select"), $("set-gemini-default").value.trim(), state.geminiPresets, res.models);
      populateGeminiSelect($("set-gemini-strong-select"), $("set-gemini-strong").value.trim(), state.geminiPresets, res.models);
      showToast(res.message, "success");
    } else {
      showToast(res.message || "Không lấy được danh sách model.", "error");
    }
  } catch (err) {
    statusEl.textContent = err.message;
    showToast(err.message, "error");
  }
});

const OPENAI_COMPAT_PRESETS = {
  openrouter: {
    label: "OpenRouter (Free Router)",
    url: "https://openrouter.ai/api/v1",
    model: "openrouter/free",
    strong: "openrouter/free",
  },
  mistral: {
    label: "Mistral AI",
    url: "https://api.mistral.ai/v1",
    model: "mistral-small-latest",
    strong: "mistral-medium-latest",
  },
  groq: {
    label: "Groq LPU",
    url: "https://api.groq.com/openai/v1",
    model: "qwen/qwen3-32b",
    strong: "openai/gpt-oss-120b",
  },
  openai: {
    label: "OpenAI",
    url: "https://api.openai.com/v1",
    model: "gpt-4o-mini",
    strong: "gpt-4o",
  },
};

document.querySelectorAll("[data-oa-preset]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const p = OPENAI_COMPAT_PRESETS[btn.dataset.oaPreset];
    if (!p) return;
    $("set-openai-url").value = p.url;
    $("set-openai-model").value = p.model;
    $("set-openai-strong").value = p.strong;
    showToast(`Đã điền sẵn ${p.label}. Hãy dán API Key rồi bấm Lưu cấu hình.`, "info");
  });
});

// ---------------- Boot ----------------

(async function init() {
  try {
    if (window.nestorBridge?.getConfig) {
      const cfg = await window.nestorBridge.getConfig();
      state.apiBase = cfg.apiBase || "";
      state.authToken = cfg.token || "";
    }
    await refreshBrainStatus();
    await loadClasses();
    await loadSamplesPicker([]);
    await loadAssignments();
  } catch (err) {
    showToast("Lỗi khởi tạo Nestor: " + err.message, "error");
  }
})();
