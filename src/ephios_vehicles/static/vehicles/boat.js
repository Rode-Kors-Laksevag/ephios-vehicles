// Boat mode: the running clocks and the crew cards.
(() => {
    document.querySelectorAll("[data-bm-confirm]").forEach(link => link.addEventListener("click", event => {
        if (!window.confirm(link.dataset.bmConfirm)) event.preventDefault();
    }));

    const pad = number => String(number).padStart(2, "0");
    const hms = seconds => `${pad(Math.floor(seconds / 3600))}:${pad(Math.floor(seconds / 60) % 60)}:${pad(seconds % 60)}`;

    function tick() {
        const now = Date.now() / 1000;
        document.querySelectorAll("[data-timer-since]").forEach(element => {
            const since = Number(element.dataset.timerSince);
            const base = Number(element.dataset.timerBase || 0);
            element.textContent = hms(Math.max(0, Math.floor(base + now - since)));
        });
    }
    tick();
    setInterval(tick, 1000);

    // A form's save button stays off until the form is filled in: every required field, or for
    // data-complete="any" at least one line of text.
    function filledIn(form) {
        if (form.dataset.complete === "any") {
            return [...form.elements].some(field => field.matches('input[type="text"], textarea') && field.value.trim());
        }
        return form.checkValidity();
    }
    function updateSaving() {
        document.querySelectorAll("form[data-complete]").forEach(form => {
            const filled = filledIn(form);
            form.querySelectorAll('button:not([type="button"])').forEach(button => { button.disabled = !filled; });
        });
    }
    updateSaving();
    document.addEventListener("input", updateSaving);
    document.addEventListener("change", updateSaving);

    // A form on the boat page posts in the background and the fresh controls replace the old, so the
    // page keeps its scroll. A redirect elsewhere is followed; a refused request posts as usual.
    const SWAPPED = ["#messages", ".bm-find", ".bm-main"];
    document.addEventListener("submit", async event => {
        const form = event.target;
        if (form.method !== "post" || !form.closest(".bm-find, .bm-main") || "plain" in form.dataset) return;
        event.preventDefault();
        const data = new FormData(form);
        if (event.submitter?.name) data.append(event.submitter.name, event.submitter.value);
        const response = await fetch(form.action, {method: "POST", body: data}).catch(() => null);
        if (!response?.ok) {
            form.dataset.plain = "";
            form.requestSubmit(event.submitter);
            return;
        }
        const landed = new URL(response.url);
        const page = new DOMParser().parseFromString(await response.text(), "text/html");
        const pairs = SWAPPED.map(selector => [document.querySelector(selector), page.querySelector(selector)]);
        if (landed.pathname !== location.pathname || pairs.some(([current, fresh]) => !current || !fresh)) {
            location.assign(landed);
            return;
        }
        pairs.forEach(([current, fresh]) => current.replaceWith(fresh));
        handleForms($(".bm-main"));
        updateSaving();
        tick();
        openSearch(landed.searchParams.get("open"));
    });

    // A crew card opens its search; the person picked is sent at once. The handlers sit on the
    // document, so they outlive the swaps.
    function openSearch(role) {
        if (role) $(`.bm-slot[data-role="${role}"]`).not(".bm-filled").last().find("select").select2("open");
    }
    $(document).on("click", ".bm-slot .bm-crew", function () {
        $(this).closest(".bm-slot").find("select").select2("open");
    });
    $(document).on("select2:select", ".bm-slot select", function () {
        this.form.requestSubmit();
    });
    $(() => openSearch(new URLSearchParams(location.search).get("open")));
})();
