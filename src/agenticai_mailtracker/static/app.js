const categoryButtons = [...document.querySelectorAll("[data-category]")];
const briefButton = document.querySelector("#open-brief");
const scrapeButton = document.querySelector("#open-scrape");
const chatButton = document.querySelector("#open-chat");
const pageTitle = document.querySelector("#page-title");
const briefPage = document.querySelector("#brief-page");
const briefStatus = document.querySelector("#brief-status");
const briefError = document.querySelector("#brief-error");
const briefEmpty = document.querySelector("#brief-empty");
const briefContent = document.querySelector("#brief-content");
const briefWindow = document.querySelector("#brief-window");
const briefOverviewText = document.querySelector("#brief-overview-text");
const briefHighlights = document.querySelector("#brief-highlights");
const briefActions = document.querySelector("#brief-actions");
const briefActionsPanel = document.querySelector("#brief-actions-panel");
const briefCategories = document.querySelector("#brief-categories");
const generateBriefButton = document.querySelector("#generate-brief");
const mailPage = document.querySelector("#mail-page");
const scrapePage = document.querySelector("#scrape-page");
const chatPage = document.querySelector("#chat-page");
const emailList = document.querySelector("#email-list");
const emailCount = document.querySelector("#email-count");
const listError = document.querySelector("#list-error");
const loadMoreButton = document.querySelector("#load-more");
const sortOrder = document.querySelector("#sort-order");
const scrapeForm = document.querySelector("#scrape-form");
const scrapeSince = document.querySelector("#scrape-since");
const scrapeUntil = document.querySelector("#scrape-until");
const scrapeButtonElement = document.querySelector("#scrape-button");
const scrapeMessage = document.querySelector("#scrape-message");
const scrapeResult = document.querySelector("#scrape-result");
const scrapeError = document.querySelector("#scrape-error");
const lastScrapeInfo = document.querySelector("#last-scrape-info");
const chatSessions = document.querySelector("#chat-sessions");
const chatSessionsError = document.querySelector("#chat-sessions-error");
const newChatButton = document.querySelector("#new-chat");
const chatTitle = document.querySelector("#chat-title");
const chatMessages = document.querySelector("#chat-messages");
const chatError = document.querySelector("#chat-error");
const chatForm = document.querySelector("#chat-form");
const chatInput = document.querySelector("#chat-input");
const chatSendButton = document.querySelector("#chat-send");

let activeCategory = "Jobs and Internships";
let currentPage = 1;
let totalEmails = 0;
let loading = false;
let activeChatId = null;
let sendingChatMessage = false;

async function requestJson(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error(
      "Cannot reach the MailTracker server. Start it with `uv run agenticai-mailtracker-web` and reload.",
    );
  }
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error(`MailTracker returned an unreadable response (${response.status}).`);
  }
  if (!response.ok) {
    throw new Error(data.error || `Request failed (${response.status})`);
  }
  return data;
}

function showView(view) {
  const isBrief = view === "brief";
  const isScrape = view === "scrape";
  const isChat = view === "chat";
  briefPage.hidden = !isBrief;
  mailPage.hidden = isScrape || isChat || isBrief;
  scrapePage.hidden = !isScrape;
  chatPage.hidden = !isChat;
  categoryButtons.forEach((button) => button.classList.remove("active"));
  briefButton.classList.toggle("active", isBrief);
  scrapeButton.classList.toggle("active", isScrape);
  chatButton.classList.toggle("active", isChat);
  if (isBrief) {
    pageTitle.textContent = "Last 24 hours";
    loadLatestBrief();
  } else if (isScrape) {
    pageTitle.textContent = "Scrape emails";
    loadScrapeState();
  } else if (isChat) {
    pageTitle.textContent = "Chat assistant";
    loadChatSessions();
  }
}

