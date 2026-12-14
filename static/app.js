const loadForm = document.querySelector("#load-form");
const loadButton = document.querySelector("#load-button");
const jobPdfInput = document.querySelector("#job-pdf");
const jobTitleInput = document.querySelector("#job-title");
const statusMessage = document.querySelector("#status");
const contextPanel = document.querySelector("#context-panel");
const contextSummary = document.querySelector("#context-summary");
const sourcesElement = document.querySelector("#sources");
const comparisonSummary = document.querySelector("#comparison-summary");
const chatForm = document.querySelector("#chat-form");
const chatInput = document.querySelector("#question");
const sendButton = document.querySelector("#send-button");
const messagesElement = document.querySelector("#messages");
const newSessionButton = document.querySelector("#new-session");

let sessionId = null;
let activeJobPdfPath = null;

function setStatus(message, kind = "") {
  statusMessage.textContent = message;
  statusMessage.dataset.kind = kind;
}

function renderMessage(role, content) {
  const message = document.createElement("div");
  message.className = `message message-${role}`;
  message.textContent = content;
  messagesElement.append(message);
  messagesElement.scrollTop = messagesElement.scrollHeight;
  return message;
}

function humanizeKey(key) {
  return key
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function formatStructuredValue(value) {
  if (Array.isArray(value)) {
    return value
      .map((item) => `- ${formatStructuredValue(item)}`)
      .join("\n");
  }
  if (value && typeof value === "object") {
    return Object.entries(value)
      .filter(([, item]) => item !== null && item !== undefined)
      .map(([key, item]) => `${humanizeKey(key)}: ${formatStructuredValue(item)}`)
      .join("\n");
  }
  if (value === null || value === undefined) {
    return "";
  }
  return String(value);
}

function formatStructuredOutput(rawContent) {
  let content = rawContent.trim();
  const fencedJson = content.match(/^```json\s*([\s\S]*?)\s*```$/i);
  if (fencedJson) {
    content = fencedJson[1].trim();
  }
  if (!content.startsWith("{") && !content.startsWith("[")) {
    return null;
  }

  let value;
  try {
    value = JSON.parse(content);
  } catch {
    return null;
  }

  if (typeof value === "string") {
    return value;
  }
  if (Array.isArray(value)) {
    return formatStructuredValue(value);
  }
  if (!value || typeof value !== "object") {
    return null;
  }

  const answerKey = [
    "answer",
    "response",
    "candidate_response",
    "message",
    "content",
    "text",
  ].find((key) => typeof value[key] === "string");
  if (answerKey) {
    return value[answerKey];
  }

  return Object.entries(value)
    .filter(([key, item]) =>
      item !== null &&
      item !== undefined &&
      !["analysis", "reasoning", "chain_of_thought"].includes(key.toLowerCase())
    )
    .map(([key, item]) => `**${humanizeKey(key)}**\n${formatStructuredValue(item)}`)
    .join("\n\n");
}

function appendInlineText(parent, text) {
  const tokenPattern = /\*\*([^*]+)\*\*|__([^_]+)__|`([^`]+)`|\*([^*\n]+)\*|_([^_\n]+)_/g;
  let cursor = 0;
  let match;

  while ((match = tokenPattern.exec(text)) !== null) {
    parent.append(document.createTextNode(text.slice(cursor, match.index)));
    const element = document.createElement(
      match[1] || match[2] ? "strong" : match[3] ? "code" : "em"
    );
    element.textContent = match[1] || match[2] || match[3] || match[4] || match[5];
    parent.append(element);
    cursor = tokenPattern.lastIndex;
  }
  parent.append(document.createTextNode(text.slice(cursor)));
}

function renderAssistantContent(message, rawContent) {
  const structuredContent = formatStructuredOutput(rawContent);
  const content = structuredContent === null ? rawContent : structuredContent;
  const lines = content.replace(/\r\n?/g, "\n").split("\n");
  let paragraphLines = [];
  let listElement = null;
  let codeLines = null;
  message.replaceChildren();

  function flushParagraph() {
    if (!paragraphLines.length) {
      return;
    }
    const paragraph = document.createElement("p");
    paragraphLines.forEach((line, index) => {
      if (index > 0) {
        paragraph.append(document.createElement("br"));
      }
      appendInlineText(paragraph, line);
    });
    message.append(paragraph);
    paragraphLines = [];
  }

  function flushList() {
    listElement = null;
  }

  function appendCodeBlock() {
    const pre = document.createElement("pre");
    const code = document.createElement("code");
    code.textContent = codeLines.join("\n");
    pre.append(code);
    message.append(pre);
    codeLines = null;
  }

  for (const line of lines) {
    if (codeLines !== null) {
      if (/^\s*```/.test(line)) {
        appendCodeBlock();
      } else {
        codeLines.push(line);
      }
      continue;
    }

    if (/^\s*```/.test(line)) {
      flushParagraph();
      flushList();
      codeLines = [];
      continue;
    }
    if (!line.trim()) {
      flushParagraph();
      flushList();
      continue;
    }

    const heading = line.match(/^\s{0,3}#{1,3}\s+(.+)$/);
    if (heading) {
      flushParagraph();
      flushList();
      const element = document.createElement("h3");
      appendInlineText(element, heading[1]);
      message.append(element);
      continue;
    }

    const unorderedItem = line.match(/^\s*[-*+]\s+(.+)$/);
    const orderedItem = line.match(/^\s*\d+[.)]\s+(.+)$/);
    if (unorderedItem || orderedItem) {
      flushParagraph();
      const tagName = unorderedItem ? "ul" : "ol";
      if (!listElement || listElement.tagName.toLowerCase() !== tagName) {
        flushList();
        listElement = document.createElement(tagName);
        message.append(listElement);
      }
      const item = document.createElement("li");
      appendInlineText(item, (unorderedItem || orderedItem)[1]);
      listElement.append(item);
      continue;
    }

    flushList();
    paragraphLines.push(line);
  }

  flushParagraph();
  if (codeLines !== null) {
    appendCodeBlock();
  }
}

function isStructuredOutputPending(content) {
  const trimmed = content.trimStart();
  return trimmed.startsWith("{") ||
    trimmed.startsWith("[") ||
    /^```json\b/i.test(trimmed);
}

