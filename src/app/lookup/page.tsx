"use client";

import { FormEvent, useState } from "react";
import Link from "next/link";
import styles from "../portal.module.css";

type LookupResponse = {
  active: boolean;
  email: string;
  expiresAt: string;
  downloadUrl: string;
  message?: string;
};

export default function LookupPage() {
  const [email, setEmail] = useState("");
  const [licenseKey, setLicenseKey] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<LookupResponse | null>(null);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setLoading(true);
    setError("");
    setResult(null);

    try {
      const res = await fetch("/api/license/lookup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, licenseKey }),
      });
      const data = (await res.json()) as LookupResponse;
      if (!res.ok) {
        throw new Error(data.message ?? "Lookup failed.");
      }
      setResult(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unknown lookup error.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className={styles.page}>
      <section className={styles.card}>
        <p className={styles.brand}>BESERK PORTAL</p>
        <h1 className={styles.title}>License Lookup</h1>
        <p className={styles.desc}>
          Enter the same purchase email and your license key to regenerate a
          secure download link.
        </p>
        <form className={styles.form} onSubmit={onSubmit}>
          <input
            className={styles.input}
            type="email"
            name="email"
            autoComplete="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            placeholder="you@example.com"
            required
          />
          <input
            className={styles.input}
            type="text"
            name="licenseKey"
            value={licenseKey}
            onChange={(event) => setLicenseKey(event.target.value)}
            placeholder="BXA-XXXXXXXX-XXXXXXXX-XXXXXXXX"
            required
          />
          <div className={styles.row}>
            <button className={styles.button} type="submit" disabled={loading}>
              {loading ? "Checking..." : "Find My License"}
            </button>
            <Link className={styles.mutedButton} href="/index.html">
              Back to site
            </Link>
          </div>
        </form>
        {error && <p className={styles.error}>{error}</p>}
        {result && (
          <div className={styles.result}>
            <p>
              <strong>Status:</strong> {result.active ? "Active" : "Inactive"}
            </p>
            <p>
              <strong>Expires:</strong>{" "}
              {new Date(result.expiresAt).toUTCString()}
            </p>
            <p style={{ marginTop: "12px" }}>
              <a className={styles.button} href={result.downloadUrl}>
                Download BrainXArk ZIP
              </a>
            </p>
          </div>
        )}
      </section>
    </main>
  );
}
