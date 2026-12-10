// A classic script so contact also works when index.html is opened directly with file://.
// Keep this independent of the interview app's ES modules, API and camera setup.
(() => {
  const dialog = document.getElementById("pavlos-dialog");
  const topic = document.getElementById("pavlos-topic");
  const email = document.getElementById("pavlos-email");

  function updateDraft() {
    const body = "Hi Pavlos,\n\nI've been practicing with our InterviewLens class project and would appreciate your advice on " +
      topic.value.toLowerCase() + ". Would you be available to point me in the right direction?\n\nThank you!";
    email.href = "mailto:pavlos@seas.harvard.edu?subject=" + encodeURIComponent("Interview guidance: " + topic.value) +
      "&body=" + encodeURIComponent(body);
  }

  // "pavlos:open" lets the interview page end think time first, or say no while it records (the modal would hide
  // Stop). Without app.js (file://) nothing listens, and the dialog opens.
  document.querySelectorAll("[data-pavlos]").forEach((button) => button.addEventListener("click", () => {
    if (!document.dispatchEvent(new Event("pavlos:open", { cancelable: true }))) return;
    updateDraft();
    if (!dialog.open) dialog.showModal();
  }));
  document.getElementById("pavlos-close").addEventListener("click", () => dialog.close());
  topic.addEventListener("change", updateDraft);
})();
