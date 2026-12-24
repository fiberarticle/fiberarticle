import { Loading } from "@/components/ui/matrix-loader";

/** Between two pages of the app. */
export default function PageLoading() {
  return <Loading label="Opening" className="min-h-[60vh]" />;
}
