import { sql } from "@vercel/postgres";

export async function initDbSchema(): Promise<void> {
  await sql`
    CREATE TABLE IF NOT EXISTS customers (
      id SERIAL PRIMARY KEY,
      email TEXT NOT NULL UNIQUE,
      stripe_customer_id TEXT UNIQUE,
      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
  `;

  await sql`
    CREATE TABLE IF NOT EXISTS licenses (
      id SERIAL PRIMARY KEY,
      product_code TEXT NOT NULL,
      key_hash TEXT NOT NULL UNIQUE,
      masked_key TEXT NOT NULL,
      encrypted_license_key TEXT NOT NULL,
      customer_email TEXT NOT NULL,
      stripe_customer_id TEXT,
      stripe_subscription_id TEXT,
      status TEXT NOT NULL DEFAULT 'pending',
      current_period_end TIMESTAMPTZ,
      offline_grace_sec INT NOT NULL DEFAULT 86400,
      last_machine_id TEXT,
      last_validated_at TIMESTAMPTZ,
      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
  `;

  await sql`
    CREATE TABLE IF NOT EXISTS subscriptions (
      id SERIAL PRIMARY KEY,
      stripe_subscription_id TEXT NOT NULL UNIQUE,
      stripe_customer_id TEXT,
      customer_email TEXT,
      status TEXT NOT NULL,
      cancel_at_period_end BOOLEAN NOT NULL DEFAULT FALSE,
      current_period_end TIMESTAMPTZ,
      price_id TEXT,
      license_id INT REFERENCES licenses(id) ON DELETE SET NULL,
      metadata JSONB NOT NULL DEFAULT '{}'::JSONB,
      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
  `;

  await sql`
    CREATE TABLE IF NOT EXISTS license_activations (
      id SERIAL PRIMARY KEY,
      license_id INT NOT NULL REFERENCES licenses(id) ON DELETE CASCADE,
      machine_id TEXT NOT NULL,
      activated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      UNIQUE (license_id, machine_id)
    );
  `;

  await sql`
    CREATE TABLE IF NOT EXISTS checkout_sessions (
      id SERIAL PRIMARY KEY,
      stripe_checkout_session_id TEXT NOT NULL UNIQUE,
      customer_email TEXT NOT NULL,
      license_id INT REFERENCES licenses(id) ON DELETE SET NULL,
      status TEXT NOT NULL DEFAULT 'created',
      metadata JSONB NOT NULL DEFAULT '{}'::JSONB,
      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
  `;

  await sql`
    CREATE TABLE IF NOT EXISTS webhook_events (
      id SERIAL PRIMARY KEY,
      stripe_event_id TEXT NOT NULL UNIQUE,
      event_type TEXT NOT NULL,
      payload JSONB NOT NULL,
      processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
  `;
}
