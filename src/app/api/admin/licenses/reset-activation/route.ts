import crypto from "crypto";
import { NextResponse } from "next/server";
import { z } from "zod";
import { getEnv } from "@/lib/env";
import {
  getLicenseByHash,
  hashLicenseKey,
  resetLicenseActivations,
} from "@/lib/license";

export const runtime = "nodejs";

const schema = z.object({
  licenseKey: z.string().min(8),
});

function isAuthorized(req: Request): boolean {
  const env = getEnv();
  const authHeader = req.headers.get("authorization") ?? "";
  const expected = `Bearer ${env.ADMIN_API_TOKEN}`;
  if (authHeader.length !== expected.length) {
    return false;
  }
  return crypto.timingSafeEqual(
    Buffer.from(authHeader, "utf8"),
    Buffer.from(expected, "utf8"),
  );
}

export async function POST(req: Request) {
  if (!isAuthorized(req)) {
    return NextResponse.json({ message: "Unauthorized." }, { status: 401 });
  }

  try {
    const payload = schema.parse(await req.json());
    const license = await getLicenseByHash(hashLicenseKey(payload.licenseKey.trim()));
    if (!license) {
      return NextResponse.json(
        { message: "License not found." },
        { status: 404 },
      );
    }
    const resetCount = await resetLicenseActivations(license.id);
    return NextResponse.json({
      message: "Activation slots reset.",
      resetCount,
    });
  } catch (error) {
    const message =
      error instanceof Error ? error.message : "Failed to reset activation.";
    return NextResponse.json({ message }, { status: 400 });
  }
}