function formatDate(value) {
  if (!value) return "Date unavailable";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function formatUtcDate(value) {
  if (!value) return "Time unavailable";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return `${parsed.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZone: "UTC",
  })} UTC`;
}

function addText(parent, tagName, className, value) {
  const element = document.createElement(tagName);
  if (className) element.className = className;
  element.textContent = value || "";
  parent.append(element);
  return element;
}

function createEmailCard(email) {
  const card = document.createElement("article");
  card.className = "email-card";

  const heading = document.createElement("div");
  heading.className = "email-card-heading";
  addText(heading, "h3", "email-subject", email.subject || "(No subject)");
  addText(heading, "time", "email-date", formatDate(email.received_at));
  card.append(heading);

  const sender = email.sender_name
    ? `${email.sender_name}${email.sender_email ? ` <${email.sender_email}>` : ""}`
    : email.sender_email || "Unknown sender";
  addText(card, "p", "email-sender", sender);
  addText(card, "p", "email-summary", email.summary || "No summary available.");

  const metadata = document.createElement("div");
  metadata.className = "email-metadata";
  if (email.organization) addText(metadata, "span", "metadata-chip", email.organization);
  addText(metadata, "span", "category-chip", email.category || activeCategory);
  card.append(metadata);

  const details = [];
  for (const [label, values] of [
    ["Important details", email.important_details],
    ["Important dates", email.important_dates],
  ]) {
    if (Array.isArray(values) && values.length) details.push([label, values]);
  }
  if (details.length) {
    const disclosure = document.createElement("details");
    disclosure.className = "email-details";
    addText(disclosure, "summary", "", "View important details");
    for (const [label, values] of details) {
      addText(disclosure, "h4", "", label);
      const list = document.createElement("ul");
      for (const value of values) addText(list, "li", "", value);
      disclosure.append(list);
    }
    card.append(disclosure);
  }

  return card;
}

function appendItems(list, items) {
  list.replaceChildren();
  for (const item of items) addText(list, "li", "", item);
}

function renderBrief(brief) {
  briefEmpty.hidden = true;
  briefContent.hidden = false;
  briefWindow.textContent =
    `${brief.total_emails} email${brief.total_emails === 1 ? "" : "s"} · ` +
    `${formatUtcDate(brief.window_start)} to ${formatUtcDate(brief.window_end)} · ` +
    `Generated ${formatUtcDate(brief.generated_at)}`;
  briefOverviewText.textContent = brief.overview || "No overall summary available.";
  appendItems(briefHighlights, brief.highlights || []);
  appendItems(briefActions, brief.action_items || []);
  briefActionsPanel.hidden = !(brief.action_items || []).length;
  briefCategories.replaceChildren();

  for (const category of brief.categories || []) {
    const section = document.createElement("section");
    section.className = "brief-category";
    const heading = document.createElement("div");
    heading.className = "brief-category-heading";
    addText(heading, "h3", "", category.category);
    addText(
      heading,
      "span",
      "brief-count",
      `${category.count} email${category.count === 1 ? "" : "s"}`,
    );
    section.append(heading);
    addText(section, "p", "brief-category-overview", category.overview || "");

    if (category.key_points && category.key_points.length) {
      const points = document.createElement("ul");
      points.className = "brief-category-points";
      for (const point of category.key_points) addText(points, "li", "", point);
      section.append(points);
    }

    addText(section, "h4", "", "Emails received");
    if (!category.emails || !category.emails.length) {
      addText(section, "p", "brief-no-mails", "No emails in this category during this period.");
    } else {
      const emailList = document.createElement("div");
      emailList.className = "brief-mail-list";
      for (const email of category.emails) {
        const card = document.createElement("details");
        card.className = "brief-mail";
        const toggle = document.createElement("summary");
        toggle.className = "brief-mail-toggle";
        addText(toggle, "span", "brief-mail-subject", email.subject || "(No subject)");
        addText(toggle, "span", "brief-mail-time", formatUtcDate(email.received_at));
        card.append(toggle);

        const content = document.createElement("div");
        content.className = "brief-mail-content";
        const sender = email.sender_name
          ? `${email.sender_name}${email.sender_email ? ` <${email.sender_email}>` : ""}`
          : email.sender_email || "Unknown sender";
        const emailId = email.gmail_message_id ? ` · Gmail ID ${email.gmail_message_id}` : "";
        addText(
          content,
          "p",
          "brief-mail-meta",
          `${sender}${email.organization ? ` · ${email.organization}` : ""}${emailId}`,
        );
        addText(content, "p", "brief-mail-summary", email.summary || "No summary available.");
        const details = [
          ...(email.important_details || []),
          ...(email.important_dates || []).map((value) => `Date: ${value}`),
        ];
        if (details.length) {
          const list = document.createElement("ul");
          list.className = "brief-mail-details";
          for (const detail of details) addText(list, "li", "", detail);
          content.append(list);
        }
        card.append(content);
        emailList.append(card);
      }
      section.append(emailList);
    }
    briefCategories.append(section);
  }
}

async function loadLatestBrief() {
  briefError.hidden = true;
  briefStatus.textContent = "Loading saved report…";
  try {
    const data = await requestJson("/api/brief");
    if (data.brief) {
      renderBrief(data.brief);
      briefStatus.textContent = "Showing the most recently generated report.";
    } else {
      briefContent.hidden = true;
      briefEmpty.hidden = false;
      briefStatus.textContent = "";
    }
  } catch (error) {
    briefStatus.textContent = "";
    briefError.textContent = error.message;
    briefError.hidden = false;
    if (!briefContent.hidden) return;
    briefEmpty.hidden = false;
    briefEmpty.textContent = "Could not load a saved report. Generate a new one after checking the error above.";
  }
}

async function generateBrief() {
  briefError.hidden = true;
  generateBriefButton.disabled = true;
  briefStatus.textContent = "Reviewing email summaries from the last 24 hours…";
  try {
    const data = await requestJson("/api/brief/generate", { method: "POST" });
    renderBrief(data.brief);
    briefStatus.textContent = "Report generated and saved.";
  } catch (error) {
    briefStatus.textContent = "";
    briefError.textContent = error.message;
    briefError.hidden = false;
  } finally {
    generateBriefButton.disabled = false;
  }
}

function appendInlineMarkdown(parent, text) {
  const pattern = /\[([^\]]+)\]\(([^)\s]+)\)|`([^`]+)`|\*\*([^*]+)\*\*|__([^_]+)__|\*([^*]+)\*|_([^_]+)_/g;
  let cursor = 0;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    parent.append(document.createTextNode(text.slice(cursor, match.index)));
    if (match[1]) {
      let safeUrl = false;
      try {
        const parsed = new URL(match[2]);
        safeUrl = ["http:", "https:", "mailto:"].includes(parsed.protocol);
      } catch {
        safeUrl = false;
      }
      if (safeUrl) {
        const link = document.createElement("a");
        link.href = match[2];
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = match[1];
        parent.append(link);
      } else {
        parent.append(document.createTextNode(match[1]));
      }
    } else if (match[3]) {
      const code = document.createElement("code");
      code.textContent = match[3];
      parent.append(code);
    } else {
      const formatted = document.createElement(match[4] || match[5] ? "strong" : "em");
      formatted.textContent = match[4] || match[5] || match[6] || match[7];
      parent.append(formatted);
    }
    cursor = pattern.lastIndex;
  }
  parent.append(document.createTextNode(text.slice(cursor)));
}

function splitMarkdownTableRow(line) {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

function isMarkdownTableDivider(line) {
  return /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(line);
}

function isMarkdownBlockStart(lines, index) {
  const line = lines[index];
  return /^#{1,6}\s/.test(line)
    || /^```/.test(line)
    || /^\s*[-*+]\s+/.test(line)
    || /^\s*\d+[.)]\s+/.test(line)
    || /^\s*>\s?/.test(line)
    || /^[-*_]{3,}\s*$/.test(line)
    || (index + 1 < lines.length && isMarkdownTableDivider(lines[index + 1]));
}

