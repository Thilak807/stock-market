document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("analysisForm");
    const loadingOverlay = document.getElementById("loadingOverlay");
    const themeToggle = document.getElementById("themeToggle");
    const body = document.body;

    const savedTheme = localStorage.getItem("stock-dashboard-theme");
    if (savedTheme === "dark") {
        body.classList.remove("theme-light");
        body.classList.add("theme-dark");
    }

    if (form && loadingOverlay) {
        form.addEventListener("submit", () => {
            loadingOverlay.classList.remove("d-none");
        });
    }

    if (themeToggle) {
        themeToggle.addEventListener("click", () => {
            const darkEnabled = body.classList.toggle("theme-dark");
            body.classList.toggle("theme-light", !darkEnabled);
            localStorage.setItem("stock-dashboard-theme", darkEnabled ? "dark" : "light");
        });
    }
});