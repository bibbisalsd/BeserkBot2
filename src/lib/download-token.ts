import { jwtVerify, SignJWT } from "jose";
import { getEnv } from "./env";

type DownloadTokenPayload = {
  licenseId: number;
  purpose: "download";
};

function getTokenKey(): Uint8Array {
  const env = getEnv();
  return new TextEncoder().encode(env.DOWNLOAD_TOKEN_SECRET);
}

export async function createDownloadToken(licenseId: number): Promise<string> {
  return new SignJWT({ licenseId, purpose: "download" } satisfies DownloadTokenPayload)
    .setProtectedHeader({ alg: "HS256" })
    .setIssuedAt()
    .setExpirationTime("15m")
    .sign(getTokenKey());
}

export async function verifyDownloadToken(token: string): Promise<DownloadTokenPayload> {
  const verified = await jwtVerify(token, getTokenKey());
  const { purpose, licenseId } = verified.payload as Record<string, unknown>;
  if (purpose !== "download" || typeof licenseId !== "number") {
    throw new Error("Invalid download token payload.");
  }
  return {
    purpose: "download",
    licenseId,
  };
}
