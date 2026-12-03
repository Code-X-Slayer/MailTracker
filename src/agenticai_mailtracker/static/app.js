const categoryButtons = [...document.querySelectorAll("[data-category]")];
const scrapeButton = document.querySelector("#open-scrape");
const chatButton = document.querySelector("#open-chat");
const pageTitle = document.querySelector("#page-title");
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
  const isScrape = view === "scrape";
  const isChat = view === "chat";
  mailPage.hidden = isScrape || isChat;
  scrapePage.hidden = !isScrape;
  chatPage.hidden = !isChat;
  categoryButtons.forEach((button) => button.classList.remove("active"));
  scrapeButton.classList.toggle("active", isScrape);
  chatButton.classList.toggle("active", isChat);
  if (isScrape) {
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

function addChatMessage(role, content, className = "") {
  const message = document.createElement("div");
  message.className = `chat-message ${role}${className ? ` ${className}` : ""}`;
  message.textContent = content;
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
    scrapeButton.classList.remove("active");
    chatButton.classList.remove("active");
    mailPage.hidden = false;
    scrapePage.hidden = true;
    chatPage.hidden = true;
    loadEmails(true);
  });
});

scrapeButton.addEventListener("click", () => showView("scrape"));
chatButton.addEventListener("click", () => showView("chat"));
newChatButton.addEventListener("click", createChat);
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

loadEmails(true);
