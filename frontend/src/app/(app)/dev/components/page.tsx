import { notFound } from "next/navigation";

// Component gallery for developers. It answers 404 in every other build.
export default async function ComponentsPage() {
  if (process.env.NODE_ENV !== "development") notFound();
  const { ComponentGallery } =
    await import("@/components/dev/ComponentGallery");
  return <ComponentGallery />;
}
