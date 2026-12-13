// Bandwise / IELTS.GG Complete Frontend Application Engine

// --- DOM References ---
const modal = document.querySelector("#practice-modal");
const modalClose = document.querySelector(".modal-close");
const menuToggle = document.querySelector(".menu-toggle");
const mainNav = document.querySelector("#main-nav");
const themeToggle = document.querySelector("#theme-toggle");
const toast = document.querySelector("#toast");
const authModal = document.querySelector("#auth-modal");
const authOpenButton = document.querySelector("#auth-open-button");
const authCloseButton = document.querySelector("#auth-close-button");
const authSignoutButton = document.querySelector("#auth-signout-button");
const authAccountLabel = document.querySelector("#auth-account-label");
const authTitle = document.querySelector("#auth-title");
const authDescription = document.querySelector("#auth-description");
const authFeedback = document.querySelector("#auth-feedback");
const authForms = {
  login: document.querySelector("#auth-login-form"),
  register: document.querySelector("#auth-register-form"),
  verify: document.querySelector("#auth-verify-form"),
  "reset-request": document.querySelector("#auth-reset-request-form"),
  "reset-confirm": document.querySelector("#auth-reset-confirm-form"),
};
let toastTimeout;
let lastFocusedElement;
let lastAuthFocusedElement;
let isAuthenticated = false;
let authenticatedEmail = "";

// --- State Variables ---
let currentView = "landing";
let practiceData = null;
let currentWritingPrompt = null;
let writingTimerInterval = null;
let writingTimerSeconds = 40 * 60;
let isWritingTimerRunning = false;

// Speaking state
let currentSpeakingPart = 1;
let currentSpeakingQuestionIdx = 0;
let isMicRecording = false;
let speechRecognitionInstance = null;
let speechDurationSeconds = 0;
let speechDurationInterval = null;
let cueTimerInterval = null;
let cueTimerSeconds = 60;

// Reading state
let readingTimerInterval = null;
let readingTimerSeconds = 20 * 60;
let isReadingSubmitted = false;
let userReadingAnswers = {};

// Listening state
let isListeningPlaying = false;
let listeningSynthUtterance = null;
let listeningAudioTimerInterval = null;
let listeningElapsedSeconds = 0;

// --- Theme Management ---
function setTheme(theme, persist = false) {
  const isDark = theme === "dark";
  document.documentElement.dataset.theme = isDark ? "dark" : "light";
  themeToggle.setAttribute("aria-pressed", String(isDark));
  themeToggle.setAttribute("aria-label", `Switch to ${isDark ? "light" : "dark"} mode`);
  themeToggle.title = `Switch to ${isDark ? "light" : "dark"} mode`;
  const metaTheme = document.querySelector('meta[name="theme-color"]');
  if (metaTheme) metaTheme.content = isDark ? "#111713" : "#f7f8f4";
  if (persist) localStorage.setItem("bandwise-theme", isDark ? "dark" : "light");
}

const savedTheme = localStorage.getItem("bandwise-theme");
setTheme(savedTheme === "dark" ? "dark" : "light");
themeToggle.addEventListener("click", () => {
  const nextTheme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  setTheme(nextTheme, true);
});

const csrfReady = fetch("/api/csrf")
  .then((response) => {
    if (!response.ok) throw new Error("Could not initialise request security.");
  });

async function apiFetch(url, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const requestOptions = { ...options, credentials: "same-origin" };
  if (!["GET", "HEAD", "OPTIONS", "TRACE"].includes(method)) {
    await csrfReady;
    const headers = new Headers(options.headers || {});
    const token = document.cookie.split("; ").find((cookie) => cookie.startsWith("csrftoken="));
    if (token) headers.set("X-CSRFToken", decodeURIComponent(token.split("=")[1]));
    requestOptions.headers = headers;
  }
  return fetch(url, requestOptions);
}

function updateAuthUI() {
  authOpenButton.hidden = isAuthenticated;
  authSignoutButton.hidden = !isAuthenticated;
  authAccountLabel.hidden = !isAuthenticated;
  authAccountLabel.textContent = authenticatedEmail;
}

function showAuthView(view, message = "") {
  const copy = {
    login: ["Sign in", "Sign in to continue to your secure account."],
    register: ["Create your account", "Verify your email to activate your account."],
    verify: ["Verify your email", "Enter the six-digit code we sent to your email address."],
    "reset-request": ["Recover your account", "We’ll send a one-time recovery code if an active account uses that email."],
    "reset-confirm": ["Choose a new password", "Enter the recovery code from your email and choose a new password."],
  }[view];
  if (!copy || !authForms[view]) return;
  authTitle.textContent = copy[0];
  authDescription.textContent = copy[1];
  authFeedback.textContent = message;
  authFeedback.hidden = !message;
  Object.entries(authForms).forEach(([name, form]) => { form.hidden = name !== view; });
  const firstInput = authForms[view].querySelector("input");
  if (firstInput) firstInput.focus();
}

function openAuthModal(view = "login", message = "") {
  lastAuthFocusedElement = document.activeElement;
  authModal.hidden = false;
  document.body.style.overflow = "hidden";
  showAuthView(view, message);
}

function closeAuthModal() {
  authModal.hidden = true;
  document.body.style.overflow = "";
  if (lastAuthFocusedElement instanceof HTMLElement) lastAuthFocusedElement.focus();
}

function authFormData(form) {
  return Object.fromEntries(new FormData(form).entries());
}

async function postAuth(url, payload) {
  const response = await apiFetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.error || "Account request failed.");
    error.status = response.status;
    throw error;
  }
  return data;
}

async function refreshAuthStatus() {
  try {
    const response = await fetch("/api/auth/status", { credentials: "same-origin" });
    if (!response.ok) throw new Error("Could not check account status.");
    const data = await response.json();
    isAuthenticated = Boolean(data.authenticated);
    authenticatedEmail = isAuthenticated ? data.email : "";
    updateAuthUI();
  } catch (error) {
    console.error("Could not load account status:", error);
  }
}

authOpenButton.addEventListener("click", () => openAuthModal());
authCloseButton.addEventListener("click", closeAuthModal);
authModal.addEventListener("click", (event) => {
  if (event.target === authModal) closeAuthModal();
});
document.querySelectorAll("[data-auth-view]").forEach((button) => {
  button.addEventListener("click", () => showAuthView(button.dataset.authView));
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !authModal.hidden) closeAuthModal();
});

authForms.login.addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const result = await postAuth("/api/auth/login", authFormData(authForms.login));
    isAuthenticated = true;
    authenticatedEmail = result.email;
    updateAuthUI();
    closeAuthModal();
    authForms.login.reset();
    showToast("Signed in successfully.");
  } catch (error) {
    showAuthView("login", error.message);
  }
});

authForms.register.addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = authFormData(authForms.register);
  try {
    await postAuth("/api/auth/register", payload);
    authForms.register.reset();
    authForms.verify.elements.email.value = payload.email;
    showAuthView("verify", "Check your inbox for your verification code.");
  } catch (error) {
    if (error.status === 503) {
      authForms.register.reset();
      authForms.verify.elements.email.value = payload.email;
      showAuthView("verify", error.message);
      return;
    }
    showAuthView("register", error.message);
  }
});

authForms.verify.addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const result = await postAuth("/api/auth/verify-email", authFormData(authForms.verify));
    isAuthenticated = true;
    authenticatedEmail = result.email;
    updateAuthUI();
    closeAuthModal();
    authForms.verify.reset();
    showToast("Email verified. You’re signed in.");
  } catch (error) {
    showAuthView("verify", error.message);
  }
});

document.querySelector("#auth-resend-verification").addEventListener("click", async () => {
  try {
    await postAuth("/api/auth/resend-verification", {
      email: authForms.verify.elements.email.value,
    });
    showAuthView("verify", "If the account needs verification, a new code will be sent.");
  } catch (error) {
    showAuthView("verify", error.message);
  }
});

authForms["reset-request"].addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = authFormData(authForms["reset-request"]);
  try {
    const result = await postAuth("/api/auth/password-reset", payload);
    authForms["reset-confirm"].elements.email.value = payload.email;
    showAuthView("reset-confirm", result.message);
  } catch (error) {
    showAuthView("reset-request", error.message);
  }
});

document.querySelector("#auth-resend-reset").addEventListener("click", async () => {
  try {
    const result = await postAuth("/api/auth/password-reset", {
      email: authForms["reset-confirm"].elements.email.value,
    });
    showAuthView("reset-confirm", result.message);
  } catch (error) {
    showAuthView("reset-confirm", error.message);
  }
});

authForms["reset-confirm"].addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await postAuth("/api/auth/password-reset/confirm", authFormData(authForms["reset-confirm"]));
    authForms["reset-confirm"].reset();
    isAuthenticated = false;
    authenticatedEmail = "";
    updateAuthUI();
    showAuthView("login", "Password reset. Sign in with your new password.");
  } catch (error) {
    showAuthView("reset-confirm", error.message);
  }
});

authSignoutButton.addEventListener("click", async () => {
  document.dispatchEvent(new Event("bandwise:speaking-view-pause"));
  try {
    await postAuth("/api/auth/logout", {});
    isAuthenticated = false;
    authenticatedEmail = "";
    updateAuthUI();
    showToast("Signed out.");
  } catch (error) {
    showToast(error.message);
  }
});

refreshAuthStatus();

function showToast(message) {
  toast.textContent = message;
  toast.classList.add("is-visible");
  window.clearTimeout(toastTimeout);
  toastTimeout = window.setTimeout(() => toast.classList.remove("is-visible"), 3200);
}

function getCoachJoke(skill, index = 0) {
  const jokes = {
    writing: [
      "Why did the essay bring a ladder? It wanted to raise its argument.",
      "My conclusion wanted the last word. It got one sentence and a gold star.",
    ],
    speaking: [
      "Why did the cue card bring a stopwatch? It wanted every second to count.",
      "A good answer can pause for a breath; it isn't a speaking sprint.",
    ],
    reading: [
      "I asked the passage for a hint. It said, “Read between the lines.” Very literary.",
      "NOT GIVEN is the passage's way of saying, “That theory is on you, detective.”",
    ],
    listening: [
      "The audio didn't ghost you; it just said the answer once.",
      "My ears did a listening workout. They can skip the gym today.",
    ],
  };
  const choices = jokes[skill] || jokes.speaking;
  return choices[Math.abs(Number(index) || 0) % choices.length];
}

// --- View Router & Navigation ---
function switchView(viewName) {
  if (currentView === "speaking" && viewName !== "speaking") {
    document.dispatchEvent(new Event("bandwise:speaking-view-pause"));
  }
  if (currentView === "reading" && viewName !== "reading") {
    document.dispatchEvent(new Event("bandwise:reading-view-leave"));
  }
  if (currentView === "listening" && viewName !== "listening") {
    document.dispatchEvent(new Event("bandwise:listening-view-leave"));
  }
  currentView = viewName;

  document.querySelectorAll(".view-panel").forEach((panel) => {
    const isTarget = panel.id === `view-${viewName}`;
    panel.hidden = !isTarget;
    panel.classList.toggle("is-active", isTarget);
  });

  document.querySelectorAll(".nav-link").forEach((link) => {
    link.classList.toggle("is-active", link.dataset.view === viewName);
  });

  if (mainNav.classList.contains("is-open")) {
    menuToggle.setAttribute("aria-expanded", "false");
    mainNav.classList.remove("is-open");
  }

  window.scrollTo({ top: 0, behavior: "smooth" });

  if (viewName === "dashboard") {
    renderDashboard();
  } else if (viewName === "planner") {
    generateAndRenderPlan();
  } else if (viewName === "reading") {
    document.dispatchEvent(new Event("bandwise:reading-view-enter"));
  }
}

document.querySelectorAll("[data-view]").forEach((elem) => {
  elem.addEventListener("click", (e) => {
    const target = elem.dataset.view;
    if (target) {
      e.preventDefault();
      switchView(target);
    }
  });
});

// Mobile menu toggle
menuToggle.addEventListener("click", () => {
  const isExpanded = menuToggle.getAttribute("aria-expanded") === "true";
  menuToggle.setAttribute("aria-expanded", String(!isExpanded));
  mainNav.classList.toggle("is-open", !isExpanded);
});

// --- Practice Modal & Quick Launch ---
function openPractice() {
  lastFocusedElement = document.activeElement;
  modal.hidden = false;
  document.body.style.overflow = "hidden";
  const firstBtn = modal.querySelector("[data-modal-skill]");
  if (firstBtn) firstBtn.focus();
}

