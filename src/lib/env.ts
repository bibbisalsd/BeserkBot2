import { z } from "zod";

const envSchema = z.object({
  STRIPE_SECRET_KEY: z.string().min(1),
  STRIPE_WEBHOOK_SECRET: z.string().min(1),
  STRIPE_PRICE_ID_MONTHLY: z.string().min(1),
  NEXT_PUBLIC_APP_URL: z.string().url(),
  DATABASE_URL: z.string().min(1),
  DOWNLOAD_TOKEN_SECRET: z.string().min(32),
  LICENSE_ENCRYPTION_KEY: z.string().min(32),
  ADMIN_API_TOKEN: z.string().min(16),
  RESEND_API_KEY: z.string().min(1).optional(),
  RESEND_FROM_EMAIL: z.string().email().optional(),
  OFFLINE_GRACE_SEC: z.coerce.number().int().positive().default(86400),
  PLUGIN_PRODUCT_CODE: z.string().min(1).default("plugin_BrainXArk"),
});

export type AppEnv = z.infer<typeof envSchema>;

let cachedEnv: AppEnv | null = null;

export function getEnv(): AppEnv {
  if (cachedEnv) {
    return cachedEnv;
  }
  const parsed = envSchema.safeParse(process.env);
  if (!parsed.success) {
    const errorText = parsed.error.issues
      .map((issue) => `${issue.path.join(".")}: ${issue.message}`)
      .join("; ");
    throw new Error(`Invalid environment configuration: ${errorText}`);
  }
  cachedEnv = parsed.data;
  return cachedEnv;
}
