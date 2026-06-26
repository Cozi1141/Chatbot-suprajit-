// SUPRABOT Frontend Logic

let currentMode = "Enterprise";
let currentDept = "All";
let currentFile = null;
let isReady = false;
let availableImages = [];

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
    // If the response contains HTML tags, render them directly
    if (/<[a-z][\s\S]*>/i.test(text)) {
        // Wrap loose text lines in paragraphs but preserve HTML blocks
        return text;
    }

    // Handle code blocks (```...```)
    text = text.replace(/```(\w*)\n?([\s\S]*?)```/g, function(_, lang, code) {
        return `<pre><code class="${lang}">${code.replace(/</g, '&lt;').replace(/>/g, '&gt;')}</code></pre>`;
    });

    // Handle inline code
    text = text.replace(/`([^`]+)`/g, '<code>$1</code>');

    // Handle headings
    text = text.replace(/^### (.+)$/gm, '<h4>$1</h4>');
    text = text.replace(/^## (.+)$/gm, '<h3>$1</h3>');
    text = text.replace(/^# (.+)$/gm, '<h2>$1</h2>');

    // Handle bold and italic
    text = text.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    text = text.replace(/\*(.+?)\*/g, "<em>$1</em>");

    // Handle unordered lists
    text = text.replace(/^[-*] (.+)$/gm, '<li>$1</li>');
    text = text.replace(/((?:<li>.*<\/li>\n?)+)/g, '<ul>$1</ul>');

    // Handle line breaks (but not inside pre/code blocks)
    text = text.replace(/\n/g, "<br>");

    return text;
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

// Tab switching
function switchTab(tab) {
    document.querySelectorAll(".modal-tab").forEach(t => t.classList.remove("active"));
    document.querySelectorAll(".tab-content").forEach(c => c.classList.remove("active"));

    event.target.closest(".modal-tab").classList.add("active");
    document.getElementById(tab + "Tab").classList.add("active");

    if (tab === "gallery") {
        loadGallery();
    }
}

// Load and display gallery
function loadGallery() {
    const gallery = document.getElementById("galleryGrid");
    gallery.innerHTML = '<div class="loading">Loading images...</div>';

    fetch("/api/images")
        .then(r => r.json())
        .then(data => {
            if (data.count === 0) {
                gallery.innerHTML = '<div class="loading">No images available</div>';
                return;
            }

            gallery.innerHTML = "";
            data.images.forEach(img => {
                const item = document.createElement("div");
                item.className = "gallery-item";
                item.onclick = () => openImageModal(img);

                const image = document.createElement("img");
                image.src = img.url;
                image.alt = img.filename;
                item.appendChild(image);

                const label = document.createElement("div");
                label.className = "gallery-item-label";
                label.textContent = img.filename.replace(/DLP on Cluster_Technical data\.pdf_page_/, "Page ").replace(".png", "");
                item.appendChild(label);

                gallery.appendChild(item);
            });
        })
        .catch(err => {
            gallery.innerHTML = '<div class="loading">Error loading images</div>';
            console.error(err);
        });
}

// Modal for viewing full-size images
function openImageModal(img) {
    const modal = document.createElement("div");
    modal.className = "gallery-modal";
    modal.innerHTML = `
        <div class="gallery-modal-content">
            <button class="gallery-modal-close" onclick="this.closest('.gallery-modal').remove()">×</button>
            <img src="${img.url}" alt="${img.filename}" class="gallery-modal-image">
            <div class="gallery-modal-label">${img.filename}</div>
        </div>
    `;
    document.body.appendChild(modal);
    modal.onclick = (e) => {
        if (e.target === modal) modal.remove();
    };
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
