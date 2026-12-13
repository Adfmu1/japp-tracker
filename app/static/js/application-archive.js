const archiveForm = document.querySelector("[data-archive-form]");
const archiveCheckbox = archiveForm.querySelector('input[type="checkbox"]');
const archiveSaveButton = archiveForm.querySelector('button[type="submit"]');

archiveCheckbox.addEventListener("change", () => archiveForm.requestSubmit());
archiveSaveButton.remove();
archiveForm.addEventListener("submit", () => {
  archiveForm.inert = true;
});
window.addEventListener("pageshow", () => {
  archiveForm.inert = false;
});
