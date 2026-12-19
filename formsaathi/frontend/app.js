const API_BASE = "";
    let activeSessionId = sessionStorage.getItem("formsaathi_session_id") || null;

    // In-memory-only authentication & CSRF state (never persisted in localStorage/sessionStorage)
    const authState = {
      authenticated: false,
      userId: null,
      email: null,
      csrfToken: null,
      mode: "login",
      busy: false,
    };

    // Helper to supply headers including session identity and optional CSRF token
    function getRequestHeaders(extra = {}, includeCsrf = false) {
      const headers = { ...extra };
      if (activeSessionId) {
        headers["X-Session-ID"] = activeSessionId;
      }
      if (includeCsrf && authState.authenticated && authState.csrfToken) {
        headers["X-CSRF-Token"] = authState.csrfToken;
      }
      return headers;
    }

    function clearInMemoryAuth() {
      authState.authenticated = false;
      authState.userId = null;
      authState.email = null;
      authState.csrfToken = null;
    }

    function updateAuthUI() {
      const openBtn = document.getElementById("open-auth-btn");
      const logoutBtn = document.getElementById("logout-btn");
      const userPill = document.getElementById("auth-user-pill");
      const userEmail = document.getElementById("auth-user-email");
      if (authState.authenticated && authState.email) {
        if (openBtn) openBtn.classList.add("fs-hidden");
        if (logoutBtn) logoutBtn.classList.remove("fs-hidden");
        if (userPill) userPill.classList.remove("fs-hidden");
        if (userEmail) userEmail.textContent = authState.email;
      } else {
        if (openBtn) openBtn.classList.remove("fs-hidden");
        if (logoutBtn) logoutBtn.classList.add("fs-hidden");
        if (userPill) userPill.classList.add("fs-hidden");
        if (userEmail) userEmail.textContent = "";
      }
    }

    function setAuthFeedback(message, kind = "error") {
      const box = document.getElementById("auth-feedback");
      if (!box) return;
      if (!message) {
        box.textContent = "";
        box.className = "fs-auth-feedback fs-hidden";
        return;
      }
      box.textContent = message;
      box.className = `fs-auth-feedback ${kind}`;
    }

    function openAuthModal(mode = "login", notice = "") {
      const modal = document.getElementById("auth-modal");
      if (!modal) return;
      setAuthMode(mode);
      setAuthFeedback(notice, notice ? "error" : "info");
      modal.classList.remove("fs-hidden");
      const emailEl = document.getElementById("auth-email");
      if (emailEl) emailEl.focus();
    }

    function closeAuthModal() {
      const modal = document.getElementById("auth-modal");
      if (modal) modal.classList.add("fs-hidden");
      setAuthFeedback("");
    }

    function setAuthMode(mode) {
      authState.mode = mode === "register" ? "register" : "login";
      const tabLogin = document.getElementById("auth-tab-login");
      const tabReg = document.getElementById("auth-tab-register");
      const confirmGrp = document.getElementById("auth-confirm-group");
      const submitBtn = document.getElementById("auth-submit-btn");
      const pwInput = document.getElementById("auth-password");
      if (authState.mode === "register") {
        if (tabLogin) { tabLogin.classList.remove("active"); tabLogin.setAttribute("aria-selected", "false"); }
        if (tabReg) { tabReg.classList.add("active"); tabReg.setAttribute("aria-selected", "true"); }
        if (confirmGrp) confirmGrp.classList.remove("fs-hidden");
        if (submitBtn) submitBtn.textContent = "Create Account";
        if (pwInput) pwInput.setAttribute("autocomplete", "new-password");
      } else {
        if (tabLogin) { tabLogin.classList.add("active"); tabLogin.setAttribute("aria-selected", "true"); }
        if (tabReg) { tabReg.classList.remove("active"); tabReg.setAttribute("aria-selected", "false"); }
        if (confirmGrp) confirmGrp.classList.add("fs-hidden");
        if (submitBtn) submitBtn.textContent = "Sign In";
        if (pwInput) pwInput.setAttribute("autocomplete", "current-password");
      }
      setAuthFeedback("");
    }

    function handleAuthExpired() {
      clearInMemoryAuth();
      activeSessionId = null;
      sessionStorage.removeItem("formsaathi_session_id");
      updateAuthUI();
      openAuthModal("login", "Your session has expired or been signed out. Please sign in again.");
    }

    async function apiFetch(url, options = {}) {
      const method = (options.method || "GET").toUpperCase();
      const isMutation = ["POST", "PUT", "PATCH", "DELETE"].includes(method);
      const headers = getRequestHeaders(options.headers || {}, isMutation);
      const res = await fetch(url, {
        ...options,
        method,
        headers,
        credentials: "include",
      });
      if (res.status === 401 && authState.authenticated && !url.includes("/api/auth/")) {
        handleAuthExpired();
      }
      return res;
    }

    async function safeParseJson(res) {
      try {
        return await res.json();
      } catch (_) {
        return {};
      }
    }

    function mapAuthErrorMessage(status, data, fallback) {
      if (status === 429) return "Too many attempts. Please wait a few minutes before trying again.";
      if (status === 503) return "Authentication service is temporarily unavailable. Please try again shortly.";
      if (status === 409) return data.detail || "Unable to complete registration with the provided details.";
      if (status === 401) return data.detail || "Invalid email or password.";
      if (status === 403) return data.detail || "Security verification failed. Please refresh and try again.";
      if (status === 400 || status === 422) return data.detail || fallback;
      return fallback;
    }

    // Capture session ID returned by cookie or header
    function trackSession(res, data) {
      const sid = res.headers.get("X-Session-ID") || (data && data.session_id);
      if (sid && sid !== activeSessionId) {
        activeSessionId = sid;
        sessionStorage.setItem("formsaathi_session_id", sid);
      }
      if (activeSessionId) {
        const badge = document.getElementById("session-badge");
        const display = document.getElementById("session-id-display");
        if (badge && display) {
          badge.style.display = "flex";
          display.textContent = activeSessionId.substring(0, 8) + "...";
        }
      }
    }

    // DOM Elements
    const chatMessages = document.getElementById('chat-messages');
    const chatInput = document.getElementById('chat-input');
    const sendBtn = document.getElementById('send-btn');
    const dropzone = document.getElementById('dropzone');
    const fileInput = document.getElementById('file-input');
    const previewContainer = document.getElementById('preview-container');
    const previewImg = document.getElementById('preview-img');
    const ocrLog = document.getElementById('ocr-log');
    const progressBar = document.getElementById('progress-bar');
    const statusBadge = document.getElementById('status-badge');
    const resetBtn = document.getElementById('reset-btn');
    const sampleMarksheetBtn = document.getElementById('sample-marksheet-btn');
    const pdfDownloadBtn = document.getElementById('pdf-download-btn');
    const pdfHeaderBtn = document.getElementById('pdf-header-btn');

    function escapeHTML(str) {
      if (str === null || str === undefined) return '';
      return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
    }

    function sanitizeUrl(url) {
      if (!url) return '#';
      try {
        const parsed = new URL(url, window.location.origin);
        if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
          return parsed.href;
        }
      } catch (_) {}
      return '#';
    }

    function formatBotMessage(text) {
      if (!text) return '';
      // 1. Sanitize raw HTML markup
      let safe = escapeHTML(text);
      // 2. Bold formatting: **text**
      safe = safe.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
      // 3. Bullet points
      safe = safe.replace(/^• (.*?)$/gm, '&bull; $1');
      // 4. Safe clickable hyperlinks with protocol verification
      safe = safe.replace(/\[(.*?)\]\((https?:\/\/[^\s\)]+)\)/g, (match, title, url) => {
        const cleanUrl = sanitizeUrl(url);
        return `<a href="${cleanUrl}" target="_blank" rel="noopener noreferrer" class="fs-d-1">${title}</a>`;
      });
      // 5. Line breaks
      safe = safe.replace(/\n/g, '<br/>');
      return safe;
    }

    function appendMessage(sender, content, isBot = false) {
      const msg = document.createElement('div');
      msg.className = `msg ${isBot ? 'msg-bot' : 'msg-user'}`;
      
      const senderEl = document.createElement('strong');
      senderEl.textContent = sender + ': ';
      msg.appendChild(senderEl);

      const contentSpan = document.createElement('span');
      if (isBot) {
        contentSpan.innerHTML = formatBotMessage(content);
      } else {
        contentSpan.textContent = content;
      }
      msg.appendChild(contentSpan);

      chatMessages.appendChild(msg);
      chatMessages.scrollTop = chatMessages.scrollHeight;
    }

    function renderProfile(profile, completionPct) {
      function setField(id, val, suffix = '') {
        const el = document.getElementById(id);
        if (val !== null && val !== undefined) {
          el.textContent = val + suffix;
          el.className = "field-val field-verified";
        } else {
          el.textContent = "None";
          el.className = "field-val field-null";
        }
      }

      const p = profile.personal || {};
      const a = profile.academic || {};
      const id = profile.identity || {};
      const ad = profile.address || {};

      setField('v-name', p.full_name);
      setField('v-father', p.father_name);
      setField('v-mother', p.mother_name);
      setField('v-dob', p.date_of_birth);
      setField('v-gender', p.gender);
      setField('v-category', p.category);
      setField('v-phone', p.phone);

      setField('v-roll', a.roll_number);
      setField('v-board', a.board_or_university);
      setField('v-year', a.passing_year);
      setField('v-pct', a.percentage, '%');

      let maskedAdh = id.aadhaar_number;
      if (maskedAdh && maskedAdh.length === 12) {
        maskedAdh = `XXXX-XXXX-${maskedAdh.slice(8)}`;
      }
      setField('v-aadhaar', maskedAdh);
      setField('v-pan', id.pan_number);
      setField('v-pin', ad.pincode);

      progressBar.style.width = `${completionPct}%`;

      if (completionPct >= 90) {
        statusBadge.textContent = "Complete & Verified (100%)";
        statusBadge.className = "badge-status badge-ready";
      } else {
        statusBadge.textContent = `Incomplete (${completionPct}%)`;
        statusBadge.className = "badge-status badge-incomplete";
      }
    }

    async function loadCurrentProfile() {
      try {
        const res = await fetch(`${API_BASE}/api/profile`, {
          headers: getRequestHeaders(),
          credentials: "include"
        });
        if (res.ok) {
          const data = await res.json();
          trackSession(res, data);
          renderProfile(data.profile, data.completion_percentage);
        }
      } catch (err) {
        console.error("Failed to load profile:", err);
      }
    }

    async function sendChat() {
      const text = chatInput.value.trim();
      if (!text) return;

      appendMessage("You", text, false);
      chatInput.value = "";

      const consentAI = document.getElementById('consent-external-ai')?.checked ?? false;

      try {
        const res = await fetch(`${API_BASE}/api/chat`, {
          method: "POST",
          headers: getRequestHeaders({
            "Content-Type": "application/json",
            "X-Consent-External-AI": consentAI ? "true" : "false"
          }),
          credentials: "include",
          body: JSON.stringify({ message: text, consent_external_ai: consentAI })
        });
        if (res.ok) {
          const data = await res.json();
          trackSession(res, data);
          appendMessage("Saathi", data.reply, true);
          renderProfile(data.profile, data.completion_percentage);
        } else {
          appendMessage("Saathi", "⚠️ Sorry, there was an error processing your message.", true);
        }
      } catch (err) {
        appendMessage("Saathi", "⚠️ Connection error to backend.", true);
      }
    }

    sendBtn.addEventListener('click', sendChat);
    chatInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') sendChat();
    });

    // Cloud AI Consent Toggle Listener
    const consentCheckbox = document.getElementById('consent-external-ai');
    const consentLabel = document.getElementById('consent-label');
    if (consentCheckbox && consentLabel) {
      consentCheckbox.addEventListener('change', () => {
        if (consentCheckbox.checked) {
          consentLabel.textContent = "Enabled (Cloud AI)";
          consentLabel.style.color = "#166534";
        } else {
          consentLabel.textContent = "Disabled (100% Local)";
          consentLabel.style.color = "#991b1b";
        }
      });
    }

    document.querySelectorAll('.chip').forEach(chip => {
      chip.addEventListener('click', () => {
        chatInput.value = chip.getAttribute('data-text');
        sendChat();
      });
    });

    // File Upload handling with keyboard accessibility (Enter/Space)
    dropzone.addEventListener('click', () => fileInput.click());
    dropzone.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        fileInput.click();
      }
    });
    fileInput.addEventListener('change', (e) => {
      if (e.target.files && e.target.files[0]) {
        uploadFile(e.target.files[0]);
      }
    });

    dropzone.addEventListener('dragover', (e) => { e.preventDefault(); dropzone.style.borderColor = "#2563eb"; });
    dropzone.addEventListener('dragleave', () => { dropzone.style.borderColor = "#cbd5e1"; });
    dropzone.addEventListener('drop', (e) => {
      e.preventDefault();
      dropzone.style.borderColor = "#cbd5e1";
      if (e.dataTransfer.files && e.dataTransfer.files[0]) {
        uploadFile(e.dataTransfer.files[0]);
      }
    });

    const pdfPreviewBadge = document.getElementById('pdf-preview-badge');
    const pdfNameDisplay = document.getElementById('pdf-name-display');
    const confidenceCard = document.getElementById('confidence-review-card');
    const overallConfBadge = document.getElementById('overall-conf-badge');
    const reviewAlertMsg = document.getElementById('review-alert-msg');

    async function uploadFile(file) {
      // 1. Client-side early size verification (10 MB limit)
      if (file.size > 10 * 1024 * 1024) {
        ocrLog.textContent = `❌ [Upload Rejected] File size (${(file.size / (1024 * 1024)).toFixed(2)} MB) exceeds the maximum allowed limit of 10 MB.`;
        return;
      }

      // 2. Client-side early extension verification (JPEG, PNG, PDF)
      const nameLower = file.name.toLowerCase();
      const isPdf = nameLower.endsWith(".pdf");
      const isImg = nameLower.endsWith(".jpg") || nameLower.endsWith(".jpeg") || nameLower.endsWith(".png");

      if (!isPdf && !isImg) {
        ocrLog.textContent = "❌ [Upload Rejected] Unsupported file type. Only .jpg, .jpeg, .png, and .pdf documents are permitted.";
        return;
      }

      previewContainer.style.display = "block";
      if (isPdf) {
        previewImg.style.display = "none";
        pdfPreviewBadge.style.display = "block";
        pdfNameDisplay.textContent = file.name;
        ocrLog.textContent = `[PDF Ingestion Verified] ${file.name} (${(file.size / 1024).toFixed(1)} KB)\nRasterizing pages with Google PDFium...\nApplying OpenCV preprocessing...\nRunning EasyOCR PyTorch extraction across pages...\nPlease wait...`;
      } else {
        pdfPreviewBadge.style.display = "none";
        previewImg.style.display = "block";
        previewImg.src = URL.createObjectURL(file);
        ocrLog.textContent = `[Image Ingestion Verified] ${file.name} (${(file.size / 1024).toFixed(1)} KB)\nApplying OpenCV preprocessing (CLAHE, Deskew, Noise Filter)...\nRunning EasyOCR PyTorch extraction...\nPlease wait...`;
      }

      const formData = new FormData();
      formData.append("file", file);

      try {
        const res = await fetch(`${API_BASE}/api/upload`, {
          method: "POST",
          headers: getRequestHeaders(),
          credentials: "include",
          body: formData
        });

        if (res.ok) {
          const data = await res.json();
          trackSession(res, data);

          const confPct = Math.round((data.overall_confidence || 0) * 100);
          const totalPages = data.total_pages || 1;
          const lowConfCount = data.low_confidence_count || 0;

          // Update Confidence Card
          if (confidenceCard && overallConfBadge && reviewAlertMsg) {
            confidenceCard.style.display = "block";
            overallConfBadge.textContent = `${confPct}% Confidence`;
            if (confPct >= 80 && lowConfCount === 0) {
              overallConfBadge.style.background = "#dcfce7";
              overallConfBadge.style.color = "#166534";
              reviewAlertMsg.textContent = `✅ High clarity verified across ${totalPages} page(s). All recognized segments are verified.`;
            } else {
              overallConfBadge.style.background = "#fef3c7";
              overallConfBadge.style.color = "#92400e";
              reviewAlertMsg.textContent = `⚠️ Manual review recommended: ${lowConfCount} text block(s) have uncertainty (< 60%). Please review mapped fields below.`;
            }
          }

          // Phase 3: Render Sections & Field Mappings
          if (data.sections) {
            renderSections(data.sections);
          }
          if (data.field_mappings) {
            renderFieldMappings(data.field_mappings);
          }

          ocrLog.textContent = `✅ [OpenCV + EasyOCR Complete]\n` +
            `Document: ${data.filename}\n` +
            `Pages Processed: ${totalPages}\n` +
            `Overall OCR Confidence: ${confPct}%\n` +
            `Lines Extracted: ${data.extracted_lines_count}\n` +
            (data.requires_manual_review ? `⚠️ Manual Review Required: ${lowConfCount} uncertain token(s)\n` : `Verification: High Accuracy\n`) +
            `\nSample Extracted Lines:\n` +
            (data.sample_lines || []).join("\n") +
            `\n\nVerified Fields Mapped:\n` + JSON.stringify(data.parsed_fields, null, 2);

          appendMessage("Saathi", data.assistant_message, true);
          renderProfile(data.profile, data.completion_percentage);
        } else {
          const errData = await res.json().catch(() => ({ detail: "Upload failed." }));
          ocrLog.textContent = `❌ [Upload Rejected - Status ${res.status}]\n${errData.detail || "Server validation error."}`;
        }
      } catch (err) {
        ocrLog.textContent = `❌ [Error] Network connection failed: ${err.message}`;
      }
    }

    // Phase 3 Section Rendering
    const sectionUnderstandingCard = document.getElementById("section-understanding-card");
    const sectionsCountBadge = document.getElementById("sections-count-badge");
    const sectionsList = document.getElementById("sections-list");

    function renderSections(sectionsData) {
      if (!sectionUnderstandingCard || !sectionsList) return;
      if (!sectionsData || !sectionsData.sections || sectionsData.sections.length === 0) {
        sectionUnderstandingCard.style.display = "none";
        return;
      }
      sectionUnderstandingCard.style.display = "block";
      sectionsCountBadge.textContent = `${sectionsData.total_sections} Section(s)`;
      sectionsList.innerHTML = "";

      sectionsData.sections.forEach(sec => {
        const item = document.createElement("div");
        item.className = "section-item-box";
        const pct = Math.round(sec.confidence * 100);
        item.innerHTML = `
          <div class="section-title-line">
            <span>${escapeHTML(sec.title_en)}</span>
            <span class="fs-d-2">${pct}%</span>
          </div>
          <div class="section-hindi-tag">${escapeHTML(sec.title_hi)} • (${escapeHTML(sec.matched_keywords ? sec.matched_keywords.slice(0, 3).join(", ") : "Structure")})</div>
        `;
        sectionsList.appendChild(item);
      });
    }

    // Phase 3 Field Mapping Review Rendering
    const fieldMappingCard = document.getElementById("field-mapping-card");
    const conflictsBadge = document.getElementById("conflicts-badge");
    const mappingsList = document.getElementById("mappings-list");

    function renderFieldMappings(mappings) {
      if (!fieldMappingCard || !mappingsList) return;
      if (!mappings || mappings.length === 0) {
        fieldMappingCard.style.display = "none";
        return;
      }
      fieldMappingCard.style.display = "block";
      const conflicts = mappings.filter(m => m.has_conflict);
      if (conflicts.length > 0) {
        conflictsBadge.textContent = `⚠️ ${conflicts.length} Conflict(s)`;
        conflictsBadge.style.background = "#fef3c7";
        conflictsBadge.style.color = "#92400e";
      } else {
        conflictsBadge.textContent = `✅ ${mappings.length} Mapped`;
        conflictsBadge.style.background = "#dcfce7";
        conflictsBadge.style.color = "#166534";
      }

      mappingsList.innerHTML = "";
      mappings.forEach(m => {
        const box = document.createElement("div");
        box.className = `mapping-item-box ${m.has_conflict ? "mapping-item-conflict" : (m.is_verified ? "mapping-item-verified" : "")}`;
        
        let statusBadge = `<span class="fs-d-3">Review</span>`;
        if (m.is_verified) {
          statusBadge = `<span class="fs-d-4">🔒 Verified</span>`;
        } else if (m.has_conflict) {
          statusBadge = `<span class="fs-d-5">⚠️ Conflict</span>`;
        }

        box.innerHTML = `
          <div class="fs-d-6">
            <strong class="fs-d-7">${escapeHTML(m.field_label)}</strong>
            ${statusBadge}
          </div>
          <div>Value: <code class="fs-d-8">${escapeHTML(m.extracted_value)}</code></div>
          <div class="fs-d-9">${escapeHTML(m.explanation)}</div>
        `;

        if (!m.is_verified) {
          const btn = document.createElement("button");
          btn.className = "mapping-action-btn";
          btn.textContent = m.has_conflict ? "Accept Document Value" : "Confirm & Protect";
          btn.onclick = () => confirmField(m.target_field, m.extracted_value);
          box.appendChild(btn);
        }

        mappingsList.appendChild(box);
      });
    }

    async function confirmField(targetField, confirmedValue) {
      try {
        const res = await fetch(`${API_BASE}/api/field-mappings/confirm`, {
          method: "POST",
          headers: getRequestHeaders({ "Content-Type": "application/json" }),
          credentials: "include",
          body: JSON.stringify({
            target_field: targetField,
            confirmed_value: confirmedValue,
            is_verified: true
          })
        });
        if (res.ok) {
          const data = await res.json();
          trackSession(res, data);
          renderProfile(data.profile, data.completion_percentage);
          // Refresh mappings
          refreshFieldMappings();
        }
      } catch (err) {
        console.error("Failed to confirm field mapping:", err);
      }
    }

    async function refreshFieldMappings() {
      try {
        const res = await fetch(`${API_BASE}/api/field-mappings`, {
          headers: getRequestHeaders(),
          credentials: "include"
        });
        if (res.ok) {
          const data = await res.json();
          renderFieldMappings(data.items);
        }
      } catch (err) {
        console.error("Failed to refresh field mappings:", err);
      }
    }

    // Sample Class 10 Marksheet Button
    sampleMarksheetBtn.addEventListener('click', async () => {
      ocrLog.textContent = "[EasyOCR] Loading sample marksheet from workspace (class10_marksheet.jpg)...";
      try {
        const res = await fetch("/class10_marksheet.jpg");
        const blob = await res.blob();
        const file = new File([blob], "class10_marksheet.jpg", { type: "image/jpeg" });
        uploadFile(file);
      } catch (err) {
        ocrLog.textContent = "Could not fetch local class10_marksheet.jpg directly.";
      }
    });

    // Reset Button
    resetBtn.addEventListener('click', async () => {
      if (!confirm("Are you sure you want to reset your applicant profile session?")) return;
      try {
        const res = await fetch(`${API_BASE}/api/reset`, {
          method: "POST",
          headers: getRequestHeaders(),
          credentials: "include"
        });
        if (res.ok) {
          const data = await res.json();
          trackSession(res, data);
          renderProfile(data.profile, 0);
          ocrLog.textContent = "Profile session reset. Awaiting document upload...";
          previewContainer.style.display = "none";
          appendMessage("Saathi", "Your session profile has been reset! Please upload your document or message me to start fresh.", true);
          loadReadinessHub();
        }
      } catch (err) {
        alert("Failed to reset profile session.");
      }
    });

    // =========================================================================
    // Phase 4 Milestone 4.4: Readiness Hub JavaScript Engine
    // =========================================================================
    const hubLangSelect = document.getElementById("hub-lang-select");
    const refreshHubBtn = document.getElementById("refresh-hub-btn");

    async function loadReadinessHub() {
      const lang = hubLangSelect ? hubLangSelect.value : "en";
      try {
        // 1. Missing Information & Readiness Metrics
        const resMissing = await fetch(`${API_BASE}/api/forms/missing-information?lang=${lang}`, {
          headers: getRequestHeaders(),
          credentials: "include"
        });
        if (resMissing.ok) {
          const dataMissing = await resMissing.json();
          renderMissingInformation(dataMissing.analysis);
        }

        // 2. Document Checklist
        const resDocs = await fetch(`${API_BASE}/api/forms/document-checklist?lang=${lang}`, {
          headers: getRequestHeaders(),
          credentials: "include"
        });
        if (resDocs.ok) {
          const dataDocs = await resDocs.json();
          renderDocumentChecklist(dataDocs.checklist);
        }

        // 3. Action Tasks
        const resTasks = await fetch(`${API_BASE}/api/forms/action-tasks?lang=${lang}`, {
          headers: getRequestHeaders(),
          credentials: "include"
        });
        if (resTasks.ok) {
          const dataTasks = await resTasks.json();
          renderActionTasks(dataTasks.tasks);
        }
      } catch (err) {
        console.warn("Readiness hub not active yet (no form uploaded).");
      }
    }

    function renderMissingInformation(analysis) {
      if (!analysis) return;
      document.getElementById("hub-total-fields").textContent = analysis.total_detected_fields || 0;
      document.getElementById("hub-completed-fields").textContent = analysis.completed_fields_count || 0;
      document.getElementById("hub-missing-fields").textContent = analysis.missing_fields_count || 0;
      document.getElementById("hub-unconfirmed-fields").textContent = analysis.unconfirmed_fields_count || 0;
      document.getElementById("hub-conflicts-count").textContent = analysis.conflicting_fields_count || 0;
      document.getElementById("hub-mandatory-incomplete").textContent = analysis.mandatory_incomplete_count || 0;
      document.getElementById("hub-readiness-score").textContent = analysis.readiness_status === "not_assessable"
        ? "Not Assessable"
        : `${analysis.readiness_percentage || 0}%`;
      
      const explEl = document.getElementById("hub-readiness-expl");
      if (explEl && analysis.readiness_explanation) {
        explEl.textContent = analysis.readiness_explanation;
      }

      const listEl = document.getElementById("hub-missing-list");
      const badgeEl = document.getElementById("hub-missing-badge");
      if (!listEl) return;

      const items = analysis.missing_items || [];
      if (badgeEl) badgeEl.textContent = `${items.length} Items`;

      if (items.length === 0) {
        listEl.innerHTML = `<div class="fs-d-10">✅ All form fields are complete with zero conflicts!</div>`;
        return;
      }

      listEl.innerHTML = "";
      items.forEach(it => {
        const card = document.createElement("div");
        card.className = "missing-item-card";
        
        let reqBadge = `<span class="badge-unknown">Verification Needed</span>`;
        if (it.requirement_classification === "explicitly_mandatory") {
          reqBadge = `<span class="badge-mandatory">Mandatory (*)</span>`;
        } else if (it.requirement_classification === "explicitly_optional") {
          reqBadge = `<span class="badge-optional">Optional</span>`;
        }

        card.innerHTML = `
          <div class="fs-d-11">
            <strong class="fs-d-12">${escapeHTML(it.label)}</strong>
            ${reqBadge}
          </div>
          <div class="fs-d-13">${escapeHTML(it.explanation)}</div>
          <div class="fs-d-14">➔ ${escapeHTML(it.recommended_action)}</div>
        `;
        const chkBtn = card.querySelector('.js-chk-upload-btn');
        if (chkBtn) {
          chkBtn.addEventListener('click', () => promptChecklistUpload(doc.checklist_id));
        }
        listEl.appendChild(card);
      });
    }

    function renderDocumentChecklist(checklist) {
      const listEl = document.getElementById("hub-docs-list");
      const badgeEl = document.getElementById("hub-docs-badge");
      if (!listEl) return;

      const items = checklist && checklist.items ? checklist.items : [];
      if (badgeEl) badgeEl.textContent = `${items.length} Docs`;

      if (items.length === 0) {
        listEl.innerHTML = `<div class="fs-d-15">No supporting documents required for this form.</div>`;
        return;
      }

      listEl.innerHTML = "";
      items.forEach(doc => {
        const card = document.createElement("div");
        card.className = "checklist-item-card";

        let statusClass = "badge-unknown";
        if (doc.verification_status === "verified") statusClass = "badge-low";
        else if (doc.verification_status === "uploaded" || doc.verification_status === "under_review") statusClass = "badge-medium";
        else if (doc.verification_status === "rejected" || doc.verification_status === "expired") statusClass = "badge-high";

        card.innerHTML = `
          <div class="fs-d-11">
            <strong class="fs-d-12">${escapeHTML(doc.document_name)}</strong>
            <span class="${statusClass} fs-d-16">${escapeHTML(doc.verification_status.replace('_', ' '))}</span>
          </div>
          <div class="fs-d-17">${escapeHTML(doc.reason)}</div>
          <div class="fs-d-18">
            <strong>Evidence:</strong> ${escapeHTML(doc.evidence_level)}
          </div>
          <div class="fs-d-19">
            <span class="fs-d-20">➔ ${escapeHTML(doc.applicant_action)}</span>
            <button type="button" class="mapping-action-btn js-chk-upload-btn fs-d-21">
              ${doc.uploaded_filename ? "Replace File" : "Mark Uploaded"}
            </button>
          </div>
        `;
        listEl.appendChild(card);
      });
    }

    async function promptChecklistUpload(chkId) {
      const fn = prompt("Enter the filename of the uploaded document (e.g., marksheet.pdf, caste_cert.jpg):", "my_document.pdf");
      if (!fn) return;
      try {
        const res = await fetch(`${API_BASE}/api/forms/document-checklist/update-status`, {
          method: "POST",
          headers: getRequestHeaders({ "Content-Type": "application/json" }),
          credentials: "include",
          body: JSON.stringify({
            checklist_id: chkId,
            status: "uploaded",
            uploaded_filename: fn.trim()
          })
        });
        if (res.ok) {
          loadReadinessHub();
        }
      } catch (err) {
        alert("Failed to update document status.");
      }
    }

    function renderActionTasks(tasks) {
      const listEl = document.getElementById("hub-tasks-list");
      const badgeEl = document.getElementById("hub-tasks-badge");
      if (!listEl) return;

      const taskList = tasks || [];
      const pending = taskList.filter(t => t.status !== "completed");
      if (badgeEl) badgeEl.textContent = `${pending.length} Pending`;

      if (taskList.length === 0) {
        listEl.innerHTML = `<div class="fs-d-10">✅ All applicant tasks completed!</div>`;
        return;
      }

      listEl.innerHTML = "";
      taskList.forEach(t => {
        const card = document.createElement("div");
        card.className = "task-item";
        if (t.status === "completed") {
          card.style.opacity = "0.6";
          card.style.background = "#f8fafc";
        }

        const priBadge = `<span class="badge-${t.priority} fs-d-22">${escapeHTML(t.priority)} Priority</span>`;

        card.innerHTML = `
          <div class="fs-d-11">
            <strong class="fs-d-12">${escapeHTML(t.title)}</strong>
            ${priBadge}
          </div>
          <div class="fs-d-13">${escapeHTML(t.explanation)}</div>
          <div class="fs-d-23">
            <span class="fs-d-24">➔ ${escapeHTML(t.suggested_action)}</span>
            <button type="button" class="mapping-action-btn js-task-toggle-btn fs-d-21">
              ${t.status === "completed" ? "↩ Reopen" : "✓ Mark Done"}
            </button>
          </div>
        `;
        const taskBtn = card.querySelector('.js-task-toggle-btn');
        if (taskBtn) {
          const nextSt = t.status === "completed" ? "pending" : "completed";
          taskBtn.addEventListener('click', () => toggleTaskCompletion(t.task_id, nextSt));
        }
        listEl.appendChild(card);
      });
    }

    async function toggleTaskCompletion(taskId, newStatus) {
      try {
        const res = await fetch(`${API_BASE}/api/forms/action-tasks/update-status`, {
          method: "POST",
          headers: getRequestHeaders({ "Content-Type": "application/json" }),
          credentials: "include",
          body: JSON.stringify({ task_id: taskId, status: newStatus })
        });
        if (res.ok) {
          loadReadinessHub();
        }
      } catch (err) {
        alert("Failed to update task status.");
      }
    }

    if (hubLangSelect) {
      hubLangSelect.addEventListener("change", loadReadinessHub);
    }
    if (refreshHubBtn) {
      refreshHubBtn.addEventListener("click", loadReadinessHub);
    }

    // =========================================================================
    // Phase 4 Milestone 4.5: Draft PDF Review & Generation Controller
    // =========================================================================
    const refreshDraftReviewBtn = document.getElementById("refresh-draft-review-btn");
    const generateDraftPdfBtn = document.getElementById("generate-draft-pdf-btn");
    const downloadDraftPdfBtn = document.getElementById("download-draft-pdf-btn");
    const draftConfirmCheckbox = document.getElementById("draft-confirm-checkbox");
    const draftPdfStatusText = document.getElementById("draft-pdf-status-text");
    const draftPdfResultBox = document.getElementById("draft-pdf-result-box");
    let lastGeneratedDraftMeta = null;
    let lastReviewedDraftHash = null;

    function invalidateDraftConfirmation() {
      if (draftConfirmCheckbox) draftConfirmCheckbox.checked = false;
      lastReviewedDraftHash = null;
    }

    async function loadDraftReviewScreen() {
      invalidateDraftConfirmation();
      const previewBox = document.getElementById("draft-original-preview-box");
      const previewBadge = document.getElementById("draft-preview-badge");
      const auditBox = document.getElementById("draft-review-audit-box");
      const summaryBadge = document.getElementById("draft-review-summary-badge");

      // 1. Load Original Form Preview (Session-isolated)
      if (previewBox) {
        try {
          const prevRes = await fetch(`${API_BASE}/api/forms/draft/original-preview`, {
            headers: getRequestHeaders(),
            credentials: "include"
          });
          if (prevRes.ok) {
            const cType = prevRes.headers.get("content-type") || "";
            const blob = await prevRes.blob();
            const blobUrl = URL.createObjectURL(blob);
            if (cType.includes("pdf")) {
              previewBox.innerHTML = `<iframe src="${blobUrl}" title="Original Form Preview" class="fs-d-25"></iframe>`;
            } else {
              previewBox.innerHTML = `<img src="${blobUrl}" alt="Original Form Preview" / class="fs-d-26">`;
            }
            if (previewBadge) previewBadge.textContent = "Loaded";
          } else {
            if (previewBadge) previewBadge.textContent = "Unavailable";
            previewBox.textContent = "Original form preview unavailable (no file uploaded or session reset).";
          }
        } catch (err) {
          if (previewBadge) previewBadge.textContent = "Unavailable";
        }
      }

      // 2. Load Draft Fields + Checklist Summary
      if (auditBox) {
        try {
          const [draftRes, chkRes] = await Promise.all([
            fetch(`${API_BASE}/api/forms/draft`, { headers: getRequestHeaders(), credentials: "include" }),
            fetch(`${API_BASE}/api/forms/document-checklist`, { headers: getRequestHeaders(), credentials: "include" })
          ]);
          if (draftRes.ok) {
            const dData = await draftRes.json();
            lastReviewedDraftHash = dData.draft_revision_hash || null;
            const draft = dData.draft || {};
            const fields = draft.fields || [];
            const confirmed = fields.filter(f => f.is_locked || (f.provenance && (f.provenance.is_profile_verified || f.provenance.source_type === "manual")));
            const conflicts = fields.filter(f => f.has_conflict || f.status === "conflict");
            const unconfirmed = fields.filter(f => f.suggested_value && !f.is_locked && (!f.provenance || !f.provenance.is_profile_verified));
            const missingMand = fields.filter(f => !f.final_value && f.is_required);

            if (summaryBadge) summaryBadge.textContent = `${confirmed.length}/${fields.length} Confirmed`;

            let checklistLine = "Checklist unavailable";
            if (chkRes.ok) {
              const cData = await chkRes.json();
              const chk = cData.checklist || {};
              checklistLine = `Uploaded: ${chk.uploaded_count || 0} / ${chk.total_documents_identified || 0} | Pending Action: ${chk.pending_action_count || 0}`;
            }

            let html = `
              <div class="fs-d-27">
                <div><strong>Confirmed / Verified:</strong> ${confirmed.length}</div>
                <div><strong>Unresolved Conflicts (Excluded):</strong> ${conflicts.length}</div>
                <div><strong>Unconfirmed AI Suggestions (Excluded):</strong> ${unconfirmed.length}</div>
                <div><strong>Missing Mandatory Fields:</strong> ${missingMand.length}</div>
                <div><strong>Document Checklist:</strong> ${escapeHTML(checklistLine)}</div>
              </div>
            `;
            fields.forEach(f => {
              const val = f.final_value ? escapeHTML(f.final_value) : "<em>(Empty / Excluded)</em>";
              const row = document.createElement("div");
              row.className = "fs-draft-row";

              const topLine = document.createElement("div");
              topLine.innerHTML = `<strong>${escapeHTML(f.label)}</strong>: ${val} <span class="fs-d-9">[${escapeHTML(f.status)}]</span>`;
              row.appendChild(topLine);

              const actionsBar = document.createElement("div");
              actionsBar.className = "fs-draft-actions";

              if (f.has_conflict || f.status === "conflict") {
                const btnSugg = document.createElement("button");
                btnSugg.className = "mapping-action-btn";
                btnSugg.classList.add("fs-btn-xs");
                btnSugg.textContent = `Accept Profile (${f.suggested_value || ""})`;
                btnSugg.addEventListener("click", () => updateDraftFieldAction(f.field_id, "accept_suggested", null));
                actionsBar.appendChild(btnSugg);

                const btnExist = document.createElement("button");
                btnExist.className = "mapping-action-btn";
                btnExist.classList.add("fs-btn-xs");
                btnExist.textContent = `Keep Existing (${f.existing_value || ""})`;
                btnExist.addEventListener("click", () => updateDraftFieldAction(f.field_id, "accept_existing", null));
                actionsBar.appendChild(btnExist);
              }

              if (!f.is_locked) {
                const btnInlineEdit = document.createElement("button");
                btnInlineEdit.className = "mapping-action-btn";
                btnInlineEdit.classList.add("fs-btn-xs");
                btnInlineEdit.textContent = "✎ Edit Value";
                btnInlineEdit.addEventListener("click", () => {
                  const newVal = prompt(`Enter new value for "${f.label}":`, f.final_value || f.suggested_value || "");
                  if (newVal !== null) {
                    updateDraftFieldAction(f.field_id, "update", newVal);
                  }
                });
                actionsBar.appendChild(btnInlineEdit);
              }

              if (actionsBar.childElementCount > 0) {
                row.appendChild(actionsBar);
              }
              auditBox.appendChild(row);
            });
            // Summary header prepended safely
            const summaryDiv = document.createElement("div");
            summaryDiv.innerHTML = html;
            auditBox.insertBefore(summaryDiv, auditBox.firstChild);
          }
        } catch (err) {
          auditBox.textContent = "Unable to load draft review summary.";
        }
      }
    }

    async function generateDraftPdf() {
      if (!draftConfirmCheckbox || !draftConfirmCheckbox.checked) {
        if (draftPdfStatusText) draftPdfStatusText.textContent = "Please check the applicant confirmation box first.";
        return;
      }
      if (!lastReviewedDraftHash) {
        if (draftPdfStatusText) draftPdfStatusText.textContent = "Please click 'Load Review' and confirm the reviewed fields first.";
        return;
      }
      if (draftPdfStatusText) draftPdfStatusText.textContent = "Generating watermarked Draft PDF...";
      if (downloadDraftPdfBtn) downloadDraftPdfBtn.style.display = "none";

      try {
        const lang = hubLangSelect ? hubLangSelect.value : "en";
        const res = await fetch(`${API_BASE}/api/forms/draft/generate`, {
          method: "POST",
          headers: getRequestHeaders({ "Content-Type": "application/json" }),
          credentials: "include",
          body: JSON.stringify({
            applicant_confirmed: true,
            confirmed_field_ids: [],
            expected_draft_hash: lastReviewedDraftHash,
            language: lang
          })
        });
        const data = await res.json();
        if (!res.ok) {
          if (draftPdfStatusText) draftPdfStatusText.textContent = `Error: ${data.detail || "Generation failed"}`;
          return;
        }
        lastGeneratedDraftMeta = data.metadata;
        if (draftPdfStatusText) draftPdfStatusText.textContent = "Draft PDF ready.";
        if (downloadDraftPdfBtn) downloadDraftPdfBtn.style.display = "inline-block";
        if (draftPdfResultBox) {
          draftPdfResultBox.style.display = "block";
          draftPdfResultBox.innerHTML = `
            <div><strong>Mode:</strong> ${escapeHTML(lastGeneratedDraftMeta.mode)} | <strong>Aligned with Original:</strong> ${lastGeneratedDraftMeta.is_aligned_with_original ? "Yes" : "No (Structured Fallback)"}</div>
            <div><strong>Reference:</strong> ${escapeHTML(lastGeneratedDraftMeta.reference_code)} | <strong>Pages:</strong> ${lastGeneratedDraftMeta.total_pages} | <strong>Placed Fields:</strong> ${lastGeneratedDraftMeta.placed_fields_count}</div>
            <div class="fs-d-28">${escapeHTML(lastGeneratedDraftMeta.alignment_note)}</div>
          `;
        }
      } catch (err) {
        if (draftPdfStatusText) draftPdfStatusText.textContent = "Network error while generating Draft PDF.";
      }
    }

    async function downloadGeneratedDraftPdf() {
      if (!lastGeneratedDraftMeta || !lastGeneratedDraftMeta.draft_id) return;
      try {
        const res = await fetch(`${API_BASE}/api/forms/draft/download/${encodeURIComponent(lastGeneratedDraftMeta.draft_id)}`, {
          headers: getRequestHeaders(),
          credentials: "include"
        });
        if (!res.ok) {
          alert("Unable to download draft PDF.");
          return;
        }
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = lastGeneratedDraftMeta.filename || "FormSaathi_Draft.pdf";
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
      } catch (err) {
        alert("Failed to download draft PDF.");
      }
    }

    if (refreshDraftReviewBtn) refreshDraftReviewBtn.addEventListener("click", loadDraftReviewScreen);
    if (generateDraftPdfBtn) generateDraftPdfBtn.addEventListener("click", generateDraftPdf);
    if (downloadDraftPdfBtn) downloadDraftPdfBtn.addEventListener("click", downloadGeneratedDraftPdf);

    // =========================================================================
    // Phase 4 Milestone 4.6: Form Assistant Upload, Guidance & Inline Edit JS
    // =========================================================================
    const formTemplateFileInput = document.getElementById("form-template-file");
    const analyzeFormBtn = document.getElementById("analyze-form-btn");
    const formAnalyzeStatus = document.getElementById("form-analyze-status");
    const guidanceLangSelect = document.getElementById("guidance-lang-select");
    const loadGuidanceBtn = document.getElementById("load-guidance-btn");
    const guidanceStepBody = document.getElementById("guidance-step-body");
    const guidanceControls = document.getElementById("guidance-controls");
    const guidanceEditInput = document.getElementById("guidance-edit-input");
    let currentGuidanceFieldId = null;

    async function analyzeUploadedFormTemplate() {
      if (!formTemplateFileInput || !formTemplateFileInput.files || !formTemplateFileInput.files[0]) {
        if (formAnalyzeStatus) formAnalyzeStatus.textContent = "Please choose a PDF/PNG/JPEG form first.";
        return;
      }
      if (formAnalyzeStatus) formAnalyzeStatus.textContent = "Analyzing form structure...";
      const fd = new FormData();
      fd.append("file", formTemplateFileInput.files[0]);

      try {
        const res = await fetch(`${API_BASE}/api/forms/analyze`, {
          method: "POST",
          headers: getRequestHeaders(),
          credentials: "include",
          body: fd
        });
        const data = await res.json();
        if (!res.ok) {
          if (formAnalyzeStatus) formAnalyzeStatus.textContent = `Error: ${data.detail || "Form analysis failed"}`;
          return;
        }
        if (data.session_id) {
          activeSessionId = data.session_id;
          sessionStorage.setItem("formsaathi_session_id", activeSessionId);
        }
        invalidateDraftConfirmation();
        const totalF = data.form ? data.form.total_fields_detected : 0;
        if (formAnalyzeStatus) formAnalyzeStatus.textContent = `Detected ${totalF} fields.`;
        await Promise.all([loadGuidanceStep(), loadReadinessHub(), loadDraftReviewScreen()]);
      } catch (err) {
        if (formAnalyzeStatus) formAnalyzeStatus.textContent = "Network error while analyzing form.";
      }
    }

    async function loadGuidanceStep() {
      if (!guidanceStepBody) return;
      const lang = guidanceLangSelect ? guidanceLangSelect.value : "en";
      if (hubLangSelect) hubLangSelect.value = lang;
      try {
        const res = await fetch(`${API_BASE}/api/forms/guidance/step/current?lang=${encodeURIComponent(lang)}`, {
          headers: getRequestHeaders(),
          credentials: "include"
        });
        if (!res.ok) {
          if (guidanceControls) guidanceControls.style.display = "none";
          return;
        }
        const data = await res.json();
        const step = data.step;
        if (!step) {
          guidanceStepBody.textContent = "All guidance steps reviewed.";
          if (guidanceControls) guidanceControls.style.display = "none";
          return;
        }
        currentGuidanceFieldId = step.field_id;
        if (guidanceControls) guidanceControls.style.display = "flex";
        if (guidanceEditInput) {
          guidanceEditInput.value = step.final_value || step.suggested_value || "";
        }

        const examplesHtml = (step.examples && step.examples.length)
          ? `<div class="fs-d-29"><strong>Examples (${escapeHTML(step.example_disclaimer || "EXAMPLE ONLY")}):</strong> ${step.examples.map(e => escapeHTML(e)).join(", ")}</div>`
          : "";

        guidanceStepBody.innerHTML = `
          <div class="fs-d-30">
            <strong class="fs-d-12">${escapeHTML(step.label)}</strong>
            <span class="fs-d-31">${escapeHTML(step.requirement_status)}</span>
            <span class="fs-d-32">Step ${step.step_index + 1} of ${step.total_steps}</span>
          </div>
          <div><strong>Meaning:</strong> ${escapeHTML(step.meaning)}</div>
          <div><strong>Purpose:</strong> ${escapeHTML(step.purpose)}</div>
          <div><strong>Expected Format:</strong> ${escapeHTML(step.expected_format)}</div>
          <div><strong>Suggested Value:</strong> ${step.suggested_value ? escapeHTML(step.suggested_value) : "<em>None</em>"}</div>
          ${examplesHtml}
        `;
      } catch (err) {
        if (guidanceControls) guidanceControls.style.display = "none";
      }
    }

    async function confirmGuidanceStep(action) {
      if (!currentGuidanceFieldId) return;
      const lang = guidanceLangSelect ? guidanceLangSelect.value : "en";
      const val = guidanceEditInput ? guidanceEditInput.value : null;
      try {
        const res = await fetch(`${API_BASE}/api/forms/guidance/confirm-step`, {
          method: "POST",
          headers: getRequestHeaders({ "Content-Type": "application/json" }),
          credentials: "include",
          body: JSON.stringify({
            field_id: currentGuidanceFieldId,
            action: action,
            value: action === "edit" ? val : null,
            language: lang
          })
        });
        if (res.ok) {
          invalidateDraftConfirmation();
          await Promise.all([loadGuidanceStep(), loadReadinessHub(), loadDraftReviewScreen()]);
        } else {
          const errData = await res.json();
          alert(errData.detail || "Guidance action failed.");
        }
      } catch (err) {
        alert("Failed to submit guidance step.");
      }
    }

    async function updateDraftFieldAction(fieldId, action, value) {
      try {
        const res = await fetch(`${API_BASE}/api/forms/draft/update-field`, {
          method: "POST",
          headers: getRequestHeaders({ "Content-Type": "application/json" }),
          credentials: "include",
          body: JSON.stringify({
            field_id: fieldId,
            action: action,
            value: value
          })
        });
        if (res.ok) {
          invalidateDraftConfirmation();
          await Promise.all([loadGuidanceStep(), loadReadinessHub(), loadDraftReviewScreen()]);
        } else {
          const errData = await res.json();
          alert(errData.detail || "Field update failed.");
        }
      } catch (err) {
        alert("Failed to update draft field.");
      }
    }

    if (analyzeFormBtn) analyzeFormBtn.addEventListener("click", analyzeUploadedFormTemplate);
    if (loadGuidanceBtn) loadGuidanceBtn.addEventListener("click", loadGuidanceStep);
    if (guidanceLangSelect) guidanceLangSelect.addEventListener("change", () => {
      loadGuidanceStep();
      loadReadinessHub();
    });
    const gAccept = document.getElementById("guidance-accept-btn");
    const gEdit = document.getElementById("guidance-edit-btn");
    const gSkip = document.getElementById("guidance-skip-btn");
    const gReject = document.getElementById("guidance-reject-btn");
    const gPrev = document.getElementById("guidance-prev-btn");
    const gNext = document.getElementById("guidance-next-btn");
    if (gAccept) gAccept.addEventListener("click", () => confirmGuidanceStep("accept"));
    if (gEdit) gEdit.addEventListener("click", () => confirmGuidanceStep("edit"));
    if (gSkip) gSkip.addEventListener("click", () => confirmGuidanceStep("skip"));
    if (gReject) gReject.addEventListener("click", () => confirmGuidanceStep("reject"));
    if (gPrev) gPrev.addEventListener("click", () => confirmGuidanceStep("previous"));
    if (gNext) gNext.addEventListener("click", () => confirmGuidanceStep("next"));

    // Initial check: restore auth state from HttpOnly cookie via /api/auth/me (CSRF in memory only)
    async function bootstrapAuthAndProfile() {
      try {
        const res = await fetch(`${API_BASE}/api/auth/me`, { credentials: "include" });
        if (res.ok) {
          const me = await safeParseJson(res);
          authState.authenticated = true;
          authState.userId = me.user_id || null;
          authState.email = me.email || null;
          authState.csrfToken = me.csrf_token || null;
        } else {
          clearInMemoryAuth();
        }
      } catch (_) {
        clearInMemoryAuth();
      }
      updateAuthUI();
      await loadCurrentProfile();
      refreshFieldMappings();
      loadReadinessHub();
    }

    async function handleAuthFormSubmit(e) {
      e.preventDefault();
      if (authState.busy) return;
      const emailEl = document.getElementById("auth-email");
      const pwEl = document.getElementById("auth-password");
      const confirmEl = document.getElementById("auth-confirm-password");
      const submitBtn = document.getElementById("auth-submit-btn");

      const email = (emailEl ? emailEl.value : "").trim();
      const password = pwEl ? pwEl.value : "";
      const confirmPw = confirmEl ? confirmEl.value : "";

      if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        setAuthFeedback("Please enter a valid email address.");
        return;
      }
      if (password.length < 8 || password.length > 128) {
        setAuthFeedback("Password must be between 8 and 128 characters.");
        return;
      }
      if (authState.mode === "register" && password !== confirmPw) {
        setAuthFeedback("Passwords do not match.");
        return;
      }

      authState.busy = true;
      if (submitBtn) submitBtn.disabled = true;
      setAuthFeedback(authState.mode === "register" ? "Creating account..." : "Signing in...", "info");

      try {
        if (authState.mode === "register") {
          const rReg = await fetch(`${API_BASE}/api/auth/register`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            credentials: "include",
            body: JSON.stringify({ email, password }),
          });
          const regData = await safeParseJson(rReg);
          if (!rReg.ok) {
            setAuthFeedback(mapAuthErrorMessage(rReg.status, regData, "Registration failed."));
            return;
          }
        }

        const rLog = await fetch(`${API_BASE}/api/auth/login`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify({ email, password }),
        });
        const logData = await safeParseJson(rLog);
        if (!rLog.ok) {
          setAuthFeedback(mapAuthErrorMessage(rLog.status, logData, "Sign in failed."));
          return;
        }

        authState.authenticated = true;
        authState.userId = (logData.user && logData.user.user_id) || null;
        authState.email = (logData.user && logData.user.email) || email;
        authState.csrfToken = logData.csrf_token || null;

        // Bind to server-minted owned session_id (never reuse prior anonymous session)
        if (logData.session_id) {
          activeSessionId = logData.session_id;
          sessionStorage.setItem("formsaathi_session_id", logData.session_id);
        }
        if (pwEl) pwEl.value = "";
        if (confirmEl) confirmEl.value = "";
        updateAuthUI();
        closeAuthModal();
        await loadCurrentProfile();
        refreshFieldMappings();
        loadReadinessHub();
      } catch (_) {
        setAuthFeedback("Network error while contacting authentication server.");
      } finally {
        authState.busy = false;
        if (submitBtn) submitBtn.disabled = false;
      }
    }

    async function handleLogout() {
      const logoutBtn = document.getElementById("logout-btn");
      if (logoutBtn) logoutBtn.disabled = true;
      try {
        const res = await apiFetch(`${API_BASE}/api/auth/logout`, { method: "POST" });
        if (!res.ok) {
          const data = await safeParseJson(res);
          openAuthModal("login", mapAuthErrorMessage(res.status, data, "Logout failed on server. Please try again."));
          return;
        }
        clearInMemoryAuth();
        activeSessionId = null;
        sessionStorage.removeItem("formsaathi_session_id");
        updateAuthUI();
        await loadCurrentProfile();
        refreshFieldMappings();
        loadReadinessHub();
      } catch (_) {
        openAuthModal("login", "Network error during logout. Server session may still be active.");
      } finally {
        if (logoutBtn) logoutBtn.disabled = false;
      }
    }

    function wireAuthControls() {
      const openBtn = document.getElementById("open-auth-btn");
      const closeBtn = document.getElementById("close-auth-btn");
      const tabLogin = document.getElementById("auth-tab-login");
      const tabReg = document.getElementById("auth-tab-register");
      const authForm = document.getElementById("auth-form");
      const logoutBtn = document.getElementById("logout-btn");
      const pwToggle = document.getElementById("auth-pw-toggle");
      const confirmToggle = document.getElementById("auth-confirm-toggle");

      if (openBtn) openBtn.addEventListener("click", () => openAuthModal("login"));
      if (closeBtn) closeBtn.addEventListener("click", closeAuthModal);
      if (tabLogin) tabLogin.addEventListener("click", () => setAuthMode("login"));
      if (tabReg) tabReg.addEventListener("click", () => setAuthMode("register"));
      if (authForm) authForm.addEventListener("submit", handleAuthFormSubmit);
      if (logoutBtn) logoutBtn.addEventListener("click", handleLogout);

      const bindPwToggle = (btn, inputId) => {
        if (!btn) return;
        btn.addEventListener("click", () => {
          const inp = document.getElementById(inputId);
          if (!inp) return;
          const isPw = inp.type === "password";
          inp.type = isPw ? "text" : "password";
          btn.textContent = isPw ? "Hide" : "Show";
          btn.setAttribute("aria-label", isPw ? "Hide password" : "Show password");
        });
      };
      bindPwToggle(pwToggle, "auth-password");
      bindPwToggle(confirmToggle, "auth-confirm-password");
    }

    wireAuthControls();
    bootstrapAuthAndProfile();
