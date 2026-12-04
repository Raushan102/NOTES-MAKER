import Link from "next/link";

export default function NotFound() {
  return (
    <div className="card p-6">
      <h1 className="text-2xl font-bold">This page does not exist.</h1>
      <p className="mt-2">Check the address, or start from Home.</p>
      <Link href="/" className="btn btn-ghost mt-4">
        Go to Home
      </Link>
    </div>
  );
}
