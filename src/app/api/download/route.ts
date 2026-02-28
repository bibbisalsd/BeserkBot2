import fs from "fs/promises";
import path from "path";
import { NextResponse } from "next/server";
import { verifyDownloadToken } from "@/lib/download-token";
import { getLicenseById, isLicenseActive } from "@/lib/license";

export const runtime = "nodejs";

const RELEASE_FILE = "brainxark_v015.zip";

export async function GET(req: Request) {
  try {
    const url = new URL(req.url);
    const token = url.searchParams.get("token");
    if (!token) {
      return NextResponse.json({ message: "Missing token." }, { status: 400 });
    }

    const payload = await verifyDownloadToken(token);
    const license = await getLicenseById(payload.licenseId);
    if (!license) {
      return NextResponse.json({ message: "License not found." }, { status: 404 });
    }
    if (!isLicenseActive(license.status, license.currentPeriodEnd)) {
      return NextResponse.json(
        { message: "License is inactive or expired." },
        { status: 403 },
      );
    }

    const absoluteZipPath = path.join(process.cwd(), "assets", "releases", RELEASE_FILE);
    const data = await fs.readFile(absoluteZipPath);

    return new NextResponse(data, {
      status: 200,
      headers: {
        "Content-Type": "application/zip",
        "Content-Disposition": `attachment; filename="${RELEASE_FILE}"`,
        "Cache-Control": "private, no-store",
      },
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : "Unable to serve file.";
    return NextResponse.json({ message }, { status: 400 });
  }
}
