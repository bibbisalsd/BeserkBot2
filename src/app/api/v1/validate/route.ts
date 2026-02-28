import { NextResponse } from "next/server";
import { z } from "zod";
import { getEnv } from "@/lib/env";
import {
  claimMachineSeat,
  getLicenseByHash,
  hashLicenseKey,
  isLicenseActive,
} from "@/lib/license";
import { normalizeMachineId } from "@/lib/stripe-events";

export const runtime = "nodejs";

const schema = z.object({
  license_key: z.string().min(8),
  machine_id: z.string().min(16),
  plugin: z.string().min(1),
  client_version: z.string().optional(),
});

export async function POST(req: Request) {
  try {
    const env = getEnv();
    const body = schema.parse(await req.json());

    if (body.plugin !== env.PLUGIN_PRODUCT_CODE) {
      return NextResponse.json(
        { active: false, message: "License key is not valid for this product." },
        { status: 403 },
      );
    }

    const license = await getLicenseByHash(hashLicenseKey(body.license_key.trim()));
    if (!license) {
      return NextResponse.json(
        { active: false, message: "License key not found." },
        { status: 403 },
      );
    }

    if (!isLicenseActive(license.status, license.currentPeriodEnd)) {
      return NextResponse.json(
        { active: false, message: "Subscription inactive or expired." },
        { status: 403 },
      );
    }

    const seatCheck = await claimMachineSeat({
      licenseId: license.id,
      machineId: normalizeMachineId(body.machine_id),
    });
    if (!seatCheck.allowed) {
      return NextResponse.json(
        { active: false, message: seatCheck.reason },
        { status: 403 },
      );
    }

    return NextResponse.json({
      active: true,
      expires_at: license.currentPeriodEnd?.toISOString() ?? null,
      offline_grace_sec: license.offlineGraceSec,
    });
  } catch (error) {
    const message =
      error instanceof Error
        ? error.message
        : "Failed to validate license request payload.";
    return NextResponse.json({ active: false, message }, { status: 400 });
  }
}