function closePractice() {
  modal.hidden = true;
  document.body.style.overflow = "";
  if (lastFocusedElement instanceof HTMLElement) lastFocusedElement.focus();
}

document.querySelectorAll("[data-open-practice]").forEach((button) => {
  button.addEventListener("click", openPractice);
});

modalClose.addEventListener("click", closePractice);
modal.addEventListener("click", (event) => {
  if (event.target === modal) closePractice();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !modal.hidden) closePractice();
});

document.querySelectorAll("[data-modal-skill], [data-skill]").forEach((button) => {
  button.addEventListener("click", () => {
    const skill = (button.dataset.modalSkill || button.dataset.skill || "").toLowerCase();
    closePractice();
    if (skill === "listening") switchView("listening");
    else if (skill === "reading") switchView("reading");
    else if (skill === "writing") switchView("writing");
    else if (skill === "speaking") switchView("speaking");
    else switchView("landing");
  });
});

document.querySelectorAll(".exam-option").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".exam-option").forEach((option) => {
      const selected = option === button;
      option.classList.toggle("is-active", selected);
      option.setAttribute("aria-pressed", String(selected));
    });
    showToast(`${button.dataset.exam} test mode active.`);
  });
});

// Testimonial slider
const testimonialTrack = document.querySelector("#testimonial-track");
const testimonialDots = [...document.querySelectorAll(".slider-dot")];
let activeStory = 0;

function showStory(index) {
  if (!testimonialTrack) return;
  activeStory = (index + testimonialDots.length) % testimonialDots.length;
  const isMobile = window.matchMedia("(max-width: 680px)").matches;
  testimonialTrack.style.transform = isMobile ? `translateX(-${activeStory * 100}%)` : "";
  testimonialDots.forEach((dot, dotIndex) => {
    const selected = dotIndex === activeStory;
    dot.classList.toggle("is-active", selected);
    if (selected) dot.setAttribute("aria-current", "true");
    else dot.removeAttribute("aria-current");
  });
}

const prevBtn = document.querySelector("#testimonial-prev");
const nextBtn = document.querySelector("#testimonial-next");
if (prevBtn) prevBtn.addEventListener("click", () => showStory(activeStory - 1));
if (nextBtn) nextBtn.addEventListener("click", () => showStory(activeStory + 1));
testimonialDots.forEach((dot, index) => dot.addEventListener("click", () => showStory(index)));
window.addEventListener("resize", () => showStory(activeStory));

// --- Subscription & Payments ---
const paymentNote = document.querySelector("#payment-note");
const checkoutButton = document.querySelector("#checkout-button");
const checkoutProductName = document.querySelector("#checkout-product-name");
const checkoutProductDesc = document.querySelector("#checkout-product-desc");
const paymentModeBadge = document.querySelector("#payment-mode-badge");
const memberPill = document.querySelector("#member-pill");
const memberPillText = document.querySelector("#member-pill-text");
const checkoutStatusBar = document.querySelector("#checkout-status-bar");
const statusTitle = document.querySelector("#status-title");
const statusDesc = document.querySelector("#status-desc");
const resetSubBtn = document.querySelector("#reset-sub-btn");

let serverPlans = {};
let selectedPlanId = "pro_monthly";

function getLocalSubscription() {
  try {
    const raw = localStorage.getItem("bandwise_subscription");
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function setLocalSubscription(sub) {
  try {
    localStorage.setItem("bandwise_subscription", JSON.stringify(sub));
    updateSubscriptionUI();
  } catch (err) {
    console.error("Failed to save subscription:", err);
  }
}

function clearLocalSubscription() {
  localStorage.removeItem("bandwise_subscription");
  updateSubscriptionUI();
}

function updateSubscriptionUI() {
  const sub = getLocalSubscription();
  if (sub && sub.active) {
    if (memberPill) {
      memberPill.style.display = "inline-flex";
      memberPillText.textContent = sub.planId === "vip_quarterly" ? "VIP Member" : "PRO Member";
    }
    if (checkoutStatusBar) {
      checkoutStatusBar.style.display = "flex";
      statusTitle.textContent = `${sub.planName || "PRO Prep"} Active`;
      statusDesc.textContent = sub.isSandbox
        ? "Unlocked via Instant Sandbox Mode. Full test features available."
        : "Your Stripe subscription is active. All premium features unlocked.";
    }
    if (checkoutButton) {
      checkoutButton.textContent = "Switch or Extend Plan";
    }
  } else {
    if (memberPill) memberPill.style.display = "none";
    if (checkoutStatusBar) checkoutStatusBar.style.display = "none";
    if (checkoutButton) {
      checkoutButton.innerHTML = 'Continue to secure checkout <span class="button-arrow" aria-hidden="true">↗</span>';
    }
  }
}

if (resetSubBtn) {
  resetSubBtn.addEventListener("click", () => {
    clearLocalSubscription();
    showToast("Subscription reset. You are now on Starter free.");
  });
}

function selectPlan(planId) {
  selectedPlanId = planId;
  document.querySelectorAll(".pricing-card").forEach((card) => {
    card.classList.toggle("is-selected", card.dataset.plan === planId);
  });

  if (planId === "starter") {
    checkoutProductName.textContent = "Free Starter Plan · $0 forever";
    if (checkoutProductDesc) checkoutProductDesc.textContent = "Includes 1 evaluation per skill. No credit card required.";
    checkoutButton.innerHTML = 'Start Free Practice <span class="button-arrow" aria-hidden="true">↗</span>';
    return;
  }

  const plan = serverPlans[planId];
  if (plan) {
    const amountStr = plan.unitAmount === 0 ? "$0" : `$${(plan.unitAmount / 100).toFixed(2)}`;
    const intervalStr = plan.recurring ? ` / ${plan.recurring.interval}` : " · one-time";
    checkoutProductName.textContent = `${plan.name} · ${amountStr}${intervalStr}`;
    if (checkoutProductDesc) {
      checkoutProductDesc.textContent = planId === "vip_quarterly"
        ? "One-time payment for 3 months full access. No automatic renewal."
        : "Cancel anytime from your account settings.";
    }
  }
  checkoutButton.innerHTML = `Get ${planId === "vip_quarterly" ? "VIP Access" : "Pro Prep"} <span class="button-arrow" aria-hidden="true">↗</span>`;
}

document.querySelectorAll("[data-select-plan]").forEach((button) => {
  button.addEventListener("click", (e) => {
    e.stopPropagation();
    const planId = button.dataset.selectPlan;
    if (planId === "starter") {
      setLocalSubscription({ active: false, planId: "starter", planName: "Free Starter" });
      showToast("Starter plan selected! Ready to practice.");
      return;
    }
    selectPlan(planId);
    const checkoutEl = document.querySelector("#checkout-panel");
    if (checkoutEl) checkoutEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
  });
});

document.querySelectorAll(".pricing-card").forEach((card) => {
  card.addEventListener("click", () => {
    const planId = card.dataset.plan;
    if (planId) selectPlan(planId);
  });
});

async function loadCheckoutDetails() {
  try {
    const response = await fetch("/api/checkout-details");
    const details = await response.json();
    if (!response.ok) throw new Error(details.error || "Unable to load plan details.");

    serverPlans = details.plans || {};
    if (paymentModeBadge) {
      if (details.isLiveStripe) {
        paymentModeBadge.textContent = "⚡ Live Stripe Checkout";
        paymentModeBadge.style.background = "#edf8d2";
        paymentModeBadge.style.color = "#3b5a15";
      } else {
        paymentModeBadge.textContent = "🛡️ Sandbox Mode (Test without live card)";
        paymentModeBadge.style.background = "#eef3fa";
        paymentModeBadge.style.color = "#2b5687";
      }
    }
    selectPlan(selectedPlanId);
    checkoutButton.disabled = false;
  } catch (error) {
    selectPlan(selectedPlanId);
    checkoutButton.disabled = false;
  }
}

if (checkoutButton) {
  checkoutButton.addEventListener("click", async () => {
    if (selectedPlanId === "starter") {
      showToast("You're on the free Starter plan! Pick a skill to start practicing.");
      openPractice();
      return;
    }

    checkoutButton.disabled = true;
    checkoutButton.textContent = "Preparing secure checkout…";

    try {
      const response = await apiFetch("/api/create-checkout-session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ planId: selectedPlanId }),
      });
      const session = await response.json();
      if (!response.ok) throw new Error(session.error || "Could not start checkout.");
      if (!session.url) throw new Error("Server did not return a checkout link.");
      window.location.assign(session.url);
    } catch (error) {
      paymentNote.textContent = error.message;
      checkoutButton.disabled = false;
      selectPlan(selectedPlanId);
    }
  });
}

async function verifyCheckoutReturn() {
  const url = new URL(window.location.href);
  const sessionId = url.searchParams.get("session_id");
  const returnPlan = url.searchParams.get("plan") || "pro_monthly";

  if (url.searchParams.get("checkout") === "cancelled") {
    paymentNote.textContent = "Checkout was canceled. No charges were made.";
    showToast("Checkout canceled. You can try again anytime.");
    url.searchParams.delete("checkout");
    history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
    return;
  }
  if (!sessionId) return;

  try {
    const response = await fetch(`/api/checkout-session?session_id=${encodeURIComponent(sessionId)}&plan=${encodeURIComponent(returnPlan)}`);
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Unable to verify payment.");

    if (["paid", "no_payment_required"].includes(result.paymentStatus)) {
      setLocalSubscription({
        active: true,
        planId: result.planId || returnPlan,
        planName: result.planName || "Pro Prep",
        email: result.customerEmail || "subscriber@bandwise.com",
        isSandbox: Boolean(result.isSandbox),
        activatedAt: new Date().toISOString(),
      });
      paymentNote.textContent = "🎉 Payment confirmed! Your PRO membership is now active.";
      showToast(`🎉 Welcome to ${result.planName || "Pro Prep"}! All IELTS features unlocked.`);
    }
  } catch (error) {
    paymentNote.textContent = error.message;
  } finally {
    url.searchParams.delete("session_id");
    url.searchParams.delete("plan");
    url.searchParams.delete("sandbox");
    history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
  }
}

// --- Data Fetcher ---
async function fetchPracticeData() {
  try {
    const res = await fetch("/api/practice/data");
    practiceData = await res.json();
    initWritingStudio();
    initSpeakingRoom();
    initReadingLab();
    initListeningLab();
  } catch (err) {
    console.error("Failed to fetch practice data:", err);
  }
}

// ========================================================
// 1. WRITING STUDIO IMPLEMENTATION
// ========================================================
function initWritingStudio() {
  if (!practiceData?.writing) return;

  const topicSelect = document.querySelector("#writing-topic-select");
  const promptText = document.querySelector("#writing-prompt-text");
  const typeBadge = document.querySelector("#writing-type-badge");
  const minWordsBadge = document.querySelector("#writing-minwords-badge");
  const textarea = document.querySelector("#writing-input");
  const wordCountDisplay = document.querySelector("#word-count-display");
  const wordCountStatus = document.querySelector("#word-count-status");
  const submitBtn = document.querySelector("#writing-submit-btn");
  const sampleBtn = document.querySelector("#writing-sample-btn");
  const clearBtn = document.querySelector("#writing-clear-btn");
  const timerDisplay = document.querySelector("#writing-timer");
  const timerToggle = document.querySelector("#writing-timer-toggle");
  const timerReset = document.querySelector("#writing-timer-reset");

  function loadPrompt(promptId) {
    currentWritingPrompt = practiceData.writing.find((w) => w.id === promptId) || practiceData.writing[0];
    if (!currentWritingPrompt) return;

    promptText.innerHTML = `<strong>${currentWritingPrompt.title}</strong><p style="margin-top:8px;">${currentWritingPrompt.prompt.replace(/\n/g, "<br>")}</p>`;
    typeBadge.textContent = currentWritingPrompt.type;
    minWordsBadge.textContent = `Min ${currentWritingPrompt.minWords} words`;
    writingTimerSeconds = currentWritingPrompt.timeLimitMinutes * 60;
    updateWritingTimerDisplay();
    updateWordCount();
  }

  topicSelect.addEventListener("change", (e) => loadPrompt(e.target.value));
  loadPrompt(topicSelect.value);

  function updateWordCount() {
    const text = textarea.value.trim();
    const words = text ? text.split(/\s+/).filter(Boolean) : [];
    const count = words.length;
    wordCountDisplay.innerHTML = `<b>${count}</b> words`;

    const min = currentWritingPrompt?.minWords || 250;
    if (count < min) {
      wordCountStatus.textContent = `${min - count} words remaining`;
      wordCountStatus.className = "status-under";
    } else {
      wordCountStatus.textContent = "✓ Minimum word count met";
      wordCountStatus.className = "status-met";
    }
  }
  textarea.addEventListener("input", updateWordCount);

  function updateWritingTimerDisplay() {
    const mins = String(Math.floor(writingTimerSeconds / 60)).padStart(2, "0");
    const secs = String(writingTimerSeconds % 60).padStart(2, "0");
    timerDisplay.textContent = `${mins}:${secs}`;
  }

  timerToggle.addEventListener("click", () => {
    isWritingTimerRunning = !isWritingTimerRunning;
    timerToggle.textContent = isWritingTimerRunning ? "⏸" : "▶";
    if (isWritingTimerRunning) {
      writingTimerInterval = setInterval(() => {
        if (writingTimerSeconds > 0) {
          writingTimerSeconds--;
          updateWritingTimerDisplay();
        } else {
          clearInterval(writingTimerInterval);
          isWritingTimerRunning = false;
          timerToggle.textContent = "▶";
          showToast("Time is up for this writing session!");
        }
      }, 1000);
    } else {
      clearInterval(writingTimerInterval);
    }
  });

  timerReset.addEventListener("click", () => {
    clearInterval(writingTimerInterval);
    isWritingTimerRunning = false;
    timerToggle.textContent = "▶";
    writingTimerSeconds = (currentWritingPrompt?.timeLimitMinutes || 40) * 60;
    updateWritingTimerDisplay();
  });

  sampleBtn.addEventListener("click", () => {
    const modelBox = document.querySelector("#writing-model-box");
    const modelText = document.querySelector("#writing-model-text");
    if (!currentWritingPrompt?.modelAnswer) return;

    const isHidden = modelBox.style.display === "none";
    modelBox.style.display = isHidden ? "block" : "none";
    modelText.textContent = currentWritingPrompt.modelAnswer;
    sampleBtn.textContent = isHidden ? "Hide Sample Answer" : "View sample answer ✦";
  });

  clearBtn.addEventListener("click", () => {
    if (textarea.value && confirm("Clear your essay draft?")) {
      textarea.value = "";
      updateWordCount();
    }
  });

  submitBtn.addEventListener("click", async () => {
    const text = textarea.value.trim();
    if (text.length < 25) {
      showToast("Please write at least a few sentences before evaluating.");
      return;
    }

    submitBtn.disabled = true;
    submitBtn.textContent = "Reviewing your essay…";

    try {
      const res = await apiFetch("/api/ai/evaluate-writing", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, promptId: currentWritingPrompt.id }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Evaluation failed.");

      renderWritingReport(data.evaluation);
      saveScoreRecord("Writing", data.evaluation.overallBand);
      showToast(`Writing practice estimate ready: ${data.evaluation.overallBand}`);
    } catch (err) {
      showToast(err.message);
    } finally {
      submitBtn.disabled = false;
      submitBtn.innerHTML = 'Get writing feedback <span class="button-arrow">↗</span>';
    }
  });

  // Interactive Mentor Q&A
  const mentorAskBtn = document.querySelector("#mentor-ask-btn");
  const mentorQuestionInput = document.querySelector("#mentor-question-input");
  const mentorAnswerBox = document.querySelector("#mentor-answer-box");
  const mentorAnswerText = document.querySelector("#mentor-answer-text");

  if (mentorAskBtn && mentorQuestionInput) {
    async function handleAskMentor() {
      const question = mentorQuestionInput.value.trim();
      if (!question) {
        showToast("Please enter a question for your IELTS mentor.");
        return;
      }
      mentorAskBtn.disabled = true;
      mentorAskBtn.textContent = "Asking Mentor…";
      try {
        const essayContext = textarea.value.trim();
        const res = await apiFetch("/api/ai/ask-mentor", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ question, context: essayContext }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Mentor query failed.");
        mentorAnswerText.textContent = data.answer;
        mentorAnswerBox.style.display = "block";
        mentorAnswerBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
      } catch (err) {
        showToast(err.message);
      } finally {
        mentorAskBtn.disabled = false;
        mentorAskBtn.textContent = "Ask Mentor ↗";
      }
    }

    mentorAskBtn.addEventListener("click", handleAskMentor);
    mentorQuestionInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        handleAskMentor();
      }
    });
  }
}

