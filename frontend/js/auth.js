// The login and registration forms, and the messages shown when a session ends.

import { setToken } from "./api.js";

const SESSION_MESSAGES = {
  token_expired: "Your session has expired. Please log in again.",
  account_disabled: "Your account has been disabled.",
};

const loginSection = document.getElementById("login");
const loginForm = document.getElementById("login-form");
const loginEmail = document.getElementById("login-email");
const loginPassword = document.getElementById("login-password");
const loginError = document.getElementById("login-error");

const registerSection = document.getElementById("register");
const registerForm = document.getElementById("register-form");
const registerEmail = document.getElementById("register-email");
const registerPassword = document.getElementById("register-password");
const registerRepeat = document.getElementById("register-repeat");
const registerError = document.getElementById("register-error");

export function sessionMessage(error) {
  return SESSION_MESSAGES[error.code] ?? "Please log in again.";
}

// ---------- Showing and hiding ----------

export function hideForms() {
  loginSection.hidden = true;
  registerSection.hidden = true;
  loginPassword.value = "";
  registerForm.reset();
}

export function showLoginForm(message) {
  hideForms();
  loginSection.hidden = false;
  loginError.textContent = message;
  loginEmail.focus();
}

export function showRegisterForm() {
  hideForms();
  registerSection.hidden = false;
  registerError.textContent = "";
  registerEmail.focus();
}

// ---------- Requests ----------

async function post(url, options) {
  let response;
  try {
    response = await fetch(url, { method: "POST", ...options });
  } catch {
    throw new Error("Could not reach the server. Try again.");
  }

  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(errorMessage(response, data.detail));
  }
  return data;
}

function errorMessage(response, detail) {
  if (response.status === 429) {
    return `Too many attempts. Try again in ${response.headers.get("Retry-After") || "60"} s.`;
  }
  if (typeof detail === "string") return detail;
  // A 422 has a list of problems, each with the field ("loc") and the reason ("msg").
  if (Array.isArray(detail)) {
    return detail.map((problem) => `${problem.loc.at(-1)}: ${problem.msg}`).join(". ");
  }
  return "Something went wrong. Try again.";
}

async function logIn(email, password) {
  // Login expects form fields, so the body is URLSearchParams.
  const body = new URLSearchParams({ username: email, password });
  const data = await post("/api/auth/login", { body });
  setToken(data.access_token);
}

async function register(email, password) {
  // Registration expects JSON, so we say so in the header.
  await post("/api/auth/register", {
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
}

// ---------- Submitting ----------

function onSubmit(form, errorEl, action) {
  const button = form.querySelector("button");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    errorEl.textContent = "";
    button.disabled = true;
    try {
      await action();
    } catch (error) {
      errorEl.textContent = error.message;
    }
    button.disabled = false;
  });
}

// onLogin is given by app.js, so this file never has to import app.js.
export function setUpForms(onLogin) {
  onSubmit(loginForm, loginError, async () => {
    await logIn(loginEmail.value, loginPassword.value);
    await onLogin();
  });

  onSubmit(registerForm, registerError, async () => {
    const email = registerEmail.value;
    const password = registerPassword.value;
    if (password !== registerRepeat.value) {
      throw new Error("The passwords don't match.");
    }

    await register(email, password);
    try {
      await logIn(email, password);
    } catch {
      // The account exists, so an error here would be misleading.
      history.replaceState(null, "", "#/");
      showLoginForm("Your account was created. Please log in.");
      return;
    }
    await onLogin();
  });
}
