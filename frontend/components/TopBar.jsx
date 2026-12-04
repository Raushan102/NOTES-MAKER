"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const LINKS = [
  { href: "/", label: "Home" },
  { href: "/topics", label: "Topics" },
  { href: "/tests", label: "Tests" },
  { href: "/performance", label: "Performance" },
  { href: "/chat", label: "Chat" },
];

export default function TopBar() {
  const pathname = usePathname();
  return (
    <header className="border-b-2 border-ink bg-paper">
      <div className="mx-auto flex w-full max-w-[1600px] flex-wrap items-center gap-6 px-6 py-4">
        <Link href="/" className="text-xl font-bold tracking-tight">
          Notes Maker
        </Link>
        <nav aria-label="Main" className="flex gap-2">
          {LINKS.map((link) => {
            const active =
              link.href === "/" ? pathname === "/" : Boolean(pathname && pathname.startsWith(link.href));
            return (
              <Link
                key={link.href}
                href={link.href}
                aria-current={active ? "page" : undefined}
                className={`rounded-full border-2 px-4 py-1 text-sm font-bold ${
                  active ? "border-ink bg-butter" : "border-transparent hover:border-ink"
                }`}
              >
                {link.label}
              </Link>
            );
          })}
        </nav>
      </div>
    </header>
  );
}