function renderWritingReport(evalData) {
  const report = document.querySelector("#writing-report");
  report.style.display = "block";

  document.querySelector("#writing-overall-band").textContent = evalData.overallBand.toFixed(1);
  document.querySelector("#writing-coach-summary").textContent = evalData.coachSummary;
  document.querySelector("#writing-coach-joke").textContent = getCoachJoke("writing", evalData.metrics.wordCount);
  document.querySelector("#score-tr").textContent = evalData.criteria.taskResponse.score.toFixed(1);
  document.querySelector("#feedback-tr").textContent = evalData.criteria.taskResponse.feedback;

  document.querySelector("#score-cc").textContent = evalData.criteria.coherenceCohesion.score.toFixed(1);
  document.querySelector("#feedback-cc").textContent = evalData.criteria.coherenceCohesion.feedback;

  document.querySelector("#score-lr").textContent = evalData.criteria.lexicalResource.score.toFixed(1);
  document.querySelector("#feedback-lr").textContent = evalData.criteria.lexicalResource.feedback;

  document.querySelector("#score-gra").textContent = evalData.criteria.grammaticalRange.score.toFixed(1);
  document.querySelector("#feedback-gra").textContent = evalData.criteria.grammaticalRange.feedback;

  // Master Examiner Mentor Letter
  const mentorNoteEl = document.querySelector("#writing-mentor-note");
  if (mentorNoteEl) {
    mentorNoteEl.textContent = evalData.mentorNote || "Keep focusing on varied academic collocations and paragraph unity.";
  }

  // Paragraph-by-Paragraph Clinic
  const clinicList = document.querySelector("#paragraph-clinic-list");
  if (clinicList) {
    clinicList.innerHTML = "";
    if (evalData.paragraphClinic && evalData.paragraphClinic.length) {
      evalData.paragraphClinic.forEach((item) => {
        const itemDiv = document.createElement("div");
        itemDiv.className = "clinic-item";
        const clinicHeader = document.createElement("div");
        clinicHeader.className = "clinic-header";
        const role = document.createElement("span");
        role.className = "clinic-role";
        role.textContent = `Paragraph ${item.paragraphIndex}: ${item.role}`;
        const count = document.createElement("span");
        count.className = "clinic-count";
        count.textContent = `${item.wordCount} words`;
        clinicHeader.append(role, count);

        const quote = document.createElement("div");
        quote.className = "clinic-student-quote";
        quote.textContent = `"${item.originalText}"`;

        const mentorNote = document.createElement("div");
        mentorNote.className = "clinic-mentor-note";
        const mentorLabel = document.createElement("strong");
        mentorLabel.textContent = "IELTS coach note: ";
        mentorNote.append(mentorLabel, document.createTextNode(item.mentorFeedback || item.feedback));

        const rewrite = (item.mentorBand9Rewrite || item.modelRewrite || "").trim();
        itemDiv.append(clinicHeader, quote, mentorNote);
        if (rewrite) {
          const toggleBtn = document.createElement("button");
          toggleBtn.className = "clinic-toggle-rewrite-btn";
          toggleBtn.type = "button";
          toggleBtn.textContent = "View revision example ▾";
          const rewriteBox = document.createElement("div");
          rewriteBox.className = "clinic-rewrite-box";
          rewriteBox.style.display = "none";
          const rewriteLabel = document.createElement("strong");
          rewriteLabel.textContent = "Revision example:";
          const rewriteText = document.createElement("em");
          rewriteText.textContent = `"${rewrite}"`;
          rewriteBox.append(rewriteLabel, document.createElement("br"), rewriteText);
          toggleBtn.addEventListener("click", () => {
            const isHidden = rewriteBox.style.display === "none";
            rewriteBox.style.display = isHidden ? "block" : "none";
            toggleBtn.textContent = isHidden ? "Hide revision example ▴" : "View revision example ▾";
          });
          itemDiv.append(toggleBtn, rewriteBox);
        }
        clinicList.appendChild(itemDiv);
      });
    } else {
      clinicList.innerHTML = `<p style="font-size:12px; color:#556258;">Write at least 2 full paragraphs to generate the paragraph-by-paragraph clinic.</p>`;
    }
  }

  const suggestionsList = document.querySelector("#writing-suggestions-list");
  suggestionsList.innerHTML = "";
  if (evalData.suggestions && evalData.suggestions.length) {
    evalData.suggestions.forEach((s) => {
      const item = document.createElement("div");
      item.className = "suggestion-item";
      const label = document.createElement("strong");
      label.textContent = `${s.type.toUpperCase()}: `;
      item.append(label, document.createTextNode(s.message));
      if (s.improved) {
        const suggestion = document.createElement("span");
        suggestion.className = "suggestion-diff";
        suggestion.textContent = `Suggestion: ${s.improved}`;
        item.append(document.createElement("br"), suggestion);
      }
      suggestionsList.appendChild(item);
    });
  } else {
    suggestionsList.innerHTML = `<p style="font-size:12px; color:#556258;">No critical structural errors found. Good paragraph coherence.</p>`;
  }

  report.scrollIntoView({ behavior: "smooth", block: "start" });
}

