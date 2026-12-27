// Swaps in the picked type's default description while the description is still the previous type's.
document.addEventListener("DOMContentLoaded", () => {
    const kind = document.querySelector("select[data-descriptions]");
    const description = document.querySelector("textarea[name=description]");
    if (!kind || !description) {
        return;
    }
    const descriptions = JSON.parse(kind.dataset.descriptions);
    const normalize = (text) => (text || "").replace(/\r\n/g, "\n");
    let previous = kind.value;
    kind.addEventListener("change", () => {
        if (normalize(description.value) === normalize(descriptions[previous])) {
            description.value = descriptions[kind.value] || "";
        }
        previous = kind.value;
    });
});
