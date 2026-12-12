(function () {
  async function apiJson(url, options = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      let msg = "Request failed.";
      if (typeof data.detail === "string") {
        msg = data.detail;
      } else if (Array.isArray(data.detail)) {
        msg = data.detail
          .map((d) => {
            const loc = Array.isArray(d.loc) ? d.loc.slice(1).join(".") : "";
            return loc ? `${loc}: ${d.msg}` : d.msg;
          })
          .join("; ");
      }
      throw new Error(msg);
    }
    return data;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function statusText(color) {
    if (color === "red") return "Alarm";
    if (color === "amber") return "Watch";
    return "Normal";
  }

  function renderStatus(color, customLabel) {
    const cls = color === "red" ? "marker-red" : color === "amber" ? "marker-amber" : "marker-green";
    const text = customLabel || statusText(color);
    return `<span class="status-cell"><span class="status-marker ${cls}"></span><span>${escapeHtml(text)}</span></span>`;
  }

  window.BioPlant = {
    apiJson,
    escapeHtml,
    statusText,
    renderStatus,
  };
})();
