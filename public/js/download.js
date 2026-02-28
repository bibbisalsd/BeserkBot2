/* eslint-disable @typescript-eslint/no-unused-vars */
async function downloadZip() {
  const email = window.prompt("Enter your email for license delivery:");
  if (!email) {
    return;
  }

  try {
    const response = await fetch("/api/checkout/create", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: email.trim() }),
    });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.message || "Unable to start checkout.");
    }
    if (!data.checkoutUrl) {
      throw new Error("Missing checkout URL.");
    }
    window.location.href = data.checkoutUrl;
  } catch (error) {
    const message = error instanceof Error ? error.message : "Unexpected error.";
    window.alert(message);
  }
}
