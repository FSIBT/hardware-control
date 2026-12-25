// A search field above each table with the class "hc-search"
document.addEventListener("DOMContentLoaded", () => {
  for (const table of document.querySelectorAll("table.hc-search")) {
    const field = document.createElement("input");
    field.type = "search";
    field.placeholder = "Search, e.g. power supply or Keysight";
    field.setAttribute("aria-label", "Search in the table");
    field.className = "form-control hc-search-field";
    const nothing = document.createElement("p");
    nothing.textContent = "Nothing found.";
    nothing.hidden = true;
    const box = table.closest(".pst-scrollable-table-container") ?? table;
    box.before(field);
    box.after(nothing);
    const rows = [...table.tBodies[0].rows];
    field.addEventListener("input", () => {
      const words = field.value.toLowerCase().split(/\s+/);
      for (const row of rows) {
        const text = row.textContent.toLowerCase();
        row.hidden = !words.every((word) => text.includes(word));
      }
      nothing.hidden = rows.some((row) => !row.hidden);
    });
  }
});