// ========================================================
// 2. SPEAKING ROOM IMPLEMENTATION
// ========================================================
function initSpeakingRoom() {
  if (!practiceData?.speaking) return;

  const test = practiceData.speaking[0];
  const questionText = document.querySelector("#examiner-question-text");
  const speakBtn = document.querySelector("#examiner-speak-btn");
  const wave = document.querySelector("#examiner-wave");
  const micBtn = document.querySelector("#mic-toggle-btn");
  const micLabel = document.querySelector("#mic-status-label");
  const transcriptInput = document.querySelector("#speaking-transcript-input");
  const nextBtn = document.querySelector("#next-question-btn");
  const evalBtn = document.querySelector("#speaking-evaluate-btn");
  const startSessionBtn = document.querySelector("#start-speaking-session-btn");
  const endSessionBtn = document.querySelector("#end-speaking-session-btn");
  const askForm = document.querySelector("#speaking-ask-form");
  const askInput = document.querySelector("#speaking-ask-input");
  const askButton = document.querySelector("#speaking-ask-btn");
  const cueBox = document.querySelector("#cue-card-box");
  const cueTimerVal = document.querySelector("#cue-timer-val");
  const cueTimerBtn = document.querySelector("#cue-timer-btn");
  const cueSpeakingTimerVal = document.querySelector("#cue-speaking-timer-val");
  const modeButtons = [...document.querySelectorAll("[data-speaking-mode]")];
  const modeDescription = document.querySelector("#speaking-mode-description");
  const partButtons = [...document.querySelectorAll(".part-pill")];
  const partNavigation = document.querySelector(".speaking-parts-nav");
  const conversationLog = document.querySelector("#speaking-chat-log");

  const coachingCard = document.querySelector("#live-coaching-card");
  const coachingReaction = document.querySelector("#coaching-reaction");
  const coachingJoke = document.querySelector("#speaking-coach-joke");
  const examinerStatusText = document.querySelector("#examiner-status-text");

  let speakingSessionAnswers = [];
  let speakingMode = "guided";
  let speakingSessionStarted = false;
  let totalSpeechSeconds = 0;
  let cueSpeakingTimerSeconds = 120;
  let isSpeakingComplete = false;
  let pendingPartTransition = null;
  let activeSpeechUtterance = null;
  let lastTurnEvaluation = null;
  let liveSocket = null;
  let liveMediaStream = null;
  let liveAudioContext = null;
  let liveAudioProcessor = null;
  let liveMicEnabled = false;
  let liveMicMutedByUser = false;
  let liveMicPhaseAllowsAudio = true;
  let liveOutputContext = null;
  let liveOutputStartTime = 0;
  const liveOutputSources = new Set();
  let liveCandidateDraft = "";
  let liveTimerInterval = null;

  function stopLiveCapture() {
    liveMicEnabled = false;
    if (liveAudioProcessor) {
      liveAudioProcessor.disconnect();
      liveAudioProcessor.onaudioprocess = null;
      liveAudioProcessor = null;
    }
    if (liveAudioContext) {
      liveAudioContext.close().catch((error) => console.warn("Could not close the microphone audio context:", error));
      liveAudioContext = null;
    }
    if (liveMediaStream) {
      liveMediaStream.getTracks().forEach((track) => track.stop());
      liveMediaStream = null;
    }
  }

  function updateLiveMicState() {
    liveMicEnabled = liveMicPhaseAllowsAudio && !liveMicMutedByUser;
    micBtn.classList.toggle("is-recording", liveMicEnabled);
    micLabel.textContent = liveMicMutedByUser
      ? "Muted — Click to Unmute"
      : liveMicPhaseAllowsAudio
        ? "Listening… Click to Mute"
        : "Preparing… audio not sent";
  }

  function stopLivePlayback() {
    clearLivePlaybackQueue();
    if (liveOutputContext) {
      liveOutputContext.close().catch((error) => console.warn("Could not close examiner audio:", error));
      liveOutputContext = null;
      liveOutputStartTime = 0;
    }
    wave.classList.remove("is-speaking");
  }

  function clearLivePlaybackQueue() {
    for (const source of liveOutputSources) source.stop();
    liveOutputSources.clear();
    if (liveOutputContext) liveOutputStartTime = liveOutputContext.currentTime;
    wave.classList.remove("is-speaking");
  }

  function startLiveCapture(stream) {
    const AudioContext = window.AudioContext || window.webkitAudioContext;
    if (!AudioContext) throw new Error("This browser does not support live audio.");
    liveMediaStream = stream;
    try {
      liveAudioContext = new AudioContext({ sampleRate: 16000 });
    } catch (error) {
      console.warn("Requested microphone sample rate is unavailable; resampling input:", error);
      liveAudioContext = new AudioContext();
    }
    const source = liveAudioContext.createMediaStreamSource(stream);
    liveAudioProcessor = liveAudioContext.createScriptProcessor(2048, 1, 1);
    const silentOutput = liveAudioContext.createGain();
    silentOutput.gain.value = 0;
    liveMicMutedByUser = false;
    liveMicPhaseAllowsAudio = true;
    updateLiveMicState();

    liveAudioProcessor.onaudioprocess = (event) => {
      if (!liveMicEnabled || !liveSocket || liveSocket.readyState !== WebSocket.OPEN) return;
      const input = event.inputBuffer.getChannelData(0);
      const ratio = liveAudioContext.sampleRate / 16000;
      const outputLength = Math.floor(input.length / ratio);
      const pcm = new Int16Array(outputLength);
      for (let index = 0; index < outputLength; index++) {
        const start = Math.floor(index * ratio);
        const end = Math.min(input.length, Math.max(start + 1, Math.floor((index + 1) * ratio)));
        let total = 0;
        for (let sourceIndex = start; sourceIndex < end; sourceIndex++) total += input[sourceIndex];
        const sample = Math.max(-1, Math.min(1, total / (end - start)));
        pcm[index] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
      }
      liveSocket.send(pcm.buffer);
    };

    source.connect(liveAudioProcessor);
    liveAudioProcessor.connect(silentOutput);
    silentOutput.connect(liveAudioContext.destination);
    liveAudioContext.resume().catch((error) => console.warn("Could not resume microphone audio:", error));
  }

  function startLiveTimer(seconds, target, onComplete) {
    window.clearInterval(liveTimerInterval);
    let remaining = seconds;
    const render = () => {
      const minutes = String(Math.floor(remaining / 60)).padStart(2, "0");
      const rest = String(remaining % 60).padStart(2, "0");
      target.textContent = `${minutes}:${rest}`;
    };
    render();
    liveTimerInterval = window.setInterval(() => {
      remaining--;
      render();
      if (remaining <= 0) {
        window.clearInterval(liveTimerInterval);
        liveTimerInterval = null;
        if (onComplete) onComplete();
      }
    }, 1000);
  }

  function setLivePart(partNumber) {
    currentSpeakingPart = partNumber;
    partButtons.forEach((button) => {
      const selected = Number(button.dataset.speakingPart) === partNumber;
      button.classList.toggle("is-active", selected);
      button.disabled = true;
    });
  }

  function playLiveAudio(base64Audio) {
    const AudioContext = window.AudioContext || window.webkitAudioContext;
    if (!AudioContext) return;
    if (!liveOutputContext) liveOutputContext = new AudioContext();
    liveOutputContext.resume().catch((error) => console.warn("Could not resume examiner audio:", error));
    const binary = atob(base64Audio);
    const samples = new Int16Array(binary.length / 2);
    for (let index = 0; index < samples.length; index++) {
      samples[index] = (binary.charCodeAt(index * 2 + 1) << 8) | binary.charCodeAt(index * 2);
    }
    const audio = liveOutputContext.createBuffer(1, samples.length, 24000);
    const channel = audio.getChannelData(0);
    for (let index = 0; index < samples.length; index++) channel[index] = samples[index] / 32768;
    const source = liveOutputContext.createBufferSource();
    source.buffer = audio;
    source.onended = () => liveOutputSources.delete(source);
    source.connect(liveOutputContext.destination);
    const startAt = Math.max(liveOutputContext.currentTime, liveOutputStartTime);
    liveOutputSources.add(source);
    source.start(startAt);
    liveOutputStartTime = startAt + audio.duration;
  }

  function startLiveExam() {
    if (!isAuthenticated) {
      openAuthModal("login", "Sign in or create an account to start a live speaking exam.");
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      showToast("Microphone access is unavailable in this browser. Use Guided Practice instead.");
      return;
    }
    liveMicMutedByUser = false;
    liveMicPhaseAllowsAudio = true;
    micBtn.disabled = false;
    liveSocket = null;
    speakingSessionStarted = true;
    endSessionBtn.disabled = false;
    evalBtn.hidden = true;
    startSessionBtn.disabled = true;
    setModeUI();
    examinerStatusText.textContent = "Requesting microphone permission...";
    partButtons.forEach((button) => { button.disabled = true; });
    navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } })
      .then((stream) => {
        liveMediaStream = stream;
        const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
        examinerStatusText.textContent = "Connecting to examiner...";
        liveSocket = new WebSocket(`${protocol}//${window.location.host}/ws/speaking/`);
        liveSocket.binaryType = "arraybuffer";
        liveSocket.onmessage = (event) => {
          let message;
          try {
            message = JSON.parse(event.data);
          } catch (error) {
            console.error("Invalid live examiner message:", error);
            return;
          }
          if (message.type === "ready") {
            startLiveCapture(stream);
            speakingSessionStarted = true;
            startSessionBtn.hidden = true;
            startSessionBtn.disabled = false;
            endSessionBtn.hidden = false;
            evalBtn.hidden = true;
            setModeUI();
            updateLiveMicState();
            examinerStatusText.textContent = "Part 1: Introduction and interview";
            showToast("Live IELTS Speaking mock exam started. Your microphone is streaming to the examiner.");
          } else if (message.type === "transcript") {
            appendConversationMessage(message.role === "candidate" ? "candidate" : "examiner", message.text);
            if (message.role === "candidate") {
              liveCandidateDraft = `${liveCandidateDraft} ${message.text}`.trim();
              transcriptInput.value = liveCandidateDraft;
            } else {
              questionText.textContent = message.text;
              liveCandidateDraft = "";
              transcriptInput.value = "";
            }
          } else if (message.type === "audio") {
            playLiveAudio(message.data);
            wave.classList.add("is-speaking");
          } else if (message.type === "interrupted") {
            clearLivePlaybackQueue();
          } else if (message.type === "part2-preparation") {
            setLivePart(2);
            liveMicPhaseAllowsAudio = false;
            updateLiveMicState();
            cueBox.style.display = "block";
            cueTimerBtn.disabled = true;
            document.querySelector("#cue-timer-label").textContent = "Preparation Time:";
            if (examinerStatusText) examinerStatusText.textContent = "Part 2: 1-minute preparation";
            startLiveTimer(message.seconds || 60, cueTimerVal);
          } else if (message.type === "part2-speaking") {
            liveMicPhaseAllowsAudio = true;
            updateLiveMicState();
            document.querySelector("#cue-timer-label").textContent = "Speaking Time:";
            if (examinerStatusText) examinerStatusText.textContent = "Part 2: Your long turn";
            startLiveTimer(message.seconds || 120, cueSpeakingTimerVal);
          } else if (message.type === "part2-ended") {
            window.clearInterval(liveTimerInterval);
            liveTimerInterval = null;
            cueSpeakingTimerVal.textContent = "00:00";
          } else if (message.type === "part" && message.part === 3) {
            setLivePart(3);
            liveMicPhaseAllowsAudio = true;
            updateLiveMicState();
            if (examinerStatusText) examinerStatusText.textContent = "Part 3: Two-way discussion";
          } else if (message.type === "turn-complete") {
            window.setTimeout(() => wave.classList.remove("is-speaking"), 250);
          } else if (message.type === "report") {
            stopLiveCapture();
            stopLivePlayback();
            window.clearInterval(liveTimerInterval);
            liveSocket.close();
            liveSocket = null;
            speakingSessionStarted = false;
            isSpeakingComplete = true;
            endSessionBtn.hidden = true;
            endSessionBtn.disabled = false;
            micBtn.classList.remove("is-recording");
            micLabel.textContent = "Click to Speak";
            startSessionBtn.hidden = false;
            startSessionBtn.disabled = false;
            startSessionBtn.textContent = "Start a new interview";
            examinerStatusText.textContent = "Interview complete — review your feedback";
            renderSpeakingReport(message.evaluation);
            saveScoreRecord("Speaking", message.evaluation.overallBand);
            showToast(`Speaking practice estimate ready: ${message.evaluation.overallBand}`);
            setModeUI();
          } else if (message.type === "error") {
            if (message.code === "audio_limit") {
              stopLiveCapture();
              micBtn.disabled = true;
              micBtn.classList.remove("is-recording");
              micLabel.textContent = "Recording limit reached";
              examinerStatusText.textContent = "Audio limit reached — end the exam to receive feedback";
            } else if (message.code === "invalid_response") {
              stopLiveCapture();
              stopLivePlayback();
              window.clearInterval(liveTimerInterval);
              liveTimerInterval = null;
              if (liveSocket && liveSocket.readyState === WebSocket.OPEN) liveSocket.close();
              liveSocket = null;
              speakingSessionStarted = false;
              isSpeakingComplete = true;
              endSessionBtn.hidden = true;
              endSessionBtn.disabled = false;
              startSessionBtn.hidden = false;
              startSessionBtn.disabled = false;
              startSessionBtn.textContent = "Start a new interview";
              micBtn.disabled = false;
              micBtn.classList.remove("is-recording");
              micLabel.textContent = "Click to Speak";
              examinerStatusText.textContent = message.message;
              setModeUI();
            } else if (liveSocket && liveSocket.readyState === WebSocket.OPEN) {
              endSessionBtn.disabled = false;
            }
            showToast(message.message || "The live examiner connection failed.");
          }
        };
        liveSocket.onerror = () => {
          stopLiveCapture();
          examinerStatusText.textContent = "Gemini Live connection failed — start a new interview to reconnect";
          showToast("Could not connect to the live examiner. Check the server configuration and try again.");
        };
        liveSocket.onclose = (event) => {
          stopLiveCapture();
          stopLivePlayback();
          if (event.code === 4401) {
            showToast("Please sign in before starting a live speaking exam.");
            openAuthModal("login");
          }
          if (speakingSessionStarted && !isSpeakingComplete) {
            speakingSessionStarted = false;
            isSpeakingComplete = true;
            endSessionBtn.hidden = true;
            endSessionBtn.disabled = false;
            startSessionBtn.hidden = false;
            startSessionBtn.disabled = false;
            startSessionBtn.textContent = "Start a new interview";
            examinerStatusText.textContent = "Connection ended — start a new interview";
            if (event.code !== 4401) {
              showToast("Gemini Live disconnected. Start a new interview to reconnect.");
            }
          }
          setModeUI();
        };
        liveSocket.onopen = () => {};
      })
      .catch((error) => {
        stopLiveCapture();
        speakingSessionStarted = false;
        startSessionBtn.hidden = false;
        startSessionBtn.disabled = false;
        examinerStatusText.textContent = "Microphone permission is required";
        setModeUI();
        showToast(error.message || "Please allow microphone access to start the live exam.");
      });
  }

  function appendConversationMessage(role, text) {
    if (!conversationLog || !text) return;
    const message = document.createElement("div");
    message.className = `speaking-chat-message is-${role}`;
    const avatar = document.createElement("span");
    avatar.className = "speaking-chat-avatar";
    avatar.setAttribute("aria-hidden", "true");
    avatar.textContent = role === "candidate" || role === "candidate-question" ? "YOU" : role === "coach" ? "COACH" : "AI";
    const content = document.createElement("div");
    content.className = "speaking-chat-content";
    content.textContent = text;
    message.append(avatar, content);
    conversationLog.appendChild(message);
    conversationLog.scrollTop = conversationLog.scrollHeight;
  }

  function speakQuestion(text, autoRecord = false) {
    if (speakingMode === "exam") {
      if (liveSocket && liveSocket.readyState === WebSocket.OPEN) {
        liveSocket.send(JSON.stringify({ type: "text", text: `Please say this as the next examiner prompt: ${text}` }));
      }
      return;
    }
    if (!("speechSynthesis" in window)) {
      if (autoRecord) startRecording();
      return;
    }
    window.speechSynthesis.cancel();
    activeSpeechUtterance = null;
    const utterance = new SpeechSynthesisUtterance(text);
    activeSpeechUtterance = utterance;
    utterance.rate = 0.92;
    utterance.pitch = 1.0;
    utterance.lang = "en-GB";
    const voices = window.speechSynthesis.getVoices();
    const englishVoices = voices.filter((voice) => voice.lang.toLowerCase().startsWith("en"));
    const examinerVoice = englishVoices.find((voice) => /natural|neural/i.test(voice.name)
      && voice.lang.toLowerCase().startsWith("en-gb"))
      || englishVoices.find((voice) => /natural|neural/i.test(voice.name))
      || englishVoices.find((voice) => voice.lang.toLowerCase().startsWith("en-gb"))
      || englishVoices[0];
    if (examinerVoice) {
      utterance.voice = examinerVoice;
      utterance.lang = examinerVoice.lang;
    }
    utterance.onstart = () => wave.classList.add("is-speaking");
    utterance.onend = () => {
      if (activeSpeechUtterance !== utterance) return;
      activeSpeechUtterance = null;
      wave.classList.remove("is-speaking");
      if (autoRecord) startRecording();
    };
    utterance.onerror = () => {
      if (activeSpeechUtterance !== utterance) return;
      activeSpeechUtterance = null;
      wave.classList.remove("is-speaking");
      if (autoRecord) startRecording();
    };
    window.speechSynthesis.speak(utterance);
  }

  function loadSpeakingPart(partNum) {
    currentSpeakingQuestionIdx = 0;
    isSpeakingComplete = false;
    clearInterval(cueTimerInterval);
    cueBox.style.display = partNum === 2 ? "block" : "none";
    cueTimerBtn.disabled = speakingMode === "exam";
    nextBtn.disabled = false;

    if (partNum === 1) {
      questionText.textContent = test.part1.questions[0].question;
      if (examinerStatusText) examinerStatusText.textContent = "Part 1: General Interview";
    } else if (partNum === 2) {
      questionText.textContent = "Please look at the candidate cue card. You have 1 minute to prepare notes, and then you will speak for 1 to 2 minutes.";
      cueTimerSeconds = 60;
      cueTimerVal.textContent = "01:00";
      cueSpeakingTimerSeconds = 120;
      cueSpeakingTimerVal.textContent = "02:00";
      if (speakingMode === "exam") nextBtn.disabled = true;
      if (examinerStatusText) examinerStatusText.textContent = "Part 2: 1-Minute Preparation";
    } else {
      questionText.textContent = test.part3.questions[0].question;
      if (examinerStatusText) examinerStatusText.textContent = "Part 3: Two-way Discussion";
    }
    partButtons.forEach((button) => {
      const selected = Number(button.dataset.speakingPart) === partNum;
      button.classList.toggle("is-active", selected);
      button.disabled = speakingMode === "exam" && !selected;
    });
    if (speakingSessionStarted) {
      appendConversationMessage("examiner", questionText.textContent);
      speakQuestion(questionText.textContent, partNum !== 2);
    }
  }

  function activatePart(partNum) {
    if (isMicRecording) stopRecording();
    currentSpeakingPart = partNum;
    loadSpeakingPart(partNum);
  }

  function setModeUI() {
    modeButtons.forEach((button) => {
      const selected = button.dataset.speakingMode === speakingMode;
      button.classList.toggle("is-active", selected);
      button.setAttribute("aria-pressed", String(selected));
    });
    if (modeDescription) {
      modeDescription.textContent = speakingMode === "exam"
        ? "Mock exam uses a real-time voice examiner, follows Parts 1–3, and provides an audio-based criterion report when you finish."
        : "Guided practice asks answer-based follow-ups, starts recording after each question, and gives feedback after every answer.";
    }
    const isMockExam = speakingMode === "exam";
    const liveExamActive = isMockExam && speakingSessionStarted && !isSpeakingComplete;
    speakBtn.hidden = isMockExam;
    nextBtn.innerHTML = speakingMode === "exam"
      ? 'Next question <span class="button-arrow">→</span>'
      : 'Get feedback & continue <span class="button-arrow">→</span>';
    nextBtn.hidden = isMockExam;
    evalBtn.hidden = isMockExam;
    transcriptInput.readOnly = isMockExam;
    transcriptInput.placeholder = isMockExam
      ? "Live exam transcript (voice input)"
      : "Use the microphone for a live transcript, or type your answer here…";
    cueTimerBtn.hidden = isMockExam;
    if (partNavigation) partNavigation.hidden = isMockExam;
    askForm.hidden = liveExamActive;
    modeButtons.forEach((button) => { button.disabled = liveExamActive; });
    micBtn.disabled = speakingMode === "guided" && !speechRecognitionInstance;
    partButtons.forEach((button) => {
      button.disabled = speakingMode === "exam"
        && Number(button.dataset.speakingPart) !== currentSpeakingPart;
    });
  }

  function transitionToPart(partNum, transitionText) {
    questionText.textContent = transitionText;
    if (examinerStatusText) examinerStatusText.textContent = `Moving to Part ${partNum}`;
    nextBtn.disabled = true;
    speakQuestion(transitionText);
    window.clearTimeout(pendingPartTransition);
    pendingPartTransition = window.setTimeout(() => {
      pendingPartTransition = null;
      activatePart(partNum);
    }, 1800);
  }

  function finishSpeaking(message) {
    isSpeakingComplete = true;
    speakingSessionStarted = false;
    endSessionBtn.hidden = true;
    startSessionBtn.hidden = false;
    startSessionBtn.textContent = "Start a new interview";
    partButtons.forEach((button) => { button.disabled = true; });
    questionText.textContent = message;
    if (examinerStatusText) examinerStatusText.textContent = "Interview complete — review your feedback";
    nextBtn.disabled = true;
    appendConversationMessage("examiner", message);
    speakQuestion(message);
    evalBtn.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function renderSpeakingTurnFeedback(evaluation) {
    lastTurnEvaluation = evaluation;
    const card = document.querySelector("#live-coaching-card");
    card.style.display = "block";
    document.querySelector("#turn-overall-band").textContent = evaluation.overallBand.toFixed(1);
    document.querySelector("#turn-score-fc").textContent = evaluation.criteria.fluencyCoherence.score.toFixed(1);
    document.querySelector("#turn-score-lr").textContent = evaluation.criteria.lexicalResource.score.toFixed(1);
    document.querySelector("#turn-score-gra").textContent = evaluation.criteria.grammaticalRange.score.toFixed(1);
    document.querySelector("#turn-score-pronunciation").textContent = "Not assessed";
    document.querySelector("#turn-coach-summary").textContent = evaluation.coachSummary;

    const mistakesList = document.querySelector("#turn-mistakes-list");
    const mistakesEmpty = document.querySelector("#turn-mistakes-empty");
    mistakesList.replaceChildren();
    mistakesEmpty.hidden = evaluation.mistakes.length > 0;
    evaluation.mistakes.forEach((mistake) => {
      const item = document.createElement("li");
      const original = document.createElement("p");
      original.textContent = `You said: “${mistake.original}”`;
      const correction = document.createElement("p");
      correction.textContent = `Try: “${mistake.corrected}”`;
      const explanation = document.createElement("small");
      explanation.textContent = mistake.explanation;
      item.append(original, correction, explanation);
      mistakesList.appendChild(item);
    });

    const tipsList = document.querySelector("#turn-tips-list");
    tipsList.replaceChildren();
    evaluation.tips.forEach((tip) => {
      const item = document.createElement("li");
      item.textContent = tip;
      tipsList.appendChild(item);
    });

    document.querySelector("#turn-sample-title").textContent = evaluation.sampleAnswerIsTemplate
      ? "Example answer structure for this follow-up"
      : "Band 8–9 style sample answer";
    document.querySelector("#turn-sample-answer").textContent = evaluation.sampleAnswer;
    document.querySelector("#turn-sample-note").textContent = evaluation.sampleAnswerIsTemplate
      ? "This local template is a starting point for the generated follow-up; adapt it to your own experience."
      : "Original practice sample for study, not an official score or answer to memorise.";
  }

  function resetSpeakingTurnFeedback() {
    lastTurnEvaluation = null;
    document.querySelector("#live-coaching-card").style.display = "none";
    document.querySelector("#speaking-report").style.display = "none";
    document.querySelector("#speaking-report-joke").textContent = "";
    document.querySelector("#speaking-coach-joke").textContent = "";
  }

  function startSpeakingSession() {
    if (isSpeakingComplete) {
      speakingSessionAnswers = [];
      conversationLog.innerHTML = "";
      transcriptInput.value = "";
      totalSpeechSeconds = 0;
      document.querySelector("#speech-duration").textContent = "00:00";
      resetSpeakingTurnFeedback();
      currentSpeakingPart = 1;
      speakingSessionStarted = false;
      activatePart(1);
    }

    if (speakingMode === "exam") {
      isSpeakingComplete = false;
      liveCandidateDraft = "";
      transcriptInput.value = "";
      cueTimerBtn.disabled = true;
      startLiveExam();
      return;
    }

    isSpeakingComplete = false;
    speakingSessionStarted = true;
    startSessionBtn.hidden = true;
    endSessionBtn.hidden = false;
    appendConversationMessage("examiner", questionText.textContent.trim());
    speakQuestion(questionText.textContent.trim(), currentSpeakingPart !== 2);
  }

  function endSpeakingSession(announce = true) {
    if (isSpeakingComplete) return;
    if (speakingMode === "exam" && liveSocket) {
      stopLiveCapture();
      stopLivePlayback();
      liveMicEnabled = false;
      if (liveSocket.readyState !== WebSocket.OPEN) {
        liveSocket.close();
        liveSocket = null;
        speakingSessionStarted = false;
        isSpeakingComplete = true;
        startSessionBtn.hidden = false;
        startSessionBtn.disabled = false;
        startSessionBtn.textContent = "Start a new interview";
        endSessionBtn.hidden = true;
        endSessionBtn.disabled = false;
        setModeUI();
        if (examinerStatusText) examinerStatusText.textContent = "Session ended before connection";
        return;
      }
      endSessionBtn.disabled = true;
      if (examinerStatusText) examinerStatusText.textContent = "Preparing your audio-based assessment…";
      liveSocket.send(JSON.stringify({ type: "end" }));
      return;
    }
    stopRecording();
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    activeSpeechUtterance = null;
    clearInterval(cueTimerInterval);
    window.clearTimeout(pendingPartTransition);
    pendingPartTransition = null;
    speakingSessionStarted = false;
    isSpeakingComplete = true;
    nextBtn.disabled = true;
    partButtons.forEach((button) => { button.disabled = true; });
    endSessionBtn.hidden = true;
    startSessionBtn.hidden = false;
    startSessionBtn.textContent = "Start a new interview";
    const goodbye = "Thank you. The practice session has ended. You can review your answers or ask me about the feedback.";
    questionText.textContent = goodbye;
    if (examinerStatusText) examinerStatusText.textContent = "Session ended";
    appendConversationMessage("examiner", "Thank you. That concludes the practice session.");
    if (announce) speakQuestion("Thank you. That concludes the practice session.");
  }

  function pauseSpeakingSession() {
    if (!speakingSessionStarted) return;
    if (speakingMode === "exam" && liveSocket) {
      stopLiveCapture();
      stopLivePlayback();
      window.clearInterval(liveTimerInterval);
      liveSocket.close();
      liveSocket = null;
      speakingSessionStarted = false;
      isSpeakingComplete = true;
      endSessionBtn.hidden = true;
      endSessionBtn.disabled = false;
      startSessionBtn.hidden = false;
      startSessionBtn.disabled = false;
      startSessionBtn.textContent = "Start a new interview";
      setModeUI();
      if (examinerStatusText) examinerStatusText.textContent = "Session stopped — start a new interview to continue";
      return;
    }
    stopRecording();
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    activeSpeechUtterance = null;
    clearInterval(cueTimerInterval);
    window.clearTimeout(pendingPartTransition);
    pendingPartTransition = null;
    speakingSessionStarted = false;
    endSessionBtn.hidden = true;
    startSessionBtn.hidden = false;
    startSessionBtn.textContent = "Resume interview";
    cueTimerBtn.disabled = false;
    cueTimerVal.textContent = "01:00";
    cueSpeakingTimerVal.textContent = "02:00";
    if (examinerStatusText) examinerStatusText.textContent = "Paused — resume when ready";
  }

  document.addEventListener("bandwise:speaking-view-pause", pauseSpeakingSession);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) pauseSpeakingSession();
  });

  function getCurrentPrompt() {
    return currentSpeakingPart === 2
      ? test.part2.cueCard.prompt
      : questionText.textContent.trim();
  }

  function advanceMockExam() {
    if (currentSpeakingPart === 2) {
      transitionToPart(3, "Thank you. Now we will discuss some broader questions related to this topic.");
      return;
    }

    const questions = currentSpeakingPart === 1 ? test.part1.questions : test.part3.questions;
    const nextIndex = currentSpeakingQuestionIdx + 1;
    if (nextIndex < questions.length) {
      currentSpeakingQuestionIdx = nextIndex;
      questionText.textContent = questions[nextIndex].question;
      if (examinerStatusText) examinerStatusText.textContent = `Part ${currentSpeakingPart}: Listening to your answer`;
      appendConversationMessage("examiner", `Thank you. ${questionText.textContent}`);
      speakQuestion(`Thank you. ${questionText.textContent}`, speakingSessionStarted);
      return;
    }

    if (currentSpeakingPart === 1) {
      transitionToPart(2, "Thank you. That is the end of Part 1. Now I will give you a topic to speak about.");
    } else {
      finishSpeaking("Thank you. That concludes the speaking mock. You can now review your practice estimate.");
    }
  }

  speakBtn.addEventListener("click", () => {
    if (isMicRecording) stopRecording();
    speakQuestion(questionText.textContent.trim());
  });

  partButtons.forEach((pill) => {
    pill.addEventListener("click", () => {
      const partNum = Number(pill.dataset.speakingPart);
      if (speakingMode === "exam" && partNum !== currentSpeakingPart) return;
      window.clearTimeout(pendingPartTransition);
      pendingPartTransition = null;
      activatePart(partNum);
    });
  });

  startSessionBtn.addEventListener("click", startSpeakingSession);
  endSessionBtn.addEventListener("click", () => endSpeakingSession());

  askForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const question = askInput.value.trim();
    if (!question) {
      showToast("Enter a question about your speaking feedback.");
      return;
    }

    askButton.disabled = true;
    appendConversationMessage("candidate-question", question);
    askInput.value = "";
    try {
      const evaluation = lastTurnEvaluation
        ? {
            overallBand: lastTurnEvaluation.overallBand,
            coachSummary: lastTurnEvaluation.coachSummary,
            criteria: lastTurnEvaluation.criteria,
            tips: lastTurnEvaluation.tips,
            mistakes: lastTurnEvaluation.mistakes,
          }
        : null;
      const res = await apiFetch("/api/ai/ask-speaking", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, evaluation }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Could not answer that question.");
      appendConversationMessage("coach", data.answer);
    } catch (error) {
      showToast(error.message || "Could not answer that question.");
    } finally {
      askButton.disabled = false;
      conversationLog.scrollTop = conversationLog.scrollHeight;
    }
  });

  modeButtons.forEach((button) => {
    button.addEventListener("click", () => {
      const nextMode = button.dataset.speakingMode;
      if (nextMode === speakingMode) return;
      if ((speakingSessionAnswers.length || transcriptInput.value.trim())
        && !window.confirm("Changing practice mode will restart this speaking interview. Continue?")) {
        return;
      }

      stopRecording();
      stopLiveCapture();
      stopLivePlayback();
      if (liveSocket) {
        liveSocket.close();
        liveSocket = null;
      }
      window.clearInterval(liveTimerInterval);
      if ("speechSynthesis" in window) window.speechSynthesis.cancel();
      activeSpeechUtterance = null;
      clearInterval(cueTimerInterval);
      window.clearTimeout(pendingPartTransition);
      pendingPartTransition = null;
      speakingSessionStarted = false;
      speakingMode = nextMode;
      speakingSessionAnswers = [];
      totalSpeechSeconds = 0;
      speechDurationSeconds = 0;
      document.querySelector("#speech-duration").textContent = "00:00";
      transcriptInput.value = "";
      document.querySelector("#cue-notes-input").value = "";
      askInput.value = "";
      resetSpeakingTurnFeedback();
      conversationLog.innerHTML = "";
      startSessionBtn.hidden = false;
      startSessionBtn.textContent = "Start interview";
      endSessionBtn.hidden = true;
      currentSpeakingPart = 1;
      setModeUI();
      activatePart(1);
    });
  });

  cueTimerBtn.addEventListener("click", () => {
    clearInterval(cueTimerInterval);
    cueTimerSeconds = 60;
    cueTimerBtn.disabled = true;
    cueTimerInterval = setInterval(() => {
      cueTimerSeconds--;
      if (cueTimerSeconds > 0) {
        const s = String(cueTimerSeconds).padStart(2, "0");
        cueTimerVal.textContent = `00:${s}`;
      } else {
        clearInterval(cueTimerInterval);
        cueTimerVal.textContent = "Time's up!";
        nextBtn.disabled = false;
        speakQuestion("Your preparation time is complete. Please begin speaking now.", speakingSessionStarted);
        cueSpeakingTimerSeconds = 120;
        cueTimerInterval = setInterval(() => {
          cueSpeakingTimerSeconds--;
          const minutes = String(Math.floor(cueSpeakingTimerSeconds / 60)).padStart(2, "0");
          const seconds = String(cueSpeakingTimerSeconds % 60).padStart(2, "0");
          cueSpeakingTimerVal.textContent = `${minutes}:${seconds}`;
          if (cueSpeakingTimerSeconds <= 0) {
            clearInterval(cueTimerInterval);
            if (transcriptInput.value.trim()) submitSpeakingAnswer();
            else showToast("Part 2 time is up. Add or record your response before continuing.");
          }
        }, 1000);
      }
    }, 1000);
  });

  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (SpeechRecognition) {
    speechRecognitionInstance = new SpeechRecognition();
    speechRecognitionInstance.continuous = true;
    speechRecognitionInstance.interimResults = true;
    speechRecognitionInstance.lang = "en-US";

    speechRecognitionInstance.onresult = (event) => {
      let fullTranscript = "";
      for (let i = 0; i < event.results.length; i++) {
        fullTranscript += event.results[i][0].transcript + " ";
      }
      transcriptInput.value = fullTranscript.trim();
    };

    speechRecognitionInstance.onerror = (e) => {
      if (speakingMode !== "guided") return;
      console.warn("Speech recognition error:", e.error);
      stopRecording();
      if (e.error !== "no-speech" && e.error !== "aborted") {
        showToast("Voice recognition stopped. You can type your answer instead.");
      }
    };

    speechRecognitionInstance.onend = () => {
      if (isMicRecording) {
        try {
          speechRecognitionInstance.start();
        } catch (err) {
          console.warn("Could not resume speech recognition:", err);
        }
      }
    };
  } else {
    micLabel.textContent = "Voice input unavailable";
  }

  function startRecording() {
    if (isMicRecording) return;
    if (!speechRecognitionInstance) {
      showToast("Voice recognition is unavailable in this browser. You can type your answer instead.");
      return;
    }
    isMicRecording = true;
    micBtn.classList.add("is-recording");
    micLabel.textContent = "Listening… Click to Stop";
    speechDurationSeconds = 0;
    speechDurationInterval = setInterval(() => {
      speechDurationSeconds++;
      totalSpeechSeconds++;
      const m = String(Math.floor(totalSpeechSeconds / 60)).padStart(2, "0");
      const s = String(totalSpeechSeconds % 60).padStart(2, "0");
      document.querySelector("#speech-duration").textContent = `${m}:${s}`;
    }, 1000);

    try {
      speechRecognitionInstance.start();
    } catch (err) {
      console.warn("Could not start speech recognition:", err);
      stopRecording();
      showToast("Could not start voice recognition. Check microphone permissions or type your answer.");
    }
  }

  function stopRecording() {
    isMicRecording = false;
    micBtn.classList.remove("is-recording");
    micLabel.textContent = "Click to Speak";
    clearInterval(speechDurationInterval);
    if (speechRecognitionInstance) {
      try {
        speechRecognitionInstance.stop();
      } catch (err) {
        console.warn("Could not stop speech recognition:", err);
      }
    }
  }

  micBtn.addEventListener("click", () => {
    if (speakingMode === "exam") {
      if (liveSocket && liveSocket.readyState === WebSocket.CONNECTING) {
        examinerStatusText.textContent = "Connecting to examiner...";
        showToast("Connecting to examiner...");
        return;
      }
      if (liveSocket && liveSocket.readyState === WebSocket.CLOSING) {
        examinerStatusText.textContent = "Examiner connection is closing. Please wait...";
        return;
      }
      if (!liveSocket && speakingSessionStarted) {
        examinerStatusText.textContent = "Requesting microphone permission...";
        return;
      }
      if (!liveSocket || liveSocket.readyState !== WebSocket.OPEN) {
        const message = "Gemini Live is not connected. Start or reconnect the interview.";
        examinerStatusText.textContent = "Gemini Live is disconnected — start a new interview to reconnect";
        startSessionBtn.hidden = false;
        startSessionBtn.disabled = false;
        if (liveSocket && liveSocket.readyState === WebSocket.CLOSED && speakingSessionStarted) {
          stopLiveCapture();
          stopLivePlayback();
          speakingSessionStarted = false;
          isSpeakingComplete = true;
          endSessionBtn.hidden = true;
          endSessionBtn.disabled = false;
          startSessionBtn.textContent = "Start a new interview";
        }
        showToast(message);
        return;
      }
      if (!liveAudioProcessor) {
        examinerStatusText.textContent = "Connecting to examiner...";
        showToast("Connecting to examiner...");
        return;
      }
      liveMicMutedByUser = !liveMicMutedByUser;
      updateLiveMicState();
      return;
    }
    if (isMicRecording) stopRecording();
    else startRecording();
  });

  async function submitSpeakingAnswer() {
    if (speakingMode === "exam" && liveSocket && liveSocket.readyState === WebSocket.OPEN) {
      const typedResponse = transcriptInput.value.trim();
      if (!typedResponse) {
        showToast("Speak or type your answer before sending it.");
        return;
      }
      liveSocket.send(JSON.stringify({
        type: "candidate-text",
        text: typedResponse,
      }));
      appendConversationMessage("candidate", typedResponse);
      transcriptInput.value = "";
      liveCandidateDraft = "";
      return;
    }

    document.querySelector("#live-coaching-card").style.display = "none";
    const answerDurationSeconds = isMicRecording ? speechDurationSeconds : null;
    if (isMicRecording) stopRecording();

    const userResponse = transcriptInput.value.trim();
    if (!userResponse) {
      showToast("Please answer the current question before continuing.");
      return;
    }
    if (isSpeakingComplete || nextBtn.disabled) return;

    nextBtn.disabled = true;
    document.querySelector("#live-coaching-card").style.display = "none";
    const currentQ = getCurrentPrompt();
    const answerRecord = { part: currentSpeakingPart, question: currentQ, answer: userResponse };

    try {
      if (speakingMode === "exam") {
        speakingSessionAnswers.push(answerRecord);
        appendConversationMessage("candidate", userResponse);
        appendConversationMessage("examiner", "Thank you. Let's continue.");
        advanceMockExam();
      } else {
        if (examinerStatusText) examinerStatusText.textContent = "Reviewing your answer";
        nextBtn.textContent = "Preppy is thinking…";
        const res = await apiFetch("/api/ai/chat-examiner", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            part: currentSpeakingPart,
            currentQuestionIndex: currentSpeakingQuestionIdx,
            userResponse,
            currentQuestion: currentQ,
            durationSeconds: answerDurationSeconds,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Coaching feedback could not be loaded.");
        if (isSpeakingComplete) return;
        speakingSessionAnswers.push(answerRecord);
        appendConversationMessage("candidate", userResponse);
        appendConversationMessage("coach", data.humanReaction);
        renderSpeakingTurnFeedback(data.evaluation);
        if (coachingJoke) {
          coachingJoke.textContent = getCoachJoke("speaking", currentSpeakingPart + currentSpeakingQuestionIdx);
        }
        if (coachingReaction) coachingReaction.textContent = data.humanReaction;

        questionText.textContent = data.nextQuestion;
        transcriptInput.value = "";

        if (data.isComplete) {
          appendConversationMessage("examiner", data.nextQuestion);
          if (currentSpeakingPart === 2) {
            transitionToPart(3, data.nextQuestion);
          }
        } else {
          currentSpeakingQuestionIdx++;
          if (examinerStatusText) examinerStatusText.textContent = "Listening to your answer";
          appendConversationMessage("examiner", data.nextQuestion);
          speakQuestion(data.nextQuestion, speakingSessionStarted);
        }
      }
      transcriptInput.value = "";
    } catch (err) {
      showToast(err.message || "Could not load speaking feedback. Please try again.");
    } finally {
      setModeUI();
      if (!isSpeakingComplete && !pendingPartTransition) nextBtn.disabled = false;
    }
  }

  nextBtn.addEventListener("click", submitSpeakingAnswer);

  evalBtn.addEventListener("click", async () => {
    if (isMicRecording) stopRecording();

    const residual = transcriptInput.value.trim();
    const answersForReview = residual
      ? [...speakingSessionAnswers, {
          part: currentSpeakingPart,
          question: getCurrentPrompt(),
          answer: residual,
        }]
      : speakingSessionAnswers;
    const compiledTranscript = answersForReview
      .map((item) => item.answer)
      .join("\n\n");

    document.querySelector("#speaking-report").style.display = "none";
    if (!compiledTranscript.trim()) {
      showToast("Insufficient valid speech for a reliable IELTS assessment.");
      return;
    }

    evalBtn.disabled = true;
    evalBtn.textContent = "Preparing your practice estimate…";

    try {
      const res = await apiFetch("/api/ai/evaluate-speaking", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          transcript: compiledTranscript,
          responses: answersForReview.map(({ question, answer }) => ({ question, answer })),
          testId: test.id,
          durationSeconds: totalSpeechSeconds,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Speaking evaluation failed.");

      if (residual) {
        speakingSessionAnswers.push(answersForReview[answersForReview.length - 1]);
        transcriptInput.value = "";
      }
      renderSpeakingReport(data.evaluation);
      saveScoreRecord("Speaking", data.evaluation.overallBand);
      showToast(`Speaking practice estimate ready: ${data.evaluation.overallBand}`);
    } catch (err) {
      showToast(err.message);
    } finally {
      evalBtn.disabled = false;
      evalBtn.innerHTML = 'Review my practice estimate <span class="button-arrow">↗</span>';
    }
  });

  setModeUI();
  loadSpeakingPart(1);
}

function renderSpeakingReport(evalData) {
  const report = document.querySelector("#speaking-report");
  report.style.display = "block";

  document.querySelector("#speaking-overall-band").textContent = evalData.overallBand.toFixed(1);
  document.querySelector("#speaking-report-coach-summary").textContent = evalData.coachSummary;
  document.querySelector("#speaking-report-joke").textContent = getCoachJoke("speaking", evalData.metrics.wordCount);
  document.querySelector("#score-fc").textContent = evalData.criteria.fluencyCoherence.score.toFixed(1);
  document.querySelector("#feedback-fc").textContent = evalData.criteria.fluencyCoherence.feedback;

  document.querySelector("#score-sp-lr").textContent = evalData.criteria.lexicalResource.score.toFixed(1);
  document.querySelector("#feedback-sp-lr").textContent = evalData.criteria.lexicalResource.feedback;

  document.querySelector("#score-sp-gra").textContent = evalData.criteria.grammaticalRange.score.toFixed(1);
  document.querySelector("#feedback-sp-gra").textContent = evalData.criteria.grammaticalRange.feedback;

  document.querySelector("#score-pr").textContent = evalData.criteria.pronunciation.score === null
    ? "—"
    : evalData.criteria.pronunciation.score.toFixed(1);
  document.querySelector("#feedback-pr").textContent = evalData.criteria.pronunciation.feedback;

  document.querySelector("#sp-wpm").textContent = evalData.metrics.estimatedWpm === null
    ? "Not timed"
    : `${evalData.metrics.estimatedWpm} WPM`;
  document.querySelector("#sp-fillers").textContent = `${evalData.metrics.fillersDetected} detected`;
  document.querySelector("#sp-wordcount").textContent = `${evalData.metrics.wordCount} words`;

  const strengthsList = document.querySelector("#sp-strengths-list");
  strengthsList.replaceChildren();
  evalData.strengths.forEach((strength) => {
    const item = document.createElement("li");
    item.textContent = strength;
    strengthsList.appendChild(item);
  });

  const improvementsList = document.querySelector("#sp-improvements-list");
  improvementsList.replaceChildren();
  evalData.improvements.forEach((improvement) => {
    const item = document.createElement("li");
    item.textContent = improvement;
    improvementsList.appendChild(item);
  });

  report.scrollIntoView({ behavior: "smooth", block: "start" });
}

// ========================================================
// 3. COMPUTER-DELIVERED READING LAB IMPLEMENTATION
// ========================================================
function initReadingLab() {
  if (!practiceData?.reading) return;

  const test = practiceData.reading[0];
  const passageTitle = document.querySelector("#reading-passage-title");
  const passageText = document.querySelector("#reading-passage-text");
  const questionsForm = document.querySelector("#reading-questions-form");
  const highlightBtn = document.querySelector("#reading-highlight-btn");
  const timerDisplay = document.querySelector("#reading-timer");
  const submitBtn = document.querySelector("#reading-submit-btn");
  const resetBtn = document.querySelector("#reading-reset-btn");

  passageTitle.textContent = test.passageTitle;
  passageText.innerHTML = test.passage.replace(/\n\n/g, "<br><br>");

  function highlightRangeSafely(range) {
    if (!passageText.contains(range.commonAncestorContainer)) {
      showToast("Select text inside the reading passage to highlight.");
      return;
    }
    const walker = document.createTreeWalker(passageText, NodeFilter.SHOW_TEXT);
    const segments = [];
    let node;
    while ((node = walker.nextNode())) {
      if (!node.nodeValue || !node.nodeValue.trim() || node.parentElement?.closest("mark.reading-highlight")) {
        continue;
      }
      if (!range.intersectsNode(node)) continue;
      const start = node === range.startContainer ? range.startOffset : 0;
      const end = node === range.endContainer ? range.endOffset : node.nodeValue.length;
      if (end > start) {
        segments.push({ node, start, end });
      }
    }
    segments.forEach(({ node: textNode, start, end }) => {
      const textRange = document.createRange();
      textRange.setStart(textNode, start);
      textRange.setEnd(textNode, end);
      const mark = document.createElement("mark");
      mark.className = "reading-highlight";
      textRange.surroundContents(mark);
    });
  }

  // Safe multi-node passage highlighter
  highlightBtn.addEventListener("click", () => {
    const selection = window.getSelection();
    if (!selection.rangeCount || selection.isCollapsed) return;
    highlightRangeSafely(selection.getRangeAt(0));
    selection.removeAllRanges();
  });

  // Render questions & dynamic question navigator palette
  questionsForm.innerHTML = "";
  const paletteEl = document.querySelector("#reading-palette");
  if (paletteEl) {
    paletteEl.innerHTML = '<span class="palette-label">Question Navigator:</span>';
  }
  test.questions.forEach((q, idx) => {
    const card = document.createElement("div");
    card.className = "question-item-card";
    card.id = `q-card-${q.id}`;
    card.innerHTML = `
      <strong>${idx + 1}. ${q.question}</strong>
      <div class="options-group">
        ${q.options
          .map(
            (opt) => `
          <label class="option-label">
            <input type="radio" name="${q.id}" value="${/^[A-Z]\)/.test(opt) ? opt.charAt(0) : opt}" />
            <span>${opt}</span>
          </label>`
          )
          .join("")}
      </div>
    `;
    questionsForm.appendChild(card);

    if (paletteEl) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "palette-btn";
      btn.dataset.q = q.id;
      btn.textContent = String(idx + 1);
      btn.addEventListener("click", () => {
        const qCard = document.querySelector(`#q-card-${q.id}`);
        if (qCard) qCard.scrollIntoView({ behavior: "smooth", block: "center" });
      });
      paletteEl.appendChild(btn);
    }
  });

  // Track answers and sync palette
  questionsForm.addEventListener("change", (e) => {
    if (e.target.name) {
      userReadingAnswers[e.target.name] = e.target.value;
      const paletteBtn = document.querySelector(`.palette-btn[data-q="${e.target.name}"]`);
      if (paletteBtn) paletteBtn.classList.add("is-answered");
    }
  });

  // Timer lifecycle (starts only when Viewing Reading Lab, pauses on leave)
  function updateReadingTimerDisplay() {
    const m = String(Math.floor(readingTimerSeconds / 60)).padStart(2, "0");
    const s = String(readingTimerSeconds % 60).padStart(2, "0");
    timerDisplay.textContent = `${m}:${s}`;
  }

  function pauseReadingTimer() {
    clearInterval(readingTimerInterval);
    readingTimerInterval = null;
  }

  function startReadingTimer() {
    if (isReadingSubmitted || readingTimerInterval || readingTimerSeconds <= 0) return;
    readingTimerInterval = setInterval(() => {
      if (readingTimerSeconds > 0) {
        readingTimerSeconds--;
        updateReadingTimerDisplay();
        if (readingTimerSeconds === 0) {
          pauseReadingTimer();
          showToast("Time is up for this Reading practice session! Submit to review your answers.");
        }
      }
    }, 1000);
  }

  readingTimerSeconds = test.timeLimitMinutes * 60;
  isReadingSubmitted = false;
  pauseReadingTimer();
  updateReadingTimerDisplay();

  document.addEventListener("bandwise:reading-view-enter", startReadingTimer);
  document.addEventListener("bandwise:reading-view-leave", pauseReadingTimer);

  resetBtn.addEventListener("click", () => {
    questionsForm.reset();
    userReadingAnswers = {};
    isReadingSubmitted = false;
    passageText.querySelectorAll("mark.reading-highlight").forEach((mark) => {
      mark.replaceWith(document.createTextNode(mark.textContent || ""));
    });
    passageText.normalize();
    document.querySelectorAll("#reading-palette .palette-btn").forEach((b) => b.classList.remove("is-answered"));
    document.querySelector("#reading-results-card").style.display = "none";
    pauseReadingTimer();
    readingTimerSeconds = test.timeLimitMinutes * 60;
    updateReadingTimerDisplay();
    if (currentView === "reading") startReadingTimer();
  });

  submitBtn.addEventListener("click", () => {
    isReadingSubmitted = true;
    pauseReadingTimer();
    let correctCount = 0;
    const missedQuestions = [];
    const reviewList = document.querySelector("#reading-review-list");
    reviewList.innerHTML = "";

    test.questions.forEach((q, idx) => {
      const userAns = userReadingAnswers[q.id];
      const isCorrect = Boolean(userAns && userAns.trim().toUpperCase() === q.correctAnswer.trim().toUpperCase());
      if (isCorrect) correctCount++;
      else missedQuestions.push(q);

      const item = document.createElement("div");
      item.className = "suggestion-item";
      item.style.borderLeftColor = isCorrect ? "#699432" : "#c44d4d";
      const heading = document.createElement("strong");
      heading.textContent = `Question ${idx + 1}: ${isCorrect ? "✓ Correct" : "✗ Incorrect"}`;
      const answerLine = document.createElement("p");
      answerLine.style.margin = "4px 0";
      answerLine.textContent = `Your answer: ${userAns || "Unanswered"} | Correct answer: ${q.correctAnswer}`;
      const explanation = document.createElement("small");
      explanation.textContent = `${isCorrect ? "Why it is correct: " : "Why to change it: "}${q.explanation}`;
      item.append(heading, answerLine, explanation);
      reviewList.appendChild(item);
    });

    // Score conversion (out of 6)
    const bandEstimate = correctCount === 6 ? 9.0 : correctCount === 5 ? 8.0 : correctCount === 4 ? 7.0 : correctCount === 3 ? 6.0 : 5.0;

    const resultsCard = document.querySelector("#reading-results-card");
    resultsCard.style.display = "block";
    document.querySelector("#reading-band-score").textContent = bandEstimate.toFixed(1);
    document.querySelector("#reading-raw-score").textContent = `${correctCount} / ${test.questions.length} Correct`;
    document.querySelector("#reading-accuracy").textContent = `(${Math.round((correctCount / test.questions.length) * 100)}% accuracy)`;
    const readingSummary = document.querySelector("#reading-coach-summary");
    if (missedQuestions.length === 0) {
      readingSummary.textContent = "No missed answers. Review the explanations to notice how the passage supports each answer.";
    } else {
      const types = [...new Set(missedQuestions.map((question) => question.type))];
      const tip = types.includes("tfng")
        ? "For TRUE/FALSE/NOT GIVEN, separate a direct contradiction from information the passage never states."
        : "For multiple choice, find the sentence that supports your answer and rule out options that add unsupported detail.";
      readingSummary.textContent = `You missed ${missedQuestions.length} answer${missedQuestions.length === 1 ? "" : "s"}. ${tip}`;
    }
    document.querySelector("#reading-coach-joke").textContent = getCoachJoke("reading", missedQuestions.length);

    saveScoreRecord("Reading", bandEstimate);
    resultsCard.scrollIntoView({ behavior: "smooth", block: "start" });
    showToast(`Reading practice estimate ready: ${bandEstimate.toFixed(1)}`);
  });
}