function appendMarkdownTable(parent, lines) {
  const wrapper = document.createElement("div");
  wrapper.className = "markdown-table-wrap";
  const table = document.createElement("table");
  const headers = splitMarkdownTableRow(lines[0]);
  const head = document.createElement("thead");
  const headerRow = document.createElement("tr");
  for (const value of headers) {
    const cell = document.createElement("th");
    appendInlineMarkdown(cell, value);
    headerRow.append(cell);
  }
  head.append(headerRow);
  table.append(head);

  const body = document.createElement("tbody");
  for (const line of lines.slice(1)) {
    const row = document.createElement("tr");
    for (const value of splitMarkdownTableRow(line)) {
      const cell = document.createElement("td");
      appendInlineMarkdown(cell, value);
      row.append(cell);
    }
    body.append(row);
  }
  table.append(body);
  wrapper.append(table);
  parent.append(wrapper);
}

function renderMarkdown(parent, content) {
  const wrapper = document.createElement("div");
  wrapper.className = "markdown-body";
  const lines = String(content || "").replace(/\r/g, "").split("\n");
  let index = 0;

  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) {
      index += 1;
      continue;
    }
    if (/^```/.test(line)) {
      const codeLines = [];
      index += 1;
      while (index < lines.length && !/^```/.test(lines[index])) {
        codeLines.push(lines[index]);
        index += 1;
      }
      index += 1;
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      code.textContent = codeLines.join("\n");
      pre.append(code);
      wrapper.append(pre);
      continue;
    }
    if (/^#{1,6}\s/.test(line)) {
      const level = line.match(/^#+/)[0].length;
      const heading = document.createElement(`h${level}`);
      appendInlineMarkdown(heading, line.replace(/^#{1,6}\s+/, ""));
      wrapper.append(heading);
      index += 1;
      continue;
    }
    if (index + 1 < lines.length && isMarkdownTableDivider(lines[index + 1])) {
      const tableLines = [line];
      index += 2;
      while (index < lines.length && lines[index].includes("|")) {
        tableLines.push(lines[index]);
        index += 1;
      }
      appendMarkdownTable(wrapper, tableLines);
      continue;
    }
    if (/^[-*_]{3,}\s*$/.test(line)) {
      wrapper.append(document.createElement("hr"));
      index += 1;
      continue;
    }
    if (/^\s*[-*+]\s+/.test(line) || /^\s*\d+[.)]\s+/.test(line)) {
      const ordered = /^\s*\d+[.)]\s+/.test(line);
      const list = document.createElement(ordered ? "ol" : "ul");
      while (
        index < lines.length
        && (ordered
          ? /^\s*\d+[.)]\s+/.test(lines[index])
          : /^\s*[-*+]\s+/.test(lines[index]))
      ) {
        const item = document.createElement("li");
        appendInlineMarkdown(item, lines[index].replace(/^\s*(?:[-*+]|\d+[.)])\s+/, ""));
        list.append(item);
        index += 1;
      }
      wrapper.append(list);
      continue;
    }
    if (/^\s*>\s?/.test(line)) {
      const quote = document.createElement("blockquote");
      while (index < lines.length && /^\s*>\s?/.test(lines[index])) {
        const paragraph = document.createElement("p");
        appendInlineMarkdown(paragraph, lines[index].replace(/^\s*>\s?/, ""));
        quote.append(paragraph);
        index += 1;
      }
      wrapper.append(quote);
      continue;
    }

    const paragraphLines = [line];
    index += 1;
    while (
      index < lines.length
      && lines[index].trim()
      && !isMarkdownBlockStart(lines, index)
    ) {
      paragraphLines.push(lines[index]);
      index += 1;
    }
    const paragraph = document.createElement("p");
    appendInlineMarkdown(paragraph, paragraphLines.join(" "));
    wrapper.append(paragraph);
  }
  parent.append(wrapper);
}

