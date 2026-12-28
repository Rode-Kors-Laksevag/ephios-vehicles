const initVehicleForm = () => {
    const typeField = document.getElementById("id_type");
    const boatSection = document.getElementById("boat-qualifications-section");
    if (!typeField || !boatSection) {
        return;
    }
    const sync = () => {
        boatSection.hidden = typeField.value !== "boat";
    };
    typeField.addEventListener("change", sync);
    sync();
};

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initVehicleForm);
} else {
    initVehicleForm();
}
