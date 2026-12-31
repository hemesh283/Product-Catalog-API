// The starting point: starts the app, picks the page and handles errors.

import { AuthError, clearToken, fetchJson, getToken, RateLimitError } from "./js/api.js";
import { hideForms, sessionMessage, setUpForms, showLoginForm, showRegisterForm } from "./js/auth.js";
import { loadCart, openCart, setUpCart } from "./js/cart.js";
import { loadProduct, loadProductList, setUpRateLimitButton } from "./js/products.js";

const statusEl = document.getElementById("status");
const metaEl = document.getElementById("meta");
const viewEl = document.getElementById("view");
const catalogSection = document.getElementById("catalog");
const sessionEl = document.getElementById("session");
const sessionUserEl = document.getElementById("session-user");
const cartCountEl = document.getElementById("cart-count");
const logoutButton = document.getElementById("logout-button");

let countdownTimer = null;
let latestVisit = 0; // goes up by one every time the page changes

// ---------- Starting and ending a session ----------

async function start() {
  if (!getToken()) {
    showLoggedOut();
    return;
  }
  try {
    const { data: user } = await fetchJson("/api/auth/me");
    showCatalog(user);
  } catch (error) {
    if (error instanceof AuthError) {
      logout(sessionMessage(error));
    } else {
      catalogSection.hidden = false;
      statusEl.textContent = `Could not load your account: ${error.message}`;
    }
  }
}

function showLoggedOut(message = "") {
  latestVisit += 1; // ignore any page that is still loading
  stopCountdown();
  sessionEl.hidden = true;
  catalogSection.hidden = true;
  if (location.hash === "#/register") {
    showRegisterForm();
  } else {
    showLoginForm(message);
  }
}

function showCatalog(user) {
  hideForms();
  catalogSection.hidden = false;
  sessionEl.hidden = false;
  sessionUserEl.textContent = `Logged in as ${user.email} (${user.role})`;
  openCart(user.id);
  router();
}

function logout(message) {
  clearToken();
  showLoggedOut(message);
}

// ---------- Choosing the page ----------

async function router() {
  stopCountdown();
  if (!getToken()) {
    showLoggedOut();
    return;
  }
  if (location.hash === "#/register") {
    location.replace("#/"); // already logged in; this runs the router again
    return;
  }

  latestVisit += 1;
  const visit = latestVisit;
  statusEl.textContent = "Loading…";
  metaEl.replaceChildren();
  viewEl.replaceChildren();

  try {
    const page = await loadPage();
    if (visit !== latestVisit) return; // the person has moved on

    statusEl.textContent = "";
    metaEl.replaceChildren(...page.meta);
    viewEl.replaceChildren(...page.content);
  } catch (error) {
    if (visit !== latestVisit) return;

    if (error instanceof AuthError) {
      logout(sessionMessage(error));
    } else if (error instanceof RateLimitError) {
      showRateLimit(error);
    } else {
      statusEl.textContent = `Could not load: ${error.message}`;
    }
  }
}

function loadPage() {
  const match = location.hash.match(/^#\/products\/(\d+)$/);
  if (match) return loadProduct(match[1]);
  if (location.hash === "#/cart") return loadCart();
  return loadProductList();
}

// ---------- "Too fast" countdown ----------

function stopCountdown() {
  if (countdownTimer) {
    clearInterval(countdownTimer);
    countdownTimer = null;
  }
}

function showRateLimit(error) {
  let remaining = error.retryAfter;

  const box = document.createElement("div");
  box.className = "notice";

  const title = document.createElement("strong");
  title.textContent = "You're browsing a little too fast.";

  const text = document.createElement("p");

  box.append(title, text);
  viewEl.replaceChildren(box);
  statusEl.textContent = "";

  const limitText = error.limit
    ? `This catalog allows ${error.limit} requests every ${error.windowSeconds} seconds. `
    : "";

  function update() {
    text.textContent = `${limitText}Loading again in ${remaining} s…`;
  }

  update();
  countdownTimer = setInterval(() => {
    remaining -= 1;
    if (remaining <= 0) {
      stopCountdown();
      router();
      return;
    }
    update();
  }, 1000);
}

// ---------- Start ----------

setUpForms(start);
setUpCart((count) => { cartCountEl.textContent = count; });
setUpRateLimitButton();
logoutButton.addEventListener("click", () => logout("You have been logged out."));
window.addEventListener("hashchange", router);
start();
