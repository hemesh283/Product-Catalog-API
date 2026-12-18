const TOKEN_KEY = "catalog_token";

const statusEl = document.getElementById("status");
const metaEl = document.getElementById("meta");
const viewEl = document.getElementById("view");
const loginSection = document.getElementById("login");
const loginForm = document.getElementById("login-form");
const loginEmail = document.getElementById("login-email");
const loginPassword = document.getElementById("login-password");
const loginError = document.getElementById("login-error");
const catalogSection = document.getElementById("catalog");
const sessionEl = document.getElementById("session");
const sessionUserEl = document.getElementById("session-user");
const logoutButton = document.getElementById("logout-button");
const demoButton = document.getElementById("demo-button");
const demoResults = document.getElementById("demo-results");

const priceFormatter = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
});

let countdownTimer = null;

class RateLimitError extends Error {
  constructor(retryAfter, limit, windowSeconds) {
    super("Too many requests");
    this.retryAfter = retryAfter;
    this.limit = limit;
    this.windowSeconds = windowSeconds;
  }
}

const SESSION_MESSAGES = {
  token_expired: "Your session has expired. Please log in again.",
  account_disabled: "Your account has been disabled.",
};

class AuthError extends Error {
  constructor(code) {
    super(code);
    this.code = code;
  }
}

async function throwIfSessionEnded(response) {
  if (response.status !== 401 && response.status !== 403) return;
  const body = await response.clone().json().catch(() => ({}));
  if (response.status === 401 || body.code === "account_disabled") {
    throw new AuthError(body.code);
  }
}

// ---------- Token storage ----------
function sessionMessage(error) {
  return SESSION_MESSAGES[error.code] ?? "Please log in again.";
}

function getToken() {
  return sessionStorage.getItem(TOKEN_KEY);
}

function setToken(token) {
  sessionStorage.setItem(TOKEN_KEY, token);
}

function clearToken() {
  sessionStorage.removeItem(TOKEN_KEY);
}

function authHeaders() {
  const token = getToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

// ---------- API calls ----------

function formatPrice(paise) {
  return priceFormatter.format(paise / 100);
}

async function fetchJson(url) {
  const started = performance.now();
  const response = await fetch(url, { headers: authHeaders() });
  const elapsedMs = Math.round(performance.now() - started);

  await throwIfSessionEnded(response);
    function sessionMessage(error) {
    return SESSION_MESSAGES[error.code] ?? "Please log in again.";
  }

  if (response.status === 429) {
    const body = await response.json().catch(() => ({}));
    const retryAfter = Number(response.headers.get("Retry-After")) || 60;
    throw new RateLimitError(retryAfter, body.limit, body.window_seconds);
  }

  if (!response.ok) {
    throw new Error(`Request failed with status ${response.status}`);
  }

  const data = await response.json();
  return { data, cache: response.headers.get("X-Cache"), elapsedMs };
}

// ---------- Screens ----------

function stopCountdown() {
  if (countdownTimer) {
    clearInterval(countdownTimer);
    countdownTimer = null;
  }
}

function showLogin(message = "") {
  stopCountdown();
  sessionEl.hidden = true;
  catalogSection.hidden = true;
  loginSection.hidden = false;
  loginError.textContent = message;
  loginPassword.value = "";
  loginEmail.focus();
}

function logout(message) {
  clearToken();
  showLogin(message);
}

function showCatalog(user) {
  loginSection.hidden = true;
  catalogSection.hidden = false;
  sessionEl.hidden = false;
  sessionUserEl.textContent = `Logged in as ${user.email} (${user.role})`;
  router();
}

async function start() {
  if (!getToken()) {
    showLogin();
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

// ---------- Login and logout ----------

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  loginError.textContent = "";

  const body = new URLSearchParams({
    username: loginEmail.value,
    password: loginPassword.value,
  });

  try {
    const response = await fetch("/api/auth/login", { method: "POST", body });

    if (response.status === 429) {
      const retryAfter = response.headers.get("Retry-After") || "60";
      loginError.textContent = `Too many attempts. Try again in ${retryAfter} s.`;
      return;
    }

    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      loginError.textContent = typeof data.detail === "string" ? data.detail : "Login failed";
      return;
    }

    setToken(data.access_token);
    loginPassword.value = "";
    await start();
  } catch (error) {
    loginError.textContent = "Could not reach the server. Try again.";
  }
});

