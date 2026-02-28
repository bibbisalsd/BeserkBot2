import test from "node:test";
import assert from "node:assert/strict";
import { isLicenseActive } from "../src/lib/license";
import {
  deriveInvoiceLicenseStatus,
  normalizeMachineId,
  unixToDate,
} from "../src/lib/stripe-events";

test("isLicenseActive allows active status before period end", () => {
  const now = new Date("2026-02-28T00:00:00Z");
  const periodEnd = new Date("2026-03-28T00:00:00Z");
  assert.equal(isLicenseActive("active", periodEnd, now), true);
});

test("isLicenseActive denies expired periods", () => {
  const now = new Date("2026-02-28T00:00:00Z");
  const periodEnd = new Date("2026-02-20T00:00:00Z");
  assert.equal(isLicenseActive("active", periodEnd, now), false);
});

test("isLicenseActive denies disabled statuses", () => {
  const now = new Date("2026-02-28T00:00:00Z");
  const periodEnd = new Date("2026-03-28T00:00:00Z");
  assert.equal(isLicenseActive("unpaid", periodEnd, now), false);
  assert.equal(isLicenseActive("incomplete_expired", periodEnd, now), false);
});

test("deriveInvoiceLicenseStatus maps Stripe invoice events", () => {
  assert.equal(deriveInvoiceLicenseStatus("invoice.paid"), "active");
  assert.equal(deriveInvoiceLicenseStatus("invoice.payment_failed"), "past_due");
});

test("normalizeMachineId trims and normalizes casing", () => {
  assert.equal(
    normalizeMachineId("  ABcd-1234-EF  "),
    "abcd-1234-ef",
  );
});

test("unixToDate converts unix seconds into Date", () => {
  const output = unixToDate(1700000000);
  assert.equal(output?.toISOString(), "2023-11-14T22:13:20.000Z");
  assert.equal(unixToDate(null), null);
});
