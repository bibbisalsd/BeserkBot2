import SuccessClient from "./SuccessClient";

type PageProps = {
  searchParams: Promise<{ session_id?: string }>;
};

export default async function SuccessPage({ searchParams }: PageProps) {
  const resolved = await searchParams;
  return <SuccessClient initialSessionId={resolved.session_id ?? ""} />;
}