// ========================================================
// 4. LISTENING LAB IMPLEMENTATION
// ========================================================
function initListeningLab() {
  if (!practiceData?.listening) return;

  const test = practiceData.listening[0];
  const playBtn = document.querySelector("#listening-play-btn");
  const audioTimeDisplay = document.querySelector("#listening-audio-time");
  const wave = document.querySelector("#listening-wave");
  const transcriptToggle = document.querySelector("#listening-transcript-toggle");
  const transcriptDrawer = document.querySelector("#listening-transcript-drawer");
  const transcriptText = document.querySelector("#listening-transcript-text");
  const submitBtn = document.querySelector("#listening-submit-btn");

  const fullAudioScript = test.sections.map((s) => `--- ${s.title} ---\n${s.audioTranscript}`).join("\n\n");
  transcriptText.textContent = fullAudioScript;

  const scriptWordCount = fullAudioScript.trim().split(/\s+/).filter(Boolean).length;
  const estimatedTotalSeconds = Math.max(15, Math.round(scriptWordCount / 2.4));

  function formatMmSs(totalSeconds) {
    const mins = String(Math.floor(totalSeconds / 60)).padStart(2, "0");
    const secs = String(totalSeconds % 60).padStart(2, "0");
    return `${mins}:${secs}`;
  }

  function updateListeningTimeDisplay() {
    if (audioTimeDisplay) {
      audioTimeDisplay.textContent = `${formatMmSs(listeningElapsedSeconds)} / ${formatMmSs(estimatedTotalSeconds)}`;
    }
  }

  function stopListeningPlayback({ resetElapsed = true } = {}) {
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    clearInterval(listeningAudioTimerInterval);
    listeningAudioTimerInterval = null;
    isListeningPlaying = false;
    if (resetElapsed) listeningElapsedSeconds = 0;
    playBtn.textContent = "▶ Play Audio Track";
    wave.classList.remove("is-playing");
    updateListeningTimeDisplay();
  }

  updateListeningTimeDisplay();
  document.addEventListener("bandwise:listening-view-leave", () => stopListeningPlayback({ resetElapsed: true }));

  transcriptToggle.addEventListener("click", () => {
    const isHidden = transcriptDrawer.style.display === "none";
    transcriptDrawer.style.display = isHidden ? "block" : "none";
  });

  // Audio speech player
  playBtn.addEventListener("click", () => {
    if (!("speechSynthesis" in window)) {
      showToast("Speech synthesis is not supported on this browser.");
      return;
    }

    if (isListeningPlaying) {
      stopListeningPlayback({ resetElapsed: true });
    } else {
      window.speechSynthesis.cancel();
      clearInterval(listeningAudioTimerInterval);
      listeningElapsedSeconds = 0;
      isListeningPlaying = true;
      playBtn.textContent = "⏹ Stop Audio Track";
      wave.classList.add("is-playing");
      updateListeningTimeDisplay();

      listeningAudioTimerInterval = setInterval(() => {
        if (listeningElapsedSeconds < estimatedTotalSeconds) {
          listeningElapsedSeconds++;
          updateListeningTimeDisplay();
        }
      }, 1000);

      listeningSynthUtterance = new SpeechSynthesisUtterance(fullAudioScript);
      listeningSynthUtterance.rate = 0.95;
      listeningSynthUtterance.lang = "en-GB";

      listeningSynthUtterance.onend = () => stopListeningPlayback({ resetElapsed: true });
      listeningSynthUtterance.onerror = () => stopListeningPlayback({ resetElapsed: true });

      window.speechSynthesis.speak(listeningSynthUtterance);
    }
  });

  // Grade listening test
  submitBtn.addEventListener("click", (e) => {
    e.preventDefault();
    const questions = test.sections.flatMap((section) => section.questions);
    const normalizeAnswer = (value) => value.toLowerCase().replace(/[^a-z0-9]/g, "");
    let correctCount = 0;
    const missedQuestions = [];
    const breakdownList = document.querySelector("#listening-breakdown-list");
    breakdownList.innerHTML = "";

    questions.forEach((question, idx) => {
      const inputNumber = Number(question.id.replace(/\D/g, ""));
      const input = document.querySelector(`#lis-q${inputNumber}`);
      if (!input) return;
      const userVal = input.value.trim();
      const correctAns = question.correctAnswer;
      const isCorrect = normalizeAnswer(userVal) === normalizeAnswer(correctAns);
      if (isCorrect) correctCount++;
      else missedQuestions.push(question);

      const item = document.createElement("div");
      item.className = "suggestion-item";
      item.style.borderLeftColor = isCorrect ? "#699432" : "#c44d4d";
      const heading = document.createElement("strong");
      heading.textContent = `Question ${idx + 1}: ${isCorrect ? "✓ Correct" : "✗ Incorrect"}`;
      const answerLine = document.createElement("p");
      answerLine.style.margin = "3px 0";
      answerLine.textContent = `You wrote: ${userVal || "(empty)"} | Correct answer: ${correctAns}`;
      const explanation = document.createElement("small");
      explanation.textContent = `${isCorrect ? "Listening clue: " : "Review this listening clue: "}${question.hint}`;
      item.append(heading, answerLine, explanation);
      breakdownList.appendChild(item);
    });

    const bandEstimate = correctCount === 6 ? 9.0 : correctCount === 5 ? 8.5 : correctCount === 4 ? 7.5 : correctCount === 3 ? 6.5 : 5.5;

    const resultsCard = document.querySelector("#listening-results-card");
    resultsCard.style.display = "block";
    document.querySelector("#listening-band-score").textContent = bandEstimate.toFixed(1);
    const listeningSummary = document.querySelector("#listening-coach-summary");
    if (missedQuestions.length === 0) {
      listeningSummary.textContent = "No missed answers. You caught the key details; replay the audio to practise noticing how each answer is signalled.";
    } else {
      const firstMissed = missedQuestions[0];
      listeningSummary.textContent = `You missed ${missedQuestions.length} answer${missedQuestions.length === 1 ? "" : "s"}. Start with this clue: ${firstMissed.hint}. Replay that section and listen for the exact detail before checking the transcript.`;
    }
    document.querySelector("#listening-coach-joke").textContent = getCoachJoke("listening", missedQuestions.length);

    saveScoreRecord("Listening", bandEstimate);
    resultsCard.scrollIntoView({ behavior: "smooth", block: "start" });
    showToast(`Listening practice estimate ready: ${bandEstimate.toFixed(1)}`);
  });
}

