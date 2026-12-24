import { MatrixLoader, type MatrixVariant } from "@/components/ui/matrix-loader";
import { cn } from "@/lib/utils";

/** Words about something that is happening right now, with the loader before
 * them. loader={false} where the loader already stands beside it. */
function TextShimmer({
  className,
  children,
  loader = "twinkle",
}: {
  className?: string;
  children: React.ReactNode;
  loader?: MatrixVariant | false;
}) {
  return (
    <span className={cn("inline-flex max-w-full items-center gap-2 text-left", className)}>
      {loader && <MatrixLoader variant={loader} className="text-muted-foreground" />}
      {/* Two animations at once: the shine sweeps across while the highlight
          color drifts through the logo palette (amber, green, blue, pink). */}
      <span className="inline-block min-w-0 [animation:var(--animate-shimmer),var(--animate-shimmer-hue)] bg-[linear-gradient(90deg,var(--muted-foreground)_35%,var(--shimmer-hi,var(--foreground))_50%,var(--muted-foreground)_65%)] bg-[length:200%_100%] bg-clip-text text-transparent">
        {children}
      </span>
    </span>
  );
}

export { TextShimmer };
