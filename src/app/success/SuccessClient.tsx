"use client";

import { useState } from "react";
import Link from "next/link";
import styles from "../portal.module.css";

type SessionResponse = {
  active: boolean;
  email: string | null;
  expiresAt: string | null;
  licenseKey: string | null;
  downloadUrl: string | null;
  message?: string;
};

type Props = {
  initialSessionId: string;
};

export default function SuccessClient({ initialSessionId }: Props) {
  const [state, setState] = useState<SessionResponse | null>(null);
  const [error, setError] = useState<string>("");
  const [loading, setLoading] = useState(false);

  async function resolveSession() {
    setLoading(true);
    setError("");
    try {
      const res = await fetch(
        `/api/checkout/session?session_id=${encodeURIComponent(initialSessionId)}`,
      );
      const data = (await res.json()) as SessionResponse;
      if (!res.ok) {
        throw new Error(data.message ?? "Could not load checkout session.");
      }
      setState(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unknown error.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className={styles.page}>
      <section className={styles.card}>
        <p className={styles.brand}>BESERK PORTAL</p>
        <h1 className={styles.title}>Checkout Complete</h1>
        <p className={styles.desc}>
          Click below to fetch your active license and protected plugin download
          link. If webhook processing is still in progress, wait a few seconds
          and retry.
        </p>
        <div className={styles.row}>
          <button
            className={styles.button}
            disabled={!initialSessionId || loading}
            onClick={resolveSession}
            type="button"
          >
            {loading ? "Loading..." : "Get My License"}
          </button>
          <Link className={styles.mutedButton} href="/lookup">
            Returning customer lookup
          </Link>
          <Link className={styles.mutedButton} href="/index.html">
            Back to site
          </Link>
        </div>
        {!initialSessionId && (
          <p className={styles.error}>
            Missing Stripe `session_id` in URL. Open this page from your Stripe
            success redirect.
          </p>
        )}
        {error && <p className={styles.error}>{error}</p>}
        {state && (
          <div className={styles.result}>
            <p>
              <strong>Status:</strong> {state.active ? "Active" : "Inactive"}
            </p>
            {state.email && (
              <p>
                <strong>Email:</strong> {state.email}
              </p>
            )}
            {state.expiresAt && (
              <p>
                <strong>Current period ends:</strong>{" "}
                {new Date(state.expiresAt).toUTCString()}
              </p>
            )}
            {state.licenseKey && (
              <div>
                <p>
                  <strong>License key:</strong>
                </p>
                <code className={styles.key}>{state.licenseKey}</code>
              </div>
            )}
            {state.downloadUrl && (
              <p style={{ marginTop: "12px" }}>
                <a className={styles.button} href={state.downloadUrl}>
                  Download BrainXArk ZIP
                </a>
              </p>
            )}
          </div>
        )}
      </section>
    </main>
  );
}
