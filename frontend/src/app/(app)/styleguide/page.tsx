import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { Gallery } from "./gallery";

export const metadata: Metadata = { title: "Styleguide", robots: { index: false } };

/**
 * The component gallery with sample data, for design review. Served by `next dev`;
 * a production build serves it only with NEXT_PUBLIC_ENABLE_STYLEGUIDE=1. It is not
 * in the navigation, and every section is labelled as sample data.
 */
export default function StyleguidePage() {
  if (process.env.NODE_ENV === "production" && process.env.NEXT_PUBLIC_ENABLE_STYLEGUIDE !== "1") notFound();
  return <Gallery />;
}