async function parseResponse(response) {
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.detail || "The request failed.");
  }
  return data;
}

function explainError(error) {
  if (error instanceof TypeError && /fetch/i.test(error.message)) {
    return (
      "Cannot reach the FastAPI server. Start it with " +
      "'python -m uvicorn app:app --host 127.0.0.1 --port 8000', then refresh."
    );
  }
  return error.message;
}

function renderSources(sourceType, references) {
  sourcesElement.replaceChildren();
  references.forEach((reference, index) => {
    if (sourceType === "web_search") {
      const link = document.createElement("a");
      link.className = "source-link";
      link.textContent = `Web source ${index + 1}`;
      link.href = reference;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      sourcesElement.append(link);
      return;
    }

    const source = document.createElement("span");
    source.className = "source-name";
    source.textContent = reference;
    sourcesElement.append(source);
  });
}

loadForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const formData = new FormData();
  const file = jobPdfInput.files[0];
  if (file) {
    formData.append("job_pdf", file);
  }
  formData.append("job_title", jobTitleInput.value.trim());

  loadButton.disabled = true;
  setStatus("Reading the resume and job information...");
  contextPanel.hidden = true;
  sessionId = null;
  activeJobPdfPath = null;

  try {
    const response = await fetch("/api/load", {
      method: "POST",
      body: formData,
    });
    const data = await parseResponse(response);
    sessionId = data.session_id;
    activeJobPdfPath = data.job_pdf_path;
    messagesElement.replaceChildren();
    contextSummary.textContent =
      `Candidate: ${data.candidate_name || "Name not listed"} · ` +
      `Role: ${data.job_title || "Role not listed"} · ` +
      `Source: ${data.job_source_type === "web_search" ? "general web research" : "PDF"}` +
      (activeJobPdfPath ? ` · Saved at ${activeJobPdfPath}` : "");
    comparisonSummary.textContent = JSON.stringify(data.comparison, null, 2);
    renderSources(data.job_source_type, data.job_sources);
    contextPanel.hidden = false;
    setStatus("Context ready. Ask a question below.", "success");
    chatInput.focus();
  } catch (error) {
    setStatus(explainError(error), "error");
  } finally {
    loadButton.disabled = false;
  }
});

chatForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const question = chatInput.value.trim();
  if (!question || !sessionId) {
    return;
  }

  renderMessage("user", question);
  chatInput.value = "";
  chatInput.disabled = true;
  sendButton.disabled = true;

  let answerText = "";
  let assistantMessage = null;
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({session_id: sessionId, question}),
    });
    if (!response.ok) {
      await parseResponse(response);
    }
    if (!response.body) {
      throw new Error("The server did not start an answer stream.");
    }

    assistantMessage = renderMessage("assistant", "Thinking...");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    function processLine(line) {
      if (!line.trim()) {
        return;
      }
      const event = JSON.parse(line);
      if (event.type === "token") {
        answerText += event.content;
        if (isStructuredOutputPending(answerText)) {
          assistantMessage.textContent = "Formatting the answer...";
        } else {
          renderAssistantContent(assistantMessage, answerText);
        }
        messagesElement.scrollTop = messagesElement.scrollHeight;
      } else if (event.type === "error") {
        throw new Error(event.message);
      }
    }

    while (true) {
      const {value, done} = await reader.read();
      if (done) {
        break;
      }
      buffer += decoder.decode(value, {stream: true});
      const lines = buffer.split("\n");
      buffer = lines.pop();
      lines.forEach(processLine);
    }
    buffer += decoder.decode();
    processLine(buffer);
    renderAssistantContent(assistantMessage, answerText);
  } catch (error) {
    const errorMessage = explainError(error);
    if (assistantMessage) {
      if (answerText) {
        renderAssistantContent(assistantMessage, answerText);
        const note = document.createElement("p");
        note.className = "answer-note";
        note.textContent = `Answer interrupted: ${errorMessage}`;
        assistantMessage.append(note);
      } else {
        assistantMessage.textContent =
          `I could not answer that right now: ${errorMessage}`;
      }
    } else {
      renderMessage(
        "assistant",
        `I could not answer that right now: ${errorMessage}`
      );
    }
  } finally {
    chatInput.disabled = false;
    sendButton.disabled = false;
    chatInput.focus();
  }
});

newSessionButton.addEventListener("click", async () => {
  if (!sessionId) {
    return;
  }
  const uploadedPdfWasSaved = Boolean(activeJobPdfPath);
  newSessionButton.disabled = true;
  try {
    const response = await fetch(
      `/api/session/${encodeURIComponent(sessionId)}`,
      {method: "DELETE"}
    );
    await parseResponse(response);
    sessionId = null;
    activeJobPdfPath = null;
    messagesElement.replaceChildren();
    contextPanel.hidden = true;
    jobPdfInput.value = "";
    jobTitleInput.value = "";
    setStatus(
      uploadedPdfWasSaved
        ? "New session started. The previous uploaded job PDF was removed."
        : "New session started. Manually stored job PDFs were left untouched.",
      "success"
    );
  } catch (error) {
    setStatus(explainError(error), "error");
  } finally {
    newSessionButton.disabled = false;
  }
});
