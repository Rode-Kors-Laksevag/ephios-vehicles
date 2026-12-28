const initIntegrationForm = () => {
    const serviceField = document.getElementById("id_service");
    const svvSection = document.getElementById("svv-credentials-section");
    const bwSection = document.getElementById("barentswatch-credentials-section");
    if (!serviceField || !svvSection || !bwSection) {
        return;
    }
    const sync = () => {
        svvSection.hidden = serviceField.value !== "statens_vegvesen";
        bwSection.hidden = serviceField.value !== "barentswatch_ais";
    };
    serviceField.addEventListener("change", sync);
    sync();
};

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initIntegrationForm);
} else {
    initIntegrationForm();
}
