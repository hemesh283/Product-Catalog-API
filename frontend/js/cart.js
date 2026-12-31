// The shopping cart: saving it in the browser and drawing the cart page.
// Only product ids and quantities are saved, for example {"1": 2, "3": 1}.

import { fetchJson } from "./api.js";
import { createImage, createStockLabel, formatPrice } from "./ui.js";

const MAX_PER_PRODUCT = 100; // the API's limit per product in one order

let storageKey = null; // set by openCart, so each user has their own cart
let onChange = () => {}; // given by app.js, to update the count in the header

// ---------- Saving and reading ----------

export function setUpCart(onCartChange) {
  onChange = onCartChange;
}

export function openCart(userId) {
  storageKey = `cart_${userId}`;
  onChange(countItems());
}

function readCart() {
  try {
    return JSON.parse(sessionStorage.getItem(storageKey)) ?? {};
  } catch {
    return {}; // the saved text was damaged, so start with an empty cart
  }
}

function setQuantity(productId, quantity) {
  const cart = readCart();
  if (quantity > 0) {
    cart[productId] = quantity;
  } else {
    delete cart[productId];
  }
  sessionStorage.setItem(storageKey, JSON.stringify(cart));
  onChange(countItems());
}

function countItems() {
  return Object.values(readCart()).reduce((sum, quantity) => sum + quantity, 0);
}

function maxQuantity(product) {
  return Math.min(product.stock, MAX_PER_PRODUCT);
}

// ---------- "Add to cart" button ----------

export function createAddButton(product) {
  const button = createButton("Add to cart", () => {
    const quantity = readCart()[product.id] ?? 0;
    if (quantity >= maxQuantity(product)) {
      button.textContent = `You have all ${quantity}`;
    } else {
      setQuantity(product.id, quantity + 1);
      button.textContent = "Added ✓";
    }
    setTimeout(() => { button.textContent = "Add to cart"; }, 1200);
  });
  button.disabled = product.stock === 0;
  return button;
}

// ---------- Cart page ----------

export async function loadCart() {
  const { data: products } = await fetchJson("/api/products");
  const page = document.createElement("div");
  drawCart(page, products);
  return { content: [page], meta: [] };
}

// Fills the cart page. Also runs again after every change, without asking the API.
function drawCart(page, products) {
  const heading = document.createElement("h2");
  heading.textContent = "Your cart";

  const cart = readCart();
  if (Object.keys(cart).length === 0) {
    const empty = document.createElement("p");
    empty.textContent = "Your cart is empty. ";
    const link = document.createElement("a");
    link.href = "#/";
    link.className = "text-link";
    link.textContent = "See all products";
    empty.append(link);
    page.replaceChildren(heading, empty);
    return;
  }

  const list = document.createElement("ul");
  list.className = "cart";
  let totalPaise = 0;

  for (const [id, quantity] of Object.entries(cart)) {
    const product = products.find((item) => item.id === Number(id));
    if (product) {
      totalPaise += product.price_paise * quantity;
    }
    const redraw = () => drawCart(page, products);
    list.append(createRow(id, product, quantity, redraw));
  }

  const total = document.createElement("p");
  total.className = "cart-total";
  total.textContent = `Total: ${formatPrice(totalPaise)}`;

  page.replaceChildren(heading, list, total);
}

function createRow(id, product, quantity, redraw) {
  const row = document.createElement("li");

  // Save the new quantity, draw the cart again, and keep the keyboard focus on the same button.
  const change = (newQuantity, focusId) => {
    setQuantity(id, newQuantity);
    redraw();
    document.getElementById(focusId)?.focus();
  };

  const remove = createButton("Remove", () => change(0));
  remove.className = "quiet";

  if (!product) {
    const gone = document.createElement("p");
    gone.className = "cart-info";
    gone.textContent = "This product is no longer available.";
    row.append(gone, remove);
    return row;
  }

  const name = document.createElement("a");
  name.href = `#/products/${product.id}`;
  name.className = "cart-name";
  name.textContent = product.name;

  const price = document.createElement("span");
  price.textContent = `${formatPrice(product.price_paise)} each`;

  const info = document.createElement("div");
  info.className = "cart-info";
  info.append(name, price);
  if (quantity > maxQuantity(product)) {
    info.append(createStockLabel(product.stock));
  }

  const minus = createButton("−", () => change(quantity - 1, `minus-${id}`));
  minus.id = `minus-${id}`;
  minus.ariaLabel = `One less ${product.name}`;
  minus.disabled = quantity <= 1;

  const amount = document.createElement("span");
  amount.className = "amount";
  amount.textContent = quantity;

  const plus = createButton("+", () => change(quantity + 1, `plus-${id}`));
  plus.id = `plus-${id}`;
  plus.ariaLabel = `One more ${product.name}`;
  plus.disabled = quantity >= maxQuantity(product);

  const controls = document.createElement("div");
  controls.className = "cart-quantity";
  controls.append(minus, amount, plus);

  const lineTotal = document.createElement("strong");
  lineTotal.className = "cart-line-total";
  lineTotal.textContent = formatPrice(product.price_paise * quantity);

  row.append(createImage(product), info, controls, lineTotal, remove);
  return row;
}

function createButton(text, onClick) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = text;
  button.addEventListener("click", onClick);
  return button;
}
