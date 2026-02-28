import { sql } from "@vercel/postgres";
import { getEnv } from "./env";
import {
  decryptLicenseKey,
  encryptLicenseKey,
  hashLicenseKey,
  makeLicenseKey,
  maskLicenseKey,
} from "./security";

export type LicenseRecord = {
  id: number;
  productCode: string;
  keyHash: string;
  maskedKey: string;
  encryptedLicenseKey: string;
  customerEmail: string;
  stripeCustomerId: string | null;
  stripeSubscriptionId: string | null;
  status: string;
  currentPeriodEnd: Date | null;
  offlineGraceSec: number;
  lastMachineId: string | null;
  createdAt: Date;
  updatedAt: Date;
};

export type CheckoutSessionRecord = {
  id: number;
  stripeCheckoutSessionId: string;
  customerEmail: string;
  licenseId: number | null;
  status: string;
};

function toDate(value: unknown): Date | null {
  if (value === null || value === undefined || value === "") {
    return null;
  }
  if (value instanceof Date) {
    return isNaN(value.getTime()) ? null : value;
  }
  const d = new Date(String(value));
  return isNaN(d.getTime()) ? null : d;
}

function mapLicenseRow(row: Record<string, unknown>): LicenseRecord {
  return {
    id: Number(row.id),
    productCode: String(row.product_code),
    keyHash: String(row.key_hash),
    maskedKey: String(row.masked_key),
    encryptedLicenseKey: String(row.encrypted_license_key),
    customerEmail: String(row.customer_email),
    stripeCustomerId:
      row.stripe_customer_id === null ? null : String(row.stripe_customer_id),
    stripeSubscriptionId:
      row.stripe_subscription_id === null
        ? null
        : String(row.stripe_subscription_id),
    status: String(row.status),
    currentPeriodEnd: toDate(row.current_period_end),
    offlineGraceSec: Number(row.offline_grace_sec),
    lastMachineId: row.last_machine_id === null ? null : String(row.last_machine_id),
    createdAt: toDate(row.created_at) ?? new Date(),
    updatedAt: toDate(row.updated_at) ?? new Date(),
  };
}

export function isLicenseActive(
  status: string,
  currentPeriodEnd: Date | null,
  now = new Date(),
): boolean {
  const disabledStatuses = new Set([
    "incomplete_expired",
    "unpaid",
    "paused",
    "revoked",
  ]);
  if (disabledStatuses.has(status.toLowerCase())) {
    return false;
  }
  if (!currentPeriodEnd) {
    return false;
  }
  return now <= currentPeriodEnd;
}

export async function createPendingLicense(customerEmail: string): Promise<{
  record: LicenseRecord;
  rawLicenseKey: string;
}> {
  const env = getEnv();
  const rawLicenseKey = makeLicenseKey();
  const keyHash = hashLicenseKey(rawLicenseKey);
  const masked = maskLicenseKey(rawLicenseKey);
  const encrypted = encryptLicenseKey(rawLicenseKey);
  const periodEnd = new Date(Date.now() + 1000 * 60 * 30);

  const result = await sql`
    INSERT INTO licenses (
      product_code,
      key_hash,
      masked_key,
      encrypted_license_key,
      customer_email,
      status,
      current_period_end,
      offline_grace_sec
    )
    VALUES (
      ${env.PLUGIN_PRODUCT_CODE},
      ${keyHash},
      ${masked},
      ${encrypted},
      ${customerEmail},
      'pending',
      ${periodEnd.toISOString()},
      ${env.OFFLINE_GRACE_SEC}
    )
    RETURNING *;
  `;

  return {
    record: mapLicenseRow(result.rows[0]),
    rawLicenseKey,
  };
}

export async function upsertCustomer(
  email: string,
  stripeCustomerId: string | null,
): Promise<void> {
  await sql`
    INSERT INTO customers (email, stripe_customer_id)
    VALUES (${email}, ${stripeCustomerId})
    ON CONFLICT (email)
    DO UPDATE SET
      stripe_customer_id = COALESCE(EXCLUDED.stripe_customer_id, customers.stripe_customer_id),
      updated_at = NOW();
  `;
}

export async function insertCheckoutSession(
  stripeCheckoutSessionId: string,
  customerEmail: string,
  licenseId: number | null,
): Promise<void> {
  await sql`
    INSERT INTO checkout_sessions (
      stripe_checkout_session_id,
      customer_email,
      license_id,
      status
    )
    VALUES (${stripeCheckoutSessionId}, ${customerEmail}, ${licenseId}, 'created')
    ON CONFLICT (stripe_checkout_session_id)
    DO UPDATE SET
      customer_email = EXCLUDED.customer_email,
      license_id = EXCLUDED.license_id,
      updated_at = NOW();
  `;
}

export async function markCheckoutSessionStatus(
  stripeCheckoutSessionId: string,
  status: string,
): Promise<void> {
  await sql`
    UPDATE checkout_sessions
    SET status = ${status}, updated_at = NOW()
    WHERE stripe_checkout_session_id = ${stripeCheckoutSessionId};
  `;
}

export async function getLicenseByCheckoutSessionId(
  stripeCheckoutSessionId: string,
): Promise<LicenseRecord | null> {
  const result = await sql`
    SELECT l.*
    FROM checkout_sessions cs
    JOIN licenses l ON l.id = cs.license_id
    WHERE cs.stripe_checkout_session_id = ${stripeCheckoutSessionId}
    LIMIT 1;
  `;
  if (!result.rows.length) {
    return null;
  }
  return mapLicenseRow(result.rows[0]);
}