function addChatMessage(role, content, className = "") {
  const message = document.createElement("div");
  message.className = `chat-message ${role}${className ? ` ${className}` : ""}`;
  if (role === "assistant") {
    renderMarkdown(message, content);
  } else {
    message.textContent = content;
  }
  chatMessages.append(message);
  chatMessages.scrollTop = chatMessages.scrollHeight;
  return message;
}

function showChatWelcome() {
  chatMessages.replaceChildren();
  addText(
    chatMessages,
    "p",
    "chat-welcome",
    "Ask a question. I can look up email summaries, search their meaning, or search the web when it helps.",
  );
}

function renderChatSessions(chats) {
  chatSessions.replaceChildren();
  if (!chats.length) {
    addText(chatSessions, "p", "muted", "No saved conversations yet.");
    return;
  }
  for (const chat of chats) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chat-session-item";
    button.classList.toggle("active", chat.id === activeChatId);
    button.dataset.chatId = chat.id;
    addText(button, "span", "chat-session-title", chat.title || "New chat");
    addText(button, "span", "chat-session-date", formatDate(chat.updated_at));
    button.addEventListener("click", () => openChat(chat.id));
    chatSessions.append(button);
  }
}

async function openChat(chatId) {
  chatError.hidden = true;
  try {
    const data = await requestJson(`/api/chats/${encodeURIComponent(chatId)}`);
    activeChatId = data.chat.id;
    chatTitle.textContent = data.chat.title || "New chat";
    chatMessages.replaceChildren();
    if (data.messages.length) {
      for (const message of data.messages) addChatMessage(message.role, message.content);
    } else {
      showChatWelcome();
    }
    chatSessions.querySelectorAll("[data-chat-id]").forEach((button) => {
      button.classList.toggle("active", button.dataset.chatId === activeChatId);
    });
  } catch (error) {
    chatError.textContent = error.message;
    chatError.hidden = false;
  }
}

