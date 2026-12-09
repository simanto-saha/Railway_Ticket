(function () {
    const script = document.currentScript ||
        document.querySelector("script[data-activity-url]");
    const activityUrl = script && script.dataset.activityUrl;
    const csrfInput = document.querySelector('[name="csrfmiddlewaretoken"]');
    if (!activityUrl || !csrfInput) return;

    const throttleMs = 5000;
    let lastSentAt = 0;
    let scheduledPing;

    function pingActivity() {
        const remainingMs = throttleMs - (Date.now() - lastSentAt);
        if (remainingMs > 0) {
            if (!scheduledPing) {
                scheduledPing = window.setTimeout(function () {
                    scheduledPing = null;
                    pingActivity();
                }, remainingMs);
            }
            return;
        }

        lastSentAt = Date.now();
        fetch(activityUrl, {
            method: "POST",
            credentials: "same-origin",
            keepalive: true,
            headers: {
                "X-CSRFToken": csrfInput.value,
                "X-Requested-With": "XMLHttpRequest"
            }
        }).then(function (response) {
            if (!response.ok) {
                throw new Error("Session activity request failed: " + response.status);
            }
        }).catch(function (error) {
            console.error("Could not refresh the idle session timeout.", error);
        });
    }

    document.addEventListener("click", pingActivity, { passive: true });
    document.addEventListener("pointerdown", pingActivity, { passive: true });
    document.addEventListener("keydown", pingActivity, { passive: true });
    document.addEventListener("touchstart", pingActivity, { passive: true });
    document.addEventListener("scroll", pingActivity, { capture: true, passive: true });
})();
