// SUPRABOT - NotebookLM-style UI (no departments, full file awareness)

let currentFile = null;
let currentChatId = null;
let isReady = false;
let currentAttachment = null;
let imageGenMode = false;

// --- Init ---
document.addEventListener("DOMContentLoaded", () => {
    pollStatus();
    loadChatList();

    const input = document.getElementById("userInput");
    input.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            sendMessage();
        }
    });
    input.addEventListener("input", autoResize);

    document.getElementById("fileInput").addEventListener("change", handleFileUpload);
    document.getElementById("attachInput").addEventListener("change", handleAttachment);
});

function autoResize() {
    const el = document.getElementById("userInput");
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 150) + "px";
}

// --- Status ---
function pollStatus() {
    fetch("/api/status")
        .then(r => r.json())
        .then(data => {
            isReady = data.ready;
            const pill = document.getElementById("statusPill");
            document.getElementById("statusText").textContent = data.status;
            pill.className = "status-pill" + (data.ready ? " ready" : "");
            if (!data.ready) setTimeout(pollStatus, 2000);
        })
        .catch(() => setTimeout(pollStatus, 3000));
}

// --- Scope ---
function resetScope() {
    currentFile = null;
    document.getElementById("scopeChip").style.display = "none";
}

function setScope(file) {
    currentFile = file || null;
    if (file) {
        document.getElementById("scopeLabel").textContent = file;
        document.getElementById("scopeChip").style.display = "flex";
    }
}

// --- Mode Toggles ---
let misraMode = false;
let activeMode = "docs"; // "docs" | "image" | "misra" | "quickfile"

function toggleImageGenMode() {
    if (activeMode === "image") {
        activeMode = "docs";
        imageGenMode = false;
    } else {
        activeMode = "image";
        imageGenMode = true;
        misraMode = false;
        clearQuickFile();
    }
    onModeSwitch();
}

function toggleMisraMode() {
    if (activeMode === "misra") {
        activeMode = "docs";
        misraMode = false;
    } else {
        activeMode = "misra";
        misraMode = true;
        imageGenMode = false;
        clearQuickFile();
    }
    onModeSwitch();
}

function onModeSwitch() {
    updateModeUI();
    updateWelcomeScreen();
    // Auto-create new chat on mode switch (like ChatGPT)
    currentChatId = null;
    clearMessages();
    showWelcome();
    loadChatList();
}

function updateModeUI() {
    const imgBtn = document.getElementById("imageGenBtn");
    const misraBtn = document.getElementById("misraBtn");
    const input = document.getElementById("userInput");

    imgBtn.classList.toggle("active", activeMode === "image");
    misraBtn.classList.toggle("active", activeMode === "misra");

    if (activeMode === "image") {
        input.placeholder = "Describe the image you want to generate...";
    } else if (activeMode === "misra") {
        input.placeholder = "Paste code or ask about MISRA compliance...";
    } else if (activeMode === "quickfile") {
        input.placeholder = `Ask anything about ${quickFileName || "the file"} (temporary)...`;
    } else {
        input.placeholder = "Ask SUPRABOT anything about your documents...";
    }
}

