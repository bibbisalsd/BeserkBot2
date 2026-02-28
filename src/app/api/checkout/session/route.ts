import { NextResponse } from "next/server";
import { createDownloadToken } from "@/lib/download-token";
import {
  getLicenseByCheckoutSessionId,
  isLicenseActive,
  revealLicenseKey,
} from "@/lib/license";
import { getStripe } from "@/lib/stripe";

export const runtime = "nodejs";

export async function GET(req: Request) {
  try {
    const url = new URL(req.url);
    const sessionId = url.searchParams.get("session_id");
    if (!sessionId) {
      return NextResponse.json(
        { message: "Missing session_id query parameter." },
        { status: 400 },
      );
    }

    const stripe = getStripe();
    const stripeSession = await stripe.checkout.sessions.retrieve(sessionId, {
      expand: ["subscription", "customer_details"],
    });

    if (!stripeSession) {
      return NextResponse.json({ message: "Stripe session not found." }, { status: 404 });
    }

    const license = await getLicenseByCheckoutSessionId(sessionId);
    if (!license) {
      return NextResponse.json(
        { message: "License not linked to this checkout session yet." },
        { status: 404 },
      );
    }

    const active = isLicenseActive(license.status, license.currentPeriodEnd);
    if (!active) {
      return NextResponse.json(
        {
          active: false,
          email: stripeSession.customer_details?.email ?? license.customerEmail,
          expiresAt: license.currentPeriodEnd?.toISOString() ?? null,
          licenseKey: null,
          downloadUrl: null,
          message:
            "Payment is still processing or subscription is inactive. Retry in a few seconds.",
        },
        { status: 403 },
      );
    }

    const token = await createDownloadToken(license.id);
    const downloadUrl = `/api/download?token=${encodeURIComponent(token)}`;
    return NextResponse.json({
      active: true,
      email: stripeSession.customer_details?.email ?? license.customerEmail,
      expiresAt: license.currentPeriodEnd?.toISOString() ?? null,
      licenseKey: revealLicenseKey(license),
      downloadUrl,
    });
  } catch (error) {
    const message =
      error instanceof Error ? error.message : "Failed to resolve checkout session.";
    return NextResponse.json({ message }, { status: 400 });
  }
}
