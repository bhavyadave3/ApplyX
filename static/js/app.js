(() => {
  const body = document.body;
  const sidebar = document.getElementById("sidebar");
  const collapse = document.getElementById("collapseToggle");
  const mobile = document.getElementById("menuToggle");

  if (collapse && sidebar) {
    if (localStorage.getItem("applyx-sidebar-collapsed") === "true") {
      body.classList.add("sidebar-collapsed");
    }
    collapse.addEventListener("click", () => {
      body.classList.toggle("sidebar-collapsed");
      localStorage.setItem(
        "applyx-sidebar-collapsed",
        String(body.classList.contains("sidebar-collapsed"))
      );
    });
  }

  if (mobile && sidebar) {
    mobile.addEventListener("click", () => {
      const open = sidebar.classList.toggle("sidebar-open");
      mobile.setAttribute("aria-expanded", String(open));
      body.classList.toggle("mobile-nav-open", open);
    });
  }

  document.querySelectorAll("[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
  });

  document.querySelectorAll(".flash-close").forEach((button) => {
    button.addEventListener("click", () => {
      const flash = button.closest(".flash");
      flash.classList.add("flash-leaving");
      window.setTimeout(() => flash.remove(), 180);
    });
  });

  const fileInput = document.getElementById("resumeFile");
  const fileName = document.getElementById("fileName");
  if (fileInput && fileName) {
    fileInput.addEventListener("change", () => {
      fileName.textContent = fileInput.files.length
        ? fileInput.files[0].name
        : "No file selected";
    });
  }

  const automationState = document.getElementById("automationState");
  if (automationState) {
    const title = automationState.querySelector(".automation-state-title");
    const detail = automationState.querySelector(".automation-state-detail");
    const statusUrl = automationState.dataset.statusUrl;
    const refreshStatus = async () => {
      try {
        const response = await fetch(statusUrl, { credentials: "same-origin" });
        if (!response.ok) throw new Error("Status unavailable");
        const result = await response.json();
        if (result.state === "starting") {
          window.setTimeout(refreshStatus, 1400);
          return;
        }
        title.textContent = result.state === "ready"
          ? "Browser is ready"
          : result.state === "error"
            ? "Browser could not start"
            : "Browser assistance closed";
        detail.textContent = result.error
          || (result.state === "ready"
            ? `${result.filled} contact field(s) prefilled. Review them before submitting.`
            : "Open the source link to continue manually.");
      } catch (_error) {
        detail.textContent = "Could not read browser status. Use the source link to continue manually.";
      }
    };
    if (title.textContent.includes("Opening")) window.setTimeout(refreshStatus, 1000);
  }

  document.querySelectorAll("form").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (event.defaultPrevented || form.dataset.confirm) return;
      const button = event.submitter;
      if (button && button.type === "submit" && !button.disabled) {
        button.dataset.originalText = button.innerHTML;
        button.innerHTML = '<span class="button-spinner" aria-hidden="true"></span> Working…';
        button.classList.add("is-loading");
      }
    });
  });
})();
