import crypto from "crypto";
import { getEnv } from "./env";

const KEY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";

function deriveAesKey(secret: string): Buffer {
  return crypto.createHash("sha256").update(secret, "utf8").digest();
}

export function makeLicenseKey(): string {
  const chars = Array.from(crypto.randomBytes(18)).map(
    (byte) => KEY_ALPHABET[byte % KEY_ALPHABET.length],
  );
  return `BXA-${chars.slice(0, 6).join("")}-${chars.slice(6, 12).join("")}-${chars.slice(12, 18).join("")}`;
}

export function hashLicenseKey(rawKey: string): string {
  return crypto.createHash("sha256").update(rawKey, "utf8").digest("hex");
}

export function maskLicenseKey(rawKey: string): string {
  const visible = rawKey.slice(-6);
  return `${rawKey.slice(0, 4)}-******-******-${visible}`;
}

export function encryptLicenseKey(rawKey: string): string {
  const env = getEnv();
  const key = deriveAesKey(env.LICENSE_ENCRYPTION_KEY);
  const iv = crypto.randomBytes(12);
  const cipher = crypto.createCipheriv("aes-256-gcm", key, iv);
  const encrypted = Buffer.concat([
    cipher.update(rawKey, "utf8"),
    cipher.final(),
  ]);
  const tag = cipher.getAuthTag();
  return Buffer.concat([iv, tag, encrypted]).toString("base64url");
}

export function decryptLicenseKey(cipherText: string): string {
  const env = getEnv();
  const payload = Buffer.from(cipherText, "base64url");
  if (payload.length < 29) {
    throw new Error("Invalid encrypted license key: payload too short.");
  }
  const iv = payload.subarray(0, 12);
  const tag = payload.subarray(12, 28);
  const encrypted = payload.subarray(28);
  const key = deriveAesKey(env.LICENSE_ENCRYPTION_KEY);
  const decipher = crypto.createDecipheriv("aes-256-gcm", key, iv);
  decipher.setAuthTag(tag);
  const clear = Buffer.concat([decipher.update(encrypted), decipher.final()]);
  return clear.toString("utf8");
}
