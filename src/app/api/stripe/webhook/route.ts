import Stripe from "stripe";
import { NextResponse } from "next/server";
import { createDownloadToken } from "@/lib/download-token";
import { sendLicenseEmail } from "@/lib/email";
import { getEnv } from "@/lib/env";
import {
  getLicenseById,
  linkLicenseToStripe,
  markCheckoutSessionStatus,
  markWebhookProcessed,
  revealLicenseKey,
  setLicenseSubscriptionState,
  upsertCustomer,
} from "@/lib/license";
import { getStripe } from "@/lib/stripe";
import { deriveInvoiceLicenseStatus, unixToDate } from "@/lib/stripe-events";

export const runtime = "nodejs";

function stripeId(value: string | Stripe.Customer | Stripe.Subscription | null): string | null {
  if (!value) {
    return null;
  }
  return typeof value === "string" ? value : value.id;
}

function readUnixField(source: unknown, field: string): number | null {
  const maybeValue =
    source && typeof source === "object"
      ? (source as Record<string, unknown>)[field]
      : null;
  if (typeof maybeValue === "number") {
    return maybeValue;
  }
  return null;
}

function readStringField(source: unknown, field: string): string | null {
  const maybeValue =
    source && typeof source === "object"
      ? (source as Record<string, unknown>)[field]
      : null;
  if (typeof maybeValue === "string") {
    return maybeValue;
  }
  return null;
}

async function handleCheckoutSessionCompleted(event: Stripe.Event): Promise<void> {
  const stripe = getStripe();
  const session = event.data.object as Stripe.Checkout.Session;
  const metadata = session.metadata ?? {};
  const licenseId = Number(metadata.license_id);
  if (!Number.isInteger(licenseId)) {
    throw new Error("checkout.session.completed missing metadata.license_id");
  }

  const subscriptionId = stripeId(session.subscription as string | Stripe.Subscription | null);
  const customerId = stripeId(session.customer as string | Stripe.Customer | null);
  const customerEmail =
    session.customer_details?.email ??
    session.customer_email ??
    `pending+${licenseId}@brainxark.local`;

  let subscriptionStatus = "active";
  let currentPeriodEnd: Date | null = null;
  let priceId: string | null = null;

  if (subscriptionId) {
    const sub = await stripe.subscriptions.retrieve(subscriptionId);
    subscriptionStatus = sub.status;
    currentPeriodEnd = unixToDate(readUnixField(sub, "current_period_end"));
    priceId = sub.items.data[0]?.price?.id ?? null;
  }

  await upsertCustomer(customerEmail, customerId);
  await linkLicenseToStripe({
    licenseId,
    stripeSubscriptionId: subscriptionId,
    stripeCustomerId: customerId,
    customerEmail,
    status: subscriptionStatus,
    currentPeriodEnd,
  });

  if (subscriptionId) {
    await setLicenseSubscriptionState({
      stripeSubscriptionId: subscriptionId,
      stripeCustomerId: customerId,
      customerEmail,
      status: subscriptionStatus,
      currentPeriodEnd,
      cancelAtPeriodEnd: false,
      priceId,
    });
  }

  await markCheckoutSessionStatus(session.id, "completed");
  const license = await getLicenseById(licenseId);
  if (!license || !license.currentPeriodEnd) {
    return;
  }
  const token = await createDownloadToken(license.id);
  await sendLicenseEmail({
    to: customerEmail,
    licenseKey: revealLicenseKey(license),
    expiresAt: license.currentPeriodEnd,
    downloadUrl: `${getEnv().NEXT_PUBLIC_APP_URL}/api/download?token=${encodeURIComponent(token)}`,
  });
}

async function handleSubscriptionChanged(event: Stripe.Event): Promise<void> {
  const subscription = event.data.object as Stripe.Subscription;
  await setLicenseSubscriptionState({
    stripeSubscriptionId: subscription.id,
    stripeCustomerId: stripeId(subscription.customer as string | Stripe.Customer | null),
    customerEmail: null,
    status: subscription.status,
    currentPeriodEnd: unixToDate(readUnixField(subscription, "current_period_end")),
    cancelAtPeriodEnd: Boolean(subscription.cancel_at_period_end),
    priceId: subscription.items.data[0]?.price?.id ?? null,
  });
}

async function handleInvoiceChanged(event: Stripe.Event): Promise<void> {
  const invoice = event.data.object as Stripe.Invoice;
  const subscriptionId =
    stripeId(
      (invoice as unknown as { subscription?: string | Stripe.Subscription | null })
        .subscription ?? null,
    ) ?? readStringField(invoice, "subscription");
  if (!subscriptionId) {
    return;
  }

  const linePeriodEnd = invoice.lines.data[0]?.period?.end;
  const firstLine = invoice.lines.data[0] as unknown as {
    price?: { id?: string } | string | null;
  };
  const linePriceId =
    typeof firstLine?.price === "string"
      ? firstLine.price
      : firstLine?.price?.id ?? null;
  await setLicenseSubscriptionState({
    stripeSubscriptionId: subscriptionId,
    stripeCustomerId: stripeId(invoice.customer as string | Stripe.Customer | null),
    customerEmail: readStringField(invoice, "customer_email"),
    status: deriveInvoiceLicenseStatus(event.type),
    currentPeriodEnd: unixToDate(linePeriodEnd),
    cancelAtPeriodEnd: false,
    priceId: linePriceId,
  });
}

export async function POST(req: Request) {
  try {
    const env = getEnv();
    const stripe = getStripe();
    const signature = req.headers.get("stripe-signature");
    if (!signature) {
      return NextResponse.json(
        { message: "Missing stripe-signature header." },
        { status: 400 },
      );
    }

    const payload = await req.text();
    const event = stripe.webhooks.constructEvent(
      payload,
      signature,
      env.STRIPE_WEBHOOK_SECRET,
    );

    const firstSeen = await markWebhookProcessed({
      eventId: event.id,
      eventType: event.type,
      payload: event,
    });
    if (!firstSeen) {
      return NextResponse.json({ received: true, duplicate: true });
    }

    switch (event.type) {
      case "checkout.session.completed":
        await handleCheckoutSessionCompleted(event);
        break;
      case "customer.subscription.updated":
      case "customer.subscription.deleted":
        await handleSubscriptionChanged(event);
        break;
      case "invoice.paid":
      case "invoice.payment_failed":
        await handleInvoiceChanged(event);
        break;
      default:
        break;
    }

    return NextResponse.json({ received: true });
  } catch (error) {
    const message =
      error instanceof Error ? error.message : "Webhook handling failed.";
    return NextResponse.json({ message }, { status: 400 });
  }
}
