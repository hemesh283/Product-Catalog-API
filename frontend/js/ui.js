// Small helpers that any page can use.

const priceFormatter = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
});

export function formatPrice(paise) {
  return priceFormatter.format(paise / 100);
}
