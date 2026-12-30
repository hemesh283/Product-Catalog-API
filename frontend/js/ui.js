// Small helpers that any page can use.

const priceFormatter = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
});

export function formatPrice(paise) {
  return priceFormatter.format(paise / 100);
}

export function createImage(product) {
  const img = document.createElement("img");
  img.src = product.image_url;
  img.alt = product.name;
  img.loading = "lazy";
  return img;
}

export function createStockLabel(stock) {
  const label = document.createElement("span");
  if (stock === 0) {
    label.className = "stock none";
    label.textContent = "Out of stock";
  } else if (stock <= 5) {
    label.className = "stock low";
    label.textContent = `Only ${stock} left`;
  } else {
    label.className = "stock";
    label.textContent = "In stock";
  }
  return label;
}