// ========================================================
// 5. AI STUDY PLANNER IMPLEMENTATION
// ========================================================
function generateAndRenderPlan() {
  const currBand = Number(document.querySelector("#plan-curr-band")?.value || 6.0);
  const targetBand = Number(document.querySelector("#plan-target-band")?.value || 7.5);
  const weeks = Number(document.querySelector("#plan-weeks")?.value || 4);
  const weakSkill = document.querySelector("#plan-weak-skill")?.value || "writing";

  apiFetch("/api/ai/generate-study-plan", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ currentBand: currBand, targetBand, weeks, weakModule: weakSkill }),
  })
    .then((r) => r.json())
    .then((data) => {
      if (data.plan) renderWeeklyRoadmap(data.plan);
    })
    .catch((err) => console.error("Error generating plan:", err));
}

function renderWeeklyRoadmap(planData) {
  const container = document.querySelector("#planner-output-container");
  if (!container) return;

  const savedTasks = JSON.parse(localStorage.getItem("bandwise_completed_tasks") || "{}");

  container.innerHTML = `
    <div class="week-plan-card" style="background:#f4f8ec; border-color:#d5e7ba;">
      <span class="card-overline">STRATEGY OVERVIEW</span>
      <h4 style="margin:6px 0 10px;">Target: Band ${planData.overview.targetBand} in ${planData.overview.estimatedWeeks} Weeks</h4>
      <p style="font-size:12px; color:#4c5f3b; margin:0 0 12px;">Primary Focus: <b>${planData.overview.primaryFocus}</b> · Daily session: <b>${planData.overview.dailyRecommendedMinutes} mins</b></p>
      <ul style="margin:0; padding-left:18px; font-size:11px; color:#50643f; line-height:1.6;">
        ${planData.keyMilestones.map((m) => `<li>${m}</li>`).join("")}
      </ul>
    </div>
  `;

  planData.weeklySchedule.forEach((week) => {
    const card = document.createElement("div");
    card.className = "week-plan-card";
    card.innerHTML = `
      <div class="week-plan-header">
        <h4>${week.theme}</h4>
        <span class="week-goal-pill">${week.goal}</span>
      </div>
      <div class="task-checklist">
        ${week.tasks
          .map((task, tidx) => {
            const taskId = `task-w${week.weekNumber}-${tidx}`;
            const isChecked = Boolean(savedTasks[taskId]);
            return `
            <label class="task-row">
              <input type="checkbox" data-task-id="${taskId}" ${isChecked ? "checked" : ""} />
              <span class="task-skill-tag">${task.skill}</span>
              <strong style="flex-grow:1;">${task.day}: ${task.title}</strong>
              <small style="color:#78867c;">${task.duration}</small>
            </label>
          `;
          })
          .join("")}
      </div>
    `;
    container.appendChild(card);
  });

  container.querySelectorAll('input[type="checkbox"]').forEach((checkbox) => {
    checkbox.addEventListener("change", (e) => {
      const tid = e.target.dataset.taskId;
      const tasks = JSON.parse(localStorage.getItem("bandwise_completed_tasks") || "{}");
      tasks[tid] = e.target.checked;
      localStorage.setItem("bandwise_completed_tasks", JSON.stringify(tasks));
      showToast(e.target.checked ? "Task marked complete! Keep the streak going." : "Task unchecked.");
    });
  });
}

