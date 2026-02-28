import { NextResponse } from "next/server";
import { z } from "zod";
import { getEnv } from "@/lib/env";
import {
  createPendingLicense,
  insertCheckoutSession,
  upsertCustomer,
} from "@/lib/license";
import { getStripe } from "@/lib/stripe";

export const runtime = "nodejs";

const schema = z.object({
  email: z.string().email().optional(),
});

export async function POST(req: Request) {
  try {
    const env = getEnv();
    const stripe = getStripe();
    const payload = schema.parse(await req.json().catch(() => ({})));
    const customerEmail =
      payload.email ??
      `pending+${Date.now()}@brainxark.local`;

    const { record } = await createPendingLicense(customerEmail);
    await upsertCustomer(customerEmail, null);

    const session = await stripe.checkout.sessions.create({
      mode: "subscription",
      line_items: [{ price: env.STRIPE_PRICE_ID_MONTHLY, quantity: 1 }],
      success_url: `${env.NEXT_PUBLIC_APP_URL}/success?session_id={CHECKOUT_SESSION_ID}`,
      cancel_url: `${env.NEXT_PUBLIC_APP_URL}/index.html#faq`,
      customer_email: payload.email,
      allow_promotion_codes: true,
      metadata: {
        product_code: env.PLUGIN_PRODUCT_CODE,
        license_id: String(record.id),
      },
      subscription_data: {
        metadata: {
          license_id: String(record.id),
          product_code: env.PLUGIN_PRODUCT_CODE,
        },
      },
    });

    if (!session.url || !session.id) {
      throw new Error("Stripe did not return a checkout URL.");
    }

    await insertCheckoutSession(session.id, customerEmail, record.id);
    return NextResponse.json({
      checkoutUrl: session.url,
      sessionId: session.id,
    });
  } catch (error) {
    const message =
      error instanceof Error ? error.message : "Unable to start checkout.";
    return NextResponse.json({ message }, { status: 400 });
  }
}
