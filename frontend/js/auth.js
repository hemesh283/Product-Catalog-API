// The login form, and the messages shown when a session ends.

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

export function sessionMessage(error) {
  return SESSION_MESSAGES[error.code] ?? "Please log in again.";
}

export function showLoginForm(message) {
  loginSection.hidden = false;
  loginError.textContent = message;
  loginPassword.value = "";
  loginEmail.focus();
}

export function hideLoginForm() {
  loginSection.hidden = true;
}

// onLogin is given by app.js, so this file never has to import app.js.
export function setUpLoginForm(onLogin) {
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
      await onLogin();
    } catch (error) {
      loginError.textContent = "Could not reach the server. Try again.";
    }
  });
}