function updateWelcomeScreen() {
    const title = document.getElementById("welcomeTitle");
    const sub = document.getElementById("welcomeSub");
    const container = document.getElementById("suggestionsContainer");

    if (activeMode === "image") {
        title.textContent = "Image Studio";
        sub.textContent = "Describe any image and I'll generate it for you.";
        container.innerHTML = `
            <button class="suggestion-chip" onclick="useSuggestion('Generate a technical architecture diagram for a microcontroller system')">
                <i class="fas fa-microchip"></i>
                <span>Architecture diagram</span>
            </button>
            <button class="suggestion-chip" onclick="useSuggestion('Create a modern dashboard UI mockup with dark theme')">
                <i class="fas fa-desktop"></i>
                <span>Dashboard UI mockup</span>
            </button>
            <button class="suggestion-chip" onclick="useSuggestion('Generate a flowchart for a manufacturing process')">
                <i class="fas fa-project-diagram"></i>
                <span>Process flowchart</span>
            </button>
            <button class="suggestion-chip" onclick="useSuggestion('Draw an automotive cluster display layout')">
                <i class="fas fa-car"></i>
                <span>Cluster display layout</span>
            </button>
        `;
    } else if (activeMode === "misra") {
        title.textContent = "MISRA Compliance Checker";
        sub.textContent = "Paste C/C++ code or attach a file to check against MISRA rules.";
        container.innerHTML = `
            <button class="suggestion-chip" onclick="useSuggestion('What are the most common MISRA C:2012 violations?')">
                <i class="fas fa-list"></i>
                <span>Common violations</span>
            </button>
            <button class="suggestion-chip" onclick="useSuggestion('Explain MISRA Rule 11.3 about pointer casting')">
                <i class="fas fa-book"></i>
                <span>Explain a rule</span>
            </button>
            <button class="suggestion-chip" onclick="useSuggestion('Check this code: int *p = (int*)malloc(sizeof(int)); free(p); *p = 5;')">
                <i class="fas fa-bug"></i>
                <span>Check sample code</span>
            </button>
            <button class="suggestion-chip" onclick="document.getElementById('attachInput').click()">
                <i class="fas fa-paperclip"></i>
                <span>Attach a .c/.h file</span>
            </button>
        `;
    } else if (activeMode === "quickfile") {
        title.textContent = "Quick File Q&A";
        sub.textContent = `Asking about: ${quickFileName || "No file loaded"}. This file is temporary.`;
        container.innerHTML = `
            <button class="suggestion-chip" onclick="useSuggestion('Summarize this file')">
                <i class="fas fa-file-alt"></i>
                <span>Summarize the file</span>
            </button>
            <button class="suggestion-chip" onclick="useSuggestion('What are the column headers?')">
                <i class="fas fa-columns"></i>
                <span>Show columns</span>
            </button>
            <button class="suggestion-chip" onclick="useSuggestion('How many rows of data are there?')">
                <i class="fas fa-list-ol"></i>
                <span>Count rows</span>
            </button>
            <button class="suggestion-chip" onclick="useSuggestion('List all unique values in the first column')">
                <i class="fas fa-filter"></i>
                <span>Unique values</span>
            </button>
        `;
    } else {
        title.textContent = "Hello there";
        sub.textContent = "I have access to all your uploaded documents. Ask me anything.";
        container.innerHTML = `
            <button class="suggestion-chip" onclick="useSuggestion('Summarize all uploaded documents')">
                <i class="fas fa-file-alt"></i>
                <span>Summarize all documents</span>
            </button>
            <button class="suggestion-chip" onclick="useSuggestion('Show me the system architecture diagram')">
                <i class="fas fa-diagram-project"></i>
                <span>Show architecture diagram</span>
            </button>
            <button class="suggestion-chip" onclick="useSuggestion('Retrieve images from the documents')">
                <i class="fas fa-image"></i>
                <span>Retrieve document images</span>
            </button>
            <button class="suggestion-chip" onclick="useSuggestion('What files are uploaded?')">
                <i class="fas fa-folder-open"></i>
                <span>List all documents</span>
            </button>
        `;
    }
}

// --- Quick File Q&A (one-time, no storage) ---
let quickFileActive = false;
let quickFileName = null;

function triggerQuickFile() {
    document.getElementById("quickFileInput").click();
}

document.addEventListener("DOMContentLoaded", () => {
    const qfInput = document.getElementById("quickFileInput");
    if (qfInput) qfInput.addEventListener("change", handleQuickFile);
});

function handleQuickFile() {
    const input = document.getElementById("quickFileInput");
    if (!input.files.length) return;

    const formData = new FormData();
    formData.append("file", input.files[0]);

    fetch("/api/quickfile", { method: "POST", body: formData })
        .then(r => r.json())
        .then(data => {
            if (data.success) {
                quickFileActive = true;
                quickFileName = data.filename;
                activeMode = "quickfile";
                imageGenMode = false;
                misraMode = false;
                const btn = document.getElementById("quickFileBtn");
                btn.classList.add("active");
                btn.innerHTML = `<i class="fas fa-bolt"></i> ${data.filename}`;
                document.getElementById("imageGenBtn").classList.remove("active");
                document.getElementById("misraBtn").classList.remove("active");
                // Auto new chat
                currentChatId = null;
                clearMessages();
                showWelcome();
                updateWelcomeScreen();
                updateModeUI();
                loadChatList();
            } else {
                alert(data.error || "Could not load file");
            }
        });
    input.value = "";
}

function clearQuickFile() {
    fetch("/api/quickfile", { method: "DELETE" });
    quickFileActive = false;
    quickFileName = null;
    if (activeMode === "quickfile") activeMode = "docs";
    const btn = document.getElementById("quickFileBtn");
    btn.classList.remove("active");
    btn.innerHTML = `<i class="fas fa-bolt"></i> Quick File Q&A`;
}

