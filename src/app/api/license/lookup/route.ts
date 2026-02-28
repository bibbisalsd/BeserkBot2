import { NextResponse } from "next/server";
import { z } from "zod";
import { createDownloadToken } from "@/lib/download-token";
import { getLicenseByHash, hashLicenseKey, isLicenseActive } from "@/lib/license";

export const runtime = "nodejs";

const schema = z.object({
  email: z.string().email(),
  licenseKey: z.string().min(12),
});

export async function POST(req: Request) {
  try {
    const payload = schema.parse(await req.json());
    const license = await getLicenseByHash(hashLicenseKey(payload.licenseKey.trim()));

    if (!license) {
      return NextResponse.json(
        { message: "License key not found." },
        { status: 404 },
      );
    }

    if (license.customerEmail.toLowerCase() !== payload.email.trim().toLowerCase()) {
      return NextResponse.json(
        { message: "Email does not match this license key." },
        { status: 403 },
      );
    }

    if (!isLicenseActive(license.status, license.currentPeriodEnd)) {
      return NextResponse.json(
        {
          message:
            "License is inactive or expired. Renew subscription to restore access.",
        },
        { status: 403 },
      );
    }

    const token = await createDownloadToken(license.id);
    return NextResponse.json({
      active: true,
      email: license.customerEmail,
      expiresAt: license.currentPeriodEnd?.toISOString(),
      downloadUrl: `/api/download?token=${encodeURIComponent(token)}`,
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : "Lookup request failed.";
    return NextResponse.json({ message }, { status: 400 });
  }
}
