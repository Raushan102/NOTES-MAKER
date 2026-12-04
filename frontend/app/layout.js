import localFont from "next/font/local";
import { MotionConfig } from "framer-motion";
import TopBar from "@/components/TopBar";
import "./globals.css";

// The font files ship with the project, so the build works without internet.
const jetbrainsMono = localFont({
  src: [
    { path: "./fonts/jetbrains-mono-latin-400-normal.woff2", weight: "400", style: "normal" },
    { path: "./fonts/jetbrains-mono-latin-500-normal.woff2", weight: "500", style: "normal" },
    { path: "./fonts/jetbrains-mono-latin-700-normal.woff2", weight: "700", style: "normal" },
  ],
  variable: "--font-jetbrains-mono",
  display: "swap",
});

export const metadata = {
  title: "Notes Maker",
  description: "Paste a syllabus and get notes with animated lessons.",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en" className={jetbrainsMono.variable}>
      <body>
        <MotionConfig reducedMotion="user">
          <TopBar />
          <main className="mx-auto w-full max-w-[1600px] px-6 py-8">{children}</main>
        </MotionConfig>
      </body>
    </html>
  );
}