export async function getLicenseByHash(
  keyHash: string,
): Promise<LicenseRecord | null> {
  const result = await sql`
    SELECT *
    FROM licenses
    WHERE key_hash = ${keyHash}
    LIMIT 1;
  `;
  if (!result.rows.length) {
    return null;
  }
  return mapLicenseRow(result.rows[0]);
}

export async function getLicenseById(id: number): Promise<LicenseRecord | null> {
  const result = await sql`
    SELECT *
    FROM licenses
    WHERE id = ${id}
    LIMIT 1;
  `;
  if (!result.rows.length) {
    return null;
  }
  return mapLicenseRow(result.rows[0]);
}

export async function setLicenseSubscriptionState(args: {
  stripeSubscriptionId: string;
  stripeCustomerId: string | null;
  customerEmail: string | null;
  status: string;
  currentPeriodEnd: Date | null;
  cancelAtPeriodEnd: boolean;
  priceId: string | null;
}): Promise<void> {
  await sql`
    INSERT INTO subscriptions (
      stripe_subscription_id,
      stripe_customer_id,
      customer_email,
      status,
      cancel_at_period_end,
      current_period_end,
      price_id
    )
    VALUES (
      ${args.stripeSubscriptionId},
      ${args.stripeCustomerId},
      ${args.customerEmail},
      ${args.status},
      ${args.cancelAtPeriodEnd},
      ${args.currentPeriodEnd ? args.currentPeriodEnd.toISOString() : null},
      ${args.priceId}
    )
    ON CONFLICT (stripe_subscription_id)
    DO UPDATE SET
      stripe_customer_id = EXCLUDED.stripe_customer_id,
      customer_email = EXCLUDED.customer_email,
      status = EXCLUDED.status,
      cancel_at_period_end = EXCLUDED.cancel_at_period_end,
      current_period_end = EXCLUDED.current_period_end,
      price_id = EXCLUDED.price_id,
      updated_at = NOW();
  `;

  await sql`
    UPDATE licenses
    SET
      stripe_subscription_id = ${args.stripeSubscriptionId},
      stripe_customer_id = COALESCE(${args.stripeCustomerId}, stripe_customer_id),
      customer_email = COALESCE(${args.customerEmail}, customer_email),
      status = ${args.status},
      current_period_end = ${args.currentPeriodEnd ? args.currentPeriodEnd.toISOString() : null},
      updated_at = NOW()
    WHERE stripe_subscription_id = ${args.stripeSubscriptionId}
       OR stripe_customer_id = ${args.stripeCustomerId};
  `;
}

export async function linkLicenseToStripe(args: {
  licenseId: number;
  stripeSubscriptionId: string | null;
  stripeCustomerId: string | null;
  customerEmail: string;
  status: string;
  currentPeriodEnd: Date | null;
}): Promise<void> {
  await sql`
    UPDATE licenses
    SET
      stripe_subscription_id = ${args.stripeSubscriptionId},
      stripe_customer_id = ${args.stripeCustomerId},
      customer_email = ${args.customerEmail},
      status = ${args.status},
      current_period_end = ${args.currentPeriodEnd ? args.currentPeriodEnd.toISOString() : null},
      updated_at = NOW()
    WHERE id = ${args.licenseId};
  `;
}

export async function claimMachineSeat(args: {
  licenseId: number;
  machineId: string;
}): Promise<{ allowed: boolean; reason?: string }> {
  const seats = await sql`
    SELECT machine_id
    FROM license_activations
    WHERE license_id = ${args.licenseId}
    ORDER BY activated_at ASC;
  `;

  if (!seats.rows.length) {
    await sql`
      INSERT INTO license_activations (license_id, machine_id)
      VALUES (${args.licenseId}, ${args.machineId});
    `;
    await sql`
      UPDATE licenses
      SET last_machine_id = ${args.machineId}, last_validated_at = NOW(), updated_at = NOW()
      WHERE id = ${args.licenseId};
    `;
    return { allowed: true };
  }

  const machineIds = seats.rows.map((row) => String(row.machine_id));
  if (!machineIds.includes(args.machineId)) {
    return {
      allowed: false,
      reason:
        "This license is already activated on another machine. Contact support for a reset.",
    };
  }

  await sql`
    UPDATE license_activations
    SET last_seen_at = NOW()
    WHERE license_id = ${args.licenseId}
      AND machine_id = ${args.machineId};
  `;
  await sql`
    UPDATE licenses
    SET last_machine_id = ${args.machineId}, last_validated_at = NOW(), updated_at = NOW()
    WHERE id = ${args.licenseId};
  `;
  return { allowed: true };
}

export async function resetLicenseActivations(licenseId: number): Promise<number> {
  const result = await sql`
    DELETE FROM license_activations
    WHERE license_id = ${licenseId}
    RETURNING id;
  `;
  await sql`
    UPDATE licenses
    SET last_machine_id = NULL, updated_at = NOW()
    WHERE id = ${licenseId};
  `;
  return result.rowCount ?? 0;
}

export async function markWebhookProcessed(args: {
  eventId: string;
  eventType: string;
  payload: unknown;
}): Promise<boolean> {
  const result = await sql`
    INSERT INTO webhook_events (stripe_event_id, event_type, payload)
    VALUES (${args.eventId}, ${args.eventType}, ${JSON.stringify(args.payload)})
    ON CONFLICT (stripe_event_id)
    DO NOTHING
    RETURNING id;
  `;
  return result.rows.length > 0;
}

export function revealLicenseKey(record: LicenseRecord): string {
  return decryptLicenseKey(record.encryptedLicenseKey);
}

export { hashLicenseKey } from "./security";