async function loadChatSessions() {
  chatSessionsError.hidden = true;
  try {
    const data = await requestJson("/api/chats");
    renderChatSessions(data.chats);
    const activeExists = data.chats.some((chat) => chat.id === activeChatId);
    if (activeExists) {
      await openChat(activeChatId);
    } else if (data.chats.length) {
      await openChat(data.chats[0].id);
    } else {
      activeChatId = null;
      chatTitle.textContent = "Start a conversation";
      showChatWelcome();
    }
  } catch (error) {
    chatSessionsError.textContent = error.message;
    chatSessionsError.hidden = false;
  }
}

async function createChat() {
  chatError.hidden = true;
  try {
    const data = await requestJson("/api/chats", { method: "POST" });
    activeChatId = data.chat.id;
    chatTitle.textContent = data.chat.title;
    showChatWelcome();
    await loadChatSessions();
  } catch (error) {
    chatError.textContent = error.message;
    chatError.hidden = false;
  }
}

async function loadEmails(reset) {
  if (loading) return;
  loading = true;
  listError.hidden = true;
  loadMoreButton.disabled = true;
  if (reset) {
    currentPage = 1;
    totalEmails = 0;
    emailList.replaceChildren();
    loadMoreButton.hidden = true;
    emailCount.textContent = "Loading emails…";
  }

  try {
    const params = new URLSearchParams({
      category: activeCategory,
      page: String(currentPage),
      sort: sortOrder.value,
    });
    const data = await requestJson(`/api/emails?${params}`);
    totalEmails = data.total;
    if (reset && data.total === 0) {
      addText(emailList, "div", "empty-state", "No emails in this category yet.");
    } else {
      for (const email of data.emails) emailList.append(createEmailCard(email));
    }
    emailCount.textContent = totalEmails === 1
      ? "1 email"
      : `${Math.min(currentPage * data.page_size, totalEmails)} of ${totalEmails} emails`;
    loadMoreButton.hidden = !data.has_more;
  } catch (error) {
    listError.textContent = error.message;
    listError.hidden = false;
    emailCount.textContent = "Could not load emails";
  } finally {
    loading = false;
    loadMoreButton.disabled = false;
  }
}

async function loadScrapeState() {
  scrapeError.hidden = true;
  scrapeUntil.textContent = "today";
  try {
    const state = await requestJson("/api/state");
    scrapeSince.value = state.suggested_since;
    scrapeSince.max = state.today;
    scrapeUntil.textContent = state.today;
    if (state.last_scraped_at) {
      lastScrapeInfo.textContent =
        `${formatDate(state.last_scraped_at)} · ${state.last_scraped_from} through ${state.last_scraped_until}`;
    } else {
      lastScrapeInfo.textContent =
        `No saved scrape checkpoint yet. Starting from ${state.suggested_since}.`;
    }
  } catch (error) {
    scrapeError.textContent = error.message;
    scrapeError.hidden = false;
    lastScrapeInfo.textContent = "Saved scrape progress is unavailable. See the error above.";
  }
}