// --- Attachment ---
function handleAttachment() {
    const input = document.getElementById("attachInput");
    if (!input.files.length) return;

    const formData = new FormData();
    formData.append("file", input.files[0]);

    fetch("/api/attach", { method: "POST", body: formData })
        .then(r => r.json())
        .then(data => {
            if (data.success) {
                currentAttachment = data.filename;
                document.getElementById("attachmentLabel").textContent = data.filename;
                document.getElementById("attachmentChip").style.display = "flex";
            } else {
                alert(data.error || "Could not attach file");
            }
        });
    input.value = "";
}

function removeAttachment() {
    fetch("/api/attach", { method: "DELETE" })
        .then(() => {
            currentAttachment = null;
            document.getElementById("attachmentChip").style.display = "none";
        });
}

// --- Sidebar ---
function toggleSidebar() {
    document.getElementById("sidebar").classList.toggle("collapsed");
}

// --- Chat History ---
function loadChatList() {
    fetch("/api/chats")
        .then(r => r.json())
        .then(data => {
            const list = document.getElementById("chatList");
            list.innerHTML = "";
            data.chats.forEach(chat => {
                const item = document.createElement("div");
                item.className = "chat-item" + (chat.id === currentChatId ? " active" : "");
                item.innerHTML = `
                    <span class="chat-item-title">${escapeHtml(chat.title)}</span>
                    <div class="chat-item-actions">
                        <button onclick="event.stopPropagation(); deleteChat('${chat.id}')" title="Delete">
                            <i class="fas fa-trash"></i>
                        </button>
                    </div>
                `;
                item.onclick = () => loadChat(chat.id);
                list.appendChild(item);
            });
        });
}

function createNewChat() {
    fetch("/api/chats", { method: "POST" })
        .then(r => r.json())
        .then(data => {
            currentChatId = data.id;
            clearMessages();
            showWelcome();
            loadChatList();
        });
}

function loadChat(chatId) {
    currentChatId = chatId;
    fetch(`/api/chats/${chatId}`)
        .then(r => r.json())
        .then(data => {
            clearMessages();
            hideWelcome();
            data.messages.forEach(msg => {
                if (msg.role === "user") {
                    appendUserMessage(msg.text);
                } else {
                    appendAssistantMessage(msg.text, msg.image, msg.sources, msg.images);
                }
            });
            loadChatList();
            scrollToBottom();
        });
}

function deleteChat(chatId) {
    fetch(`/api/chats/${chatId}`, { method: "DELETE" })
        .then(() => {
            if (currentChatId === chatId) {
                currentChatId = null;
                clearMessages();
                showWelcome();
            }
            loadChatList();
        });
}

// --- Chat ---
async function sendMessage() {
    const input = document.getElementById("userInput");
    const text = input.value.trim();
    if (!text) return;

    input.value = "";
    input.style.height = "auto";
    hideWelcome();

    if (!currentChatId) {
        const res = await fetch("/api/chats", { method: "POST" });
        const data = await res.json();
        currentChatId = data.id;
    }

    appendUserMessage(text);
    showLoading();

    try {
        const res = await fetch("/api/chat", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                question: text,
                mode: activeMode === "image" ? "ImageGen" : (activeMode === "misra" ? "MISRA" : (activeMode === "quickfile" ? "QuickFile" : "Enterprise")),
                file: currentFile,
                chat_id: currentChatId,
            }),
        });
        const data = await res.json();
        removeLoading();

        if (data.error) {
            appendAssistantMessage("Error: " + data.error);
        } else {
            appendAssistantMessage(data.text, data.image, data.sources, data.images, data.confidence);
        }
        loadChatList();
    } catch (err) {
        removeLoading();
        appendAssistantMessage("Connection error. Please try again.");
    }
}

function useSuggestion(text) {
    document.getElementById("userInput").value = text;
    sendMessage();
}

// --- Message Rendering ---
function appendUserMessage(text) {
    const container = document.getElementById("messages");
    const div = document.createElement("div");
    div.className = "message user";
    div.innerHTML = `
        <div class="message-avatar"><i class="fas fa-user"></i></div>
        <div class="message-body">
            <div class="message-role">You</div>
            <div class="message-content">${escapeHtml(text)}</div>
        </div>
    `;
    container.appendChild(div);
    scrollToBottom();
}

