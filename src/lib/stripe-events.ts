export function unixToDate(unixSeconds: number | null | undefined): Date | null {
  if (!unixSeconds) {
    return null;
  }
  return new Date(unixSeconds * 1000);
}

export function deriveInvoiceLicenseStatus(eventType: string): string {
  return eventType === "invoice.payment_failed" ? "past_due" : "active";
}

export function normalizeMachineId(machineId: string): string {
  return machineId.trim().toLowerCase();
}
