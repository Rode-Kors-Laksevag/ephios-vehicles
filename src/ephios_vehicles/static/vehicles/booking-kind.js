// Says what a type that takes the vehicle out of use means, as soon as it is picked, and swaps in
// the picked type's default description while the description is still the previous type's.
document.addEventListener("DOMContentLoaded", () => {
    const kind = document.querySelector("select[data-unavailable]");
    const warning = document.getElementById("unavailable-warning");
    const description = document.querySelector("textarea[name=description]");
    const unavailable = JSON.parse(kind.dataset.unavailable);
    const descriptions = JSON.parse(kind.dataset.descriptions);
    const normalize = (text) => (text || "").replace(/\r\n/g, "\n");
    const show = () => { warning.hidden = !unavailable.includes(kind.value); };
    let previous = kind.value;
    kind.addEventListener("change", () => {
        show();
        if (normalize(description.value) === normalize(descriptions[previous])) {
            description.value = descriptions[kind.value] || "";
        }
        previous = kind.value;
    });
    show();
});
