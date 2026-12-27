// Starting a drive: the reason field only opens for the purpose "Other".
document.addEventListener("change", event => {
    if (event.target.name !== "purpose") return;
    const comment = event.target.form.elements.comment;
    const other = event.target.value === "other";
    comment.hidden = comment.disabled = !other;
    comment.required = other;
});

// The vehicle page: choosing another vehicle opens that vehicle's page.
document.getElementById("details-vehicle")?.addEventListener("change", event => {
    window.location.href = event.target.value;
});
