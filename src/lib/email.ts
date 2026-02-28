import { Resend } from "resend";
import { getEnv } from "./env";

type LicenseEmailArgs = {
  to: string;
  licenseKey: string;
  downloadUrl: string;
  expiresAt: Date;
};

export async function sendLicenseEmail(args: LicenseEmailArgs): Promise<void> {
  const env = getEnv();
  if (!env.RESEND_API_KEY || !env.RESEND_FROM_EMAIL) {
    console.warn(
      "[email] RESEND_API_KEY or RESEND_FROM_EMAIL not configured; skipping email.",
    );
    return;
  }

  try {
    const resend = new Resend(env.RESEND_API_KEY);
    await resend.emails.send({
      from: env.RESEND_FROM_EMAIL,
      to: args.to,
      subject: "BrainXArk License + Download Link",
      text: [
        "Thanks for your BrainXArk subscription.",
        "",
        `License key: ${args.licenseKey}`,
        `Current period ends: ${args.expiresAt.toUTCString()}`,
        `Download: ${args.downloadUrl}`,
        "",
        "Install by extracting into CarbonBot/2.3.5/plugins and set BRAINXARK_LICENSE_KEY or brainxark_license.json.",
      ].join("\n"),
    });
  } catch (error) {
    console.error(
      "[email] Failed to send license email:",
      error instanceof Error ? error.message : error,
    );
  }
}
