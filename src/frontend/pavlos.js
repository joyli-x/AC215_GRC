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

  document.querySelectorAll("[data-pavlos]").forEach((button) => button.addEventListener("click", () => {
    updateDraft();
    if (!dialog.open) dialog.showModal();
  }));
  document.getElementById("pavlos-close").addEventListener("click", () => dialog.close());
  topic.addEventListener("change", updateDraft);
})();