logoutButton.addEventListener("click", () => logout("You have been logged out."));

// ---------- Rendering ----------

function renderMeta({ cache, elapsedMs }) {
  metaEl.replaceChildren();
  if (!cache) {
    return;
  }
  const badge = document.createElement("span");
  badge.className = cache === "HIT" ? "badge hit" : "badge miss";
  badge.textContent = `Cache ${cache}`;
  metaEl.append(badge, `${elapsedMs} ms`);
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

function createImage(product) {
  const img = document.createElement("img");
  img.src = product.image_url;
  img.alt = product.name;
  img.loading = "lazy";
  return img;
}

function renderGrid(products) {
  const grid = document.createElement("div");
  grid.className = "grid";

  for (const product of products) {
    const card = document.createElement("a");
    card.className = "card";
    card.href = `#/products/${product.id}`;

    const body = document.createElement("div");
    body.className = "card-body";

    const name = document.createElement("h2");
    name.textContent = product.name;

    const price = document.createElement("p");
    price.className = "price";
    price.textContent = formatPrice(product.price_paise);

    body.append(name, price);
    card.append(createImage(product), body);
    grid.append(card);
  }

  viewEl.replaceChildren(grid);
}

function renderDetail(product) {
  const back = document.createElement("a");
  back.href = "#/";
  back.className = "back";
  back.textContent = "← All products";

  const detail = document.createElement("article");
  detail.className = "detail";

  const info = document.createElement("div");
  info.className = "detail-info";

  const name = document.createElement("h2");
  name.textContent = product.name;

  const price = document.createElement("p");
  price.className = "price";
  price.textContent = formatPrice(product.price_paise);

  const description = document.createElement("p");
  description.textContent = product.description;

  info.append(name, price, description);
  detail.append(createImage(product), info);
  viewEl.replaceChildren(back, detail);
}

// ---------- Routing ----------

async function router() {
  stopCountdown();
  if (!getToken()) {
    return;
  }

  const match = location.hash.match(/^#\/products\/(\d+)$/);
  statusEl.textContent = "Loading…";
  metaEl.replaceChildren();
  viewEl.replaceChildren();

  try {
    if (match) {
      const result = await fetchJson(`/api/products/${match[1]}`);
      renderDetail(result.data);
      renderMeta(result);
    } else {
      const result = await fetchJson("/api/products");
      renderGrid(result.data);
      renderMeta(result);
    }
    statusEl.textContent = "";
  } catch (error) {
    if (error instanceof AuthError) {
      logout(sessionMessage(error));
    } else if (error instanceof RateLimitError) {
      showRateLimit(error);
    } else {
      statusEl.textContent = `Could not load: ${error.message}`;
    }
  }
}

// ---------- Rate-limit demo ----------

async function runRateLimitDemo() {
  demoButton.disabled = true;
  demoResults.replaceChildren();

  for (let i = 1; i <= 11; i++) {
    const item = document.createElement("li");
    try {
      const response = await fetch("/api/products", { headers: authHeaders() });
      if (response.ok) {
        item.className = "ok";
        item.textContent = `${i}: ${response.status}`;
      } else {
        const retryAfter = response.headers.get("Retry-After");
        item.className = "blocked";
        item.textContent = retryAfter
          ? `${i}: ${response.status} (retry in ${retryAfter} s)`
          : `${i}: ${response.status}`;
      }
    } catch (error) {
      item.className = "blocked";
      item.textContent = `${i}: network error`;
    }
    demoResults.append(item);
  }

  demoButton.disabled = false;
}

demoButton.addEventListener("click", runRateLimitDemo);
window.addEventListener("hashchange", router);
start();