function appendAssistantMessage(text, image, sources, images, confidence) {
    const container = document.getElementById("messages");
    const div = document.createElement("div");
    div.className = "message assistant";

    let html = `
        <div class="message-avatar"><i class="fas fa-robot"></i></div>
        <div class="message-body">
            <div class="message-role">SUPRABOT</div>
            <div class="message-content">${formatMarkdown(text || "")}</div>
    `;

    // Display multiple images if available, otherwise fall back to single image
    const imagesToShow = (images && images.length > 0) ? images : (image ? [image] : []);
    if (imagesToShow.length > 0) {
        html += `<div class="message-images-gallery">`;
        imagesToShow.forEach((img, idx) => {
            const imgUrl = `/api/image?path=${encodeURIComponent(img)}`;
            const downloadUrl = `/api/image/download?path=${encodeURIComponent(img)}`;
            html += `
                <div class="message-image-wrapper">
                    <img src="${imgUrl}" alt="Document image ${idx + 1}" onclick="openImageViewer('${imgUrl}')">
                    <a href="${downloadUrl}" class="image-download-btn" title="Download image" download>
                        <i class="fas fa-download"></i>
                    </a>
                </div>
            `;
        });
        html += `</div>`;
    }

    // Show confidence score badge if available
    if (confidence != null && imagesToShow.length > 0) {
        const level = confidence >= 70 ? "high" : confidence >= 40 ? "medium" : "low";
        html += `<div class="confidence-badge confidence-${level}"><i class="fas fa-chart-bar"></i> Relevance: ${confidence}%</div>`;
    }

    if (sources && sources.length > 0) {
        html += `<div class="message-sources">`;
        sources.forEach(src => {
            html += `<span class="source-tag" onclick="setScope('${escapeHtml(src)}')"><i class="fas fa-file-pdf"></i> ${escapeHtml(src)}</span>`;
        });
        html += `</div>`;
    }

    html += `</div>`;
    div.innerHTML = html;
    container.appendChild(div);
    scrollToBottom();
}

function openImageViewer(imgUrl) {
    const viewer = document.createElement("div");
    viewer.className = "image-viewer-overlay";
    viewer.innerHTML = `<img src="${imgUrl}" alt="Full size image"><button class="image-viewer-close" onclick="this.parentElement.remove()">&times;</button>`;
    viewer.onclick = (e) => { if (e.target === viewer) viewer.remove(); };
    document.body.appendChild(viewer);
}

function showLoading() {
    const container = document.getElementById("messages");
    const div = document.createElement("div");
    div.className = "loading-indicator";
    div.id = "loadingIndicator";
    div.innerHTML = `
        <div class="message-avatar"><i class="fas fa-robot"></i></div>
        <div class="message-body">
            <div class="loading-dots"><span></span><span></span><span></span></div>
        </div>
    `;
    container.appendChild(div);
    scrollToBottom();
}

function removeLoading() {
    const el = document.getElementById("loadingIndicator");
    if (el) el.remove();
}

// --- Helpers ---
function clearMessages() {
    document.getElementById("messages").innerHTML = "";
}

function showWelcome() {
    document.getElementById("welcomeScreen").style.display = "flex";
}

function hideWelcome() {
    document.getElementById("welcomeScreen").style.display = "none";
}

function scrollToBottom() {
    const container = document.getElementById("chatContainer");
    container.scrollTop = container.scrollHeight;
}

function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
}

