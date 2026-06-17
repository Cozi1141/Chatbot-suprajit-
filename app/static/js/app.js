// SUPRABOT Frontend Logic

let currentMode = "Enterprise";
let currentDept = "All";
let currentFile = null;
let isReady = false;

// --- Status Polling ---
function pollStatus() {
    fetch("/api/status")
        .then(r => r.json())
        .then(data => {
            isReady = data.ready;
            const el = document.getElementById("statusIndicator");
            const text = document.getElementById("statusText");
            text.textContent = data.status;
            el.className = "status-indicator" + (data.ready ? " ready" : "");
            document.getElementById("sendBtn").disabled = !data.ready && currentMode === "Enterprise";

            if (!data.ready) {
                setTimeout(pollStatus, 2000);
            }
        })
        .catch(() => setTimeout(pollStatus, 3000));
}

// --- Mode Toggle ---
function toggleMode() {
    const btn = document.getElementById("modeBtn");
    if (currentMode === "Enterprise") {
        currentMode = "General";
        btn.innerHTML = '<i class="fas fa-globe"></i> General';
        btn.classList.add("general");
        document.getElementById("sendBtn").disabled = false;
    } else {
        currentMode = "Enterprise";
        btn.innerHTML = '<i class="fas fa-shield"></i> Enterprise';
        btn.classList.remove("general");
        document.getElementById("sendBtn").disabled = !isReady;
    }
    addSystemMessage(`Switched to ${currentMode} mode.`);
}

// --- Scope ---
function resetScope() {
    currentDept = "All";
    currentFile = null;
    document.getElementById("scopeText").textContent = "Scope: All Documents";
    document.getElementById("resetScopeBtn").style.display = "none";
    addSystemMessage("Scope reset to all documents.");
}

function setScope(dept, file) {
    currentDept = dept || "All";
    currentFile = file || null;
    const label = file ? file : `${dept} Department`;
    document.getElementById("scopeText").textContent = `Scope: ${label}`;
    document.getElementById("resetScopeBtn").style.display = "inline-block";
    addSystemMessage(`Scope locked to: ${label}`);
}

// --- Chat ---
function sendMessage() {
    const input = document.getElementById("userInput");
    const text = input.value.trim();
    if (!text || document.getElementById("sendBtn").disabled) return;

    input.value = "";
    input.style.height = "auto";
    hideWelcome();
    addMessage(text, "user");
    showLoading();

    fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            question: text,
            mode: currentMode,
            department: currentDept,
            file: currentFile,
        }),
    })
        .then(r => r.json())
        .then(data => {
            removeLoading();
            if (data.error) {
                addMessage("Error: " + data.error, "assistant");
                return;
            }
            addAssistantMessage(data);
        })
        .catch(err => {
            removeLoading();
            addMessage("Connection error. Please try again.", "assistant");
        });
}

function addMessage(text, role) {
    const container = document.getElementById("messages");
    const div = document.createElement("div");
    div.className = `message ${role}`;
    div.textContent = text;
    container.appendChild(div);
    scrollToBottom();
}

function addAssistantMessage(data) {
    const container = document.getElementById("messages");
    const div = document.createElement("div");
    div.className = "message assistant";

    // Main text
    const textEl = document.createElement("div");
    textEl.innerHTML = formatMarkdown(data.text || "");
    div.appendChild(textEl);

    // Image if present
    if (data.image) {
        const img = document.createElement("img");
        img.src = `/api/image?path=${encodeURIComponent(data.image)}`;
        img.alt = "Generated diagram";
        div.appendChild(img);
    }

    // Source buttons
    if (data.sources && data.sources.length > 0) {
        const sourcesDiv = document.createElement("div");
        sourcesDiv.className = "sources";
        data.sources.forEach(src => {
            const btn = document.createElement("span");
            btn.className = "source-btn";
            btn.innerHTML = `<i class="fas fa-file-pdf"></i> ${src}`;
            btn.onclick = () => setScope(null, src);
            sourcesDiv.appendChild(btn);
        });
        div.appendChild(sourcesDiv);
    }

    container.appendChild(div);
    scrollToBottom();
}

function addSystemMessage(text) {
    hideWelcome();
    const container = document.getElementById("messages");
    const div = document.createElement("div");
    div.className = "message system";
    div.textContent = text;
    container.appendChild(div);
    scrollToBottom();
}

function showLoading() {
    const container = document.getElementById("messages");
    const div = document.createElement("div");
    div.className = "loading-dots";
    div.id = "loadingIndicator";
    div.innerHTML = "<span></span><span></span><span></span>";
    container.appendChild(div);
    scrollToBottom();
}

function removeLoading() {
    const el = document.getElementById("loadingIndicator");
    if (el) el.remove();
}

function hideWelcome() {
    const el = document.getElementById("welcomeScreen");
    if (el) el.style.display = "none";
}

function scrollToBottom() {
    const area = document.getElementById("chatArea");
    area.scrollTop = area.scrollHeight;
}

function formatMarkdown(text) {
    return text
        .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
        .replace(/\*(.+?)\*/g, "<em>$1</em>")
        .replace(/\n/g, "<br>");
}

// --- Document Hub ---
function openDocHub() {
    document.getElementById("docModal").style.display = "flex";
    loadFiles();
}

function closeDocHub() {
    document.getElementById("docModal").style.display = "none";
}

function loadFiles() {
    const dept = document.getElementById("deptSelect").value;
    fetch(`/api/files?department=${dept}`)
        .then(r => r.json())
        .then(data => {
            const list = document.getElementById("fileList");
            list.innerHTML = "";
            if (data.files.length === 0) {
                list.innerHTML = '<div class="file-item">No documents yet.</div>';
                return;
            }
            data.files.forEach(file => {
                const item = document.createElement("div");
                item.className = "file-item";
                item.innerHTML = `
                    <span><i class="fas fa-file"></i> ${file}</span>
                    <button onclick="deleteFile('${dept}', '${file}')" title="Delete file"><i class="fas fa-trash"></i></button>
                `;
                list.appendChild(item);
            });
        });
}

function lockScope() {
    const dept = document.getElementById("deptSelect").value;
    setScope(dept, null);
    closeDocHub();
}

function deleteFile(dept, filename) {
    if (!confirm(`Delete ${filename}?`)) return;
    fetch("/api/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ department: dept, filename: filename }),
    })
        .then(r => r.json())
        .then(data => {
            if (data.success) loadFiles();
            else alert(data.error);
        });
}

// Auto-resize textarea
function resizeTextarea() {
    const textarea = document.getElementById("userInput");
    textarea.style.height = "auto";
    textarea.style.height = Math.min(textarea.scrollHeight, 120) + "px";
}

// File upload handler
document.addEventListener("DOMContentLoaded", () => {
    pollStatus();

    const input = document.getElementById("userInput");

    // Handle Enter key - send on Enter, new line on Shift+Enter
    input.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            sendMessage();
        }
    });

    // Auto-resize textarea
    input.addEventListener("input", resizeTextarea);

    document.getElementById("fileInput").addEventListener("change", function () {
        if (!this.files.length) return;
        const dept = document.getElementById("deptSelect").value;
        const formData = new FormData();
        formData.append("file", this.files[0]);
        formData.append("department", dept);

        fetch("/api/upload", {
            method: "POST",
            body: formData,
        })
            .then(r => r.json())
            .then(data => {
                if (data.success) {
                    addSystemMessage(`Uploaded ${data.filename} to ${data.department}. Re-indexing...`);
                    closeDocHub();
                    pollStatus();
                } else {
                    alert(data.error);
                }
            });
        this.value = "";
    });
});