async function pollScrapeStatus() {
  try {
    const status = await requestJson("/api/scrape/status");
    scrapeMessage.textContent = status.message || "";
    scrapeButtonElement.disabled = status.running;
    if (status.running) {
      window.setTimeout(pollScrapeStatus, 1500);
    } else if (status.state === "complete") {
      const result = status.result;
      scrapeResult.replaceChildren();
      addText(
        scrapeResult,
        "p",
        "",
        `${result.inserted} new emails saved · ${result.duplicates} already stored · ${result.vectorized} vectors created`,
      );
      scrapeResult.hidden = false;
      await loadScrapeState();
    } else if (status.state === "failed") {
      scrapeError.textContent = status.message;
      scrapeError.hidden = false;
    }
  } catch (error) {
    scrapeButtonElement.disabled = false;
    scrapeError.textContent = error.message;
    scrapeError.hidden = false;
  }
}

categoryButtons.forEach((button) => {
  button.addEventListener("click", () => {
    activeCategory = button.dataset.category;
    pageTitle.textContent = activeCategory;
    categoryButtons.forEach((item) => item.classList.toggle("active", item === button));
    briefButton.classList.remove("active");
    scrapeButton.classList.remove("active");
    chatButton.classList.remove("active");
    briefPage.hidden = true;
    mailPage.hidden = false;
    scrapePage.hidden = true;
    chatPage.hidden = true;
    loadEmails(true);
  });
});

briefButton.addEventListener("click", () => showView("brief"));
scrapeButton.addEventListener("click", () => showView("scrape"));
chatButton.addEventListener("click", () => showView("chat"));
newChatButton.addEventListener("click", createChat);
generateBriefButton.addEventListener("click", generateBrief);
sortOrder.addEventListener("change", () => loadEmails(true));
loadMoreButton.addEventListener("click", () => {
  currentPage += 1;
  loadEmails(false);
});

scrapeForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  scrapeError.hidden = true;
  scrapeResult.hidden = true;
  scrapeButtonElement.disabled = true;
  scrapeMessage.textContent = "Starting scrape…";
  try {
    await requestJson("/api/scrape", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ since: scrapeSince.value }),
    });
    pollScrapeStatus();
  } catch (error) {
    scrapeButtonElement.disabled = false;
    scrapeError.textContent = error.message;
    scrapeError.hidden = false;
  }
});

chatForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (sendingChatMessage) return;
  const message = chatInput.value.trim();
  if (!message) return;

  sendingChatMessage = true;
  chatSendButton.disabled = true;
  chatError.hidden = true;
  chatInput.value = "";
  if (!activeChatId) {
    try {
      const data = await requestJson("/api/chats", { method: "POST" });
      activeChatId = data.chat.id;
      chatTitle.textContent = data.chat.title;
      showChatWelcome();
    } catch (error) {
      chatInput.value = message;
      chatError.textContent = error.message;
      chatError.hidden = false;
      sendingChatMessage = false;
      chatSendButton.disabled = false;
      return;
    }
  }

  if (chatMessages.querySelector(".chat-welcome")) chatMessages.replaceChildren();
  addChatMessage("user", message);
  const pendingMessage = addChatMessage("assistant", "Thinking…", "pending");
  try {
    const data = await requestJson(`/api/chats/${encodeURIComponent(activeChatId)}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
    });
    pendingMessage.remove();
    addChatMessage("assistant", data.answer);
    await loadChatSessions();
  } catch (error) {
    pendingMessage.remove();
    chatError.textContent = error.message;
    chatError.hidden = false;
    chatInput.value = message;
  } finally {
    sendingChatMessage = false;
    chatSendButton.disabled = false;
    chatInput.focus();
  }
});

showView("brief");