function formatMarkdown(text) {
    if (/<[a-z][\s\S]*>/i.test(text)) return text;

    // Code blocks
    text = text.replace(/```(\w*)\n?([\s\S]*?)```/g, (_, lang, code) =>
        `<pre><code class="${lang}">${code.replace(/</g, '&lt;').replace(/>/g, '&gt;')}</code></pre>`
    );
    // Inline code
    text = text.replace(/`([^`]+)`/g, '<code>$1</code>');

    // Headings
    text = text.replace(/^#### (.+)$/gm, '<h5>$1</h5>');
    text = text.replace(/^### (.+)$/gm, '<h4>$1</h4>');
    text = text.replace(/^## (.+)$/gm, '<h3>$1</h3>');
    text = text.replace(/^# (.+)$/gm, '<h2>$1</h2>');

    // Bold and italic
    text = text.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    text = text.replace(/\*(.+?)\*/g, "<em>$1</em>");

    // Process lines into proper list structure
    const lines = text.split('\n');
    let result = [];
    let inUl = false;
    let inOl = false;

    for (let i = 0; i < lines.length; i++) {
        const line = lines[i];
        const ulMatch = line.match(/^[\s]*[-*•]\s+(.+)$/);
        const olMatch = line.match(/^[\s]*(\d+)[.)]\s+(.+)$/);

        if (ulMatch) {
            if (!inUl) { result.push('<ul>'); inUl = true; }
            if (inOl) { result.push('</ol>'); inOl = false; }
            result.push(`<li>${ulMatch[1]}</li>`);
        } else if (olMatch) {
            if (!inOl) { result.push('<ol>'); inOl = true; }
            if (inUl) { result.push('</ul>'); inUl = false; }
            result.push(`<li>${olMatch[2]}</li>`);
        } else {
            if (inUl) { result.push('</ul>'); inUl = false; }
            if (inOl) { result.push('</ol>'); inOl = false; }
            if (line.trim() === '') {
                result.push('<br>');
            } else {
                result.push(line);
            }
        }
    }
    if (inUl) result.push('</ul>');
    if (inOl) result.push('</ol>');

    text = result.join('\n');

    // Convert remaining newlines to <br> but not after block elements
    text = text.replace(/(<\/(?:ul|ol|li|h[2-5]|pre|br)>)\n/g, '$1');
    text = text.replace(/\n/g, '<br>');
    // Clean up multiple <br>
    text = text.replace(/(<br>){3,}/g, '<br><br>');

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

function switchTab(tab) {
    document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach(p => p.classList.remove("active"));
    document.querySelector(`[data-tab="${tab}"]`).classList.add("active");
    document.getElementById(tab + "Tab").classList.add("active");
    if (tab === "gallery") loadGallery();
}

function loadFiles() {
    fetch("/api/files")
        .then(r => r.json())
        .then(data => {
            const list = document.getElementById("fileList");
            list.innerHTML = "";
            if (data.files.length === 0) {
                list.innerHTML = '<div class="file-item" style="color:var(--text-dim)">No documents uploaded yet</div>';
                return;
            }
            data.files.forEach(file => {
                const ext = file.split('.').pop().toLowerCase();
                let icon = "fa-file";
                if (ext === "pdf") icon = "fa-file-pdf";
                else if (["xlsx", "xls", "csv"].includes(ext)) icon = "fa-file-excel";
                else if (["pptx", "ppt"].includes(ext)) icon = "fa-file-powerpoint";
                else if (["docx", "doc"].includes(ext)) icon = "fa-file-word";

                const item = document.createElement("div");
                item.className = "file-item";
                item.innerHTML = `
                    <span><i class="fas ${icon}"></i> ${file}</span>
                    <div class="file-item-actions">
                        <button onclick="setScope('${file}'); closeDocHub();" title="Focus on this file"><i class="fas fa-crosshairs"></i></button>
                        <button onclick="deleteFile('${file}')" title="Delete"><i class="fas fa-trash"></i></button>
                    </div>
                `;
                list.appendChild(item);
            });
        });
}

function deleteFile(filename) {
    if (!confirm(`Delete ${filename}?`)) return;
    fetch("/api/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename: filename }),
    })
        .then(r => r.json())
        .then(data => {
            if (data.success) loadFiles();
            else alert(data.error);
        });
}

function loadGallery() {
    const grid = document.getElementById("galleryGrid");
    grid.innerHTML = '<div style="color:var(--text-dim);padding:20px;text-align:center">Loading...</div>';
    fetch("/api/images")
        .then(r => r.json())
        .then(data => {
            grid.innerHTML = "";
            if (data.count === 0) {
                grid.innerHTML = '<div style="color:var(--text-dim);padding:20px;text-align:center">No images</div>';
                return;
            }
            data.images.forEach(img => {
                const item = document.createElement("div");
                item.className = "gallery-item";
                item.innerHTML = `<img src="${img.url}" alt="${img.filename}">`;
                item.onclick = () => openImageViewer(img.url);
                grid.appendChild(item);
            });
        });
}

function handleFileUpload() {
    const input = document.getElementById("fileInput");
    if (!input.files.length) return;
    const formData = new FormData();
    formData.append("file", input.files[0]);

    fetch("/api/upload", { method: "POST", body: formData })
        .then(r => r.json())
        .then(data => {
            if (data.success) {
                closeDocHub();
                pollStatus();
            } else {
                alert(data.error);
            }
        });
    input.value = "";
}