const planRegenBtn = document.querySelector("#planner-regenerate-btn");
if (planRegenBtn) planRegenBtn.addEventListener("click", generateAndRenderPlan);

// ========================================================
// 6. DASHBOARD & STORAGE
// ========================================================
function saveScoreRecord(skill, score) {
  try {
    const history = JSON.parse(localStorage.getItem("bandwise_scores") || "[]");
    history.push({ skill, score, timestamp: new Date().toISOString() });
    localStorage.setItem("bandwise_scores", JSON.stringify(history));
  } catch (err) {
    // ignore
  }
}

function renderDashboard() {
  const scores = JSON.parse(localStorage.getItem("bandwise_scores") || "[]");
  const sessionsCount = scores.length;
  document.querySelector("#dash-sessions-count").textContent = String(sessionsCount || 8);

  if (scores.length > 0) {
    const avg = scores.reduce((sum, item) => sum + item.score, 0) / scores.length;
    document.querySelector("#dash-curr-band").textContent = (Math.round(avg * 2) / 2).toFixed(1);
  }
}

// Global initialization
loadCheckoutDetails();
verifyCheckoutReturn();
updateSubscriptionUI();
fetchPracticeData();

// Handle URL hash view navigation on load
window.addEventListener("DOMContentLoaded", () => {
  const hash = window.location.hash.replace("#", "").toLowerCase();
  if (["writing", "speaking", "reading", "listening", "planner", "dashboard"].includes(hash)) {
    switchView(hash);
  }
});
