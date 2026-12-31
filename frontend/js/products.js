// The product list, the product page and the rate limit button.

import { fetchJson, RateLimitError } from "./api.js";
import { createAddButton } from "./cart.js";
import { createImage, createStockLabel, formatPrice } from "./ui.js";

const MAX_DEMO_REQUESTS = 200;

const demoButton = document.getElementById("demo-button");
const demoResults = document.getElementById("demo-results");

// These load a page and hand its content back. The router decides whether to draw it.

export async function loadProductList() {
  const result = await fetchJson("/api/products");
  return { content: [createGrid(result.data)], meta: createMeta(result) };
}

export async function loadProduct(id) {
  const result = await fetchJson(`/api/products/${id}`);
  return { content: createDetail(result.data), meta: createMeta(result) };
}

function createMeta({ cache, elapsedMs }) {
  if (!cache) {
    return [];
  }
  const badge = document.createElement("span");
  badge.className = cache === "HIT" ? "badge hit" : "badge miss";
  badge.textContent = `Cache ${cache}`;
  return [badge, `${elapsedMs} ms`];
}

function createGrid(products) {
  const grid = document.createElement("div");
  grid.className = "grid";

  for (const product of products) {
    const card = document.createElement("div");
    card.className = "card";

    const link = document.createElement("a");
    link.href = `#/products/${product.id}`;

    const body = document.createElement("div");
    body.className = "card-body";

    const name = document.createElement("h2");
    name.textContent = product.name;

    const price = document.createElement("p");
    price.className = "price";
    price.textContent = formatPrice(product.price_paise);

    body.append(name, price);
    link.append(createImage(product), body);

    const buy = document.createElement("div");
    buy.className = "card-buy";
    buy.append(createStockLabel(product.stock), createAddButton(product));

    card.append(link, buy);
    grid.append(card);
  }

  return grid;
}

function createDetail(product) {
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

  const buy = document.createElement("div");
  buy.className = "detail-buy";
  buy.append(createStockLabel(product.stock), createAddButton(product));

  info.append(name, price, description, buy);
  detail.append(createImage(product), info);
  return [back, detail];
}

// ---------- Rate limit button ----------

async function testRateLimit() {
  demoButton.disabled = true;
  let allowed = 0;

  try {
    while (allowed < MAX_DEMO_REQUESTS) {
      await fetchJson("/api/products");
      allowed += 1;
      demoResults.textContent = `${allowed} allowed…`;
    }
    demoResults.textContent = `${allowed} allowed, none blocked.`;
  } catch (error) {
    demoResults.textContent = error instanceof RateLimitError
      ? `${allowed} allowed, then blocked. Try again in ${error.retryAfter} s.`
      : `Stopped after ${allowed} requests: something went wrong.`;
  }

  demoButton.disabled = false;
}

export function setUpRateLimitButton() {
  demoButton.addEventListener("click", testRateLimit);
}